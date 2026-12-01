import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from hash_ring import ConsistentHashRing
from storage import InMemoryStore

MIGRATION_BATCH = 500
Partition = Tuple[str, str]

LEADER, FOLLOWER = "leader", "follower"


def placement_key(table: str, partition_key: str) -> str:
    return f"{table}/{partition_key}"


class ShardUnavailable(Exception):
    def __init__(self, shard_id: str, cause: Exception):
        super().__init__(f"shard '{shard_id}' unavailable: {cause}")
        self.shard_id = shard_id


class LeaderRemovalRefused(Exception):
    pass


class LocalBackend:
    name = "local"
    url = None

    def __init__(self, store: Optional[InMemoryStore] = None):
        self.store = store or InMemoryStore()

    async def put(self, t, pk, sk, value): self.store.put(t, pk, sk, value)
    async def get(self, t, pk, sk): return self.store.get(t, pk, sk)
    async def exists(self, t, pk, sk): return self.store.exists(t, pk, sk)
    async def delete(self, t, pk, sk): return self.store.delete(t, pk, sk)
    async def query(self, t, pk, frm, to, limit): return self.store.query(t, pk, frm, to, limit)
    async def partitions(self): return self.store.partitions()
    async def export(self, parts): return self.store.export(parts)
    async def import_(self, exported): self.store.import_(exported)
    async def drop(self, parts): self.store.drop(parts)
    async def count(self): return self.store.count()


class RemoteBackend:

    def __init__(self, shard_id: str, replica_id: str, url: str, client: httpx.AsyncClient):
        self.shard_id = shard_id
        self.replica_id = replica_id
        self.name = replica_id
        self.url = url.rstrip("/")
        self.client = client

    async def _call(self, method: str, path: str, json: Any = None) -> Dict[str, Any]:
        try:
            r = await self.client.request(method, f"{self.url}{path}", json=json)
            r.raise_for_status()
            return r.json()
        except httpx.HTTPError as e:
            raise ShardUnavailable(self.name, e) from e

    async def put(self, t, pk, sk, value):
        await self._call("POST", "/internal/put",
                         {"table": t, "partition_key": pk, "sort_key": sk, "value": value})

    async def get(self, t, pk, sk):
        r = await self._call("POST", "/internal/get",
                             {"table": t, "partition_key": pk, "sort_key": sk})
        return r["value"] if r["found"] else None

    async def exists(self, t, pk, sk):
        r = await self._call("POST", "/internal/exists",
                             {"table": t, "partition_key": pk, "sort_key": sk})
        return r["exists"]

    async def delete(self, t, pk, sk):
        r = await self._call("POST", "/internal/delete",
                             {"table": t, "partition_key": pk, "sort_key": sk})
        return r["deleted"]

    async def query(self, t, pk, frm, to, limit):
        r = await self._call("POST", "/internal/query", {
            "table": t, "partition_key": pk, "sort_key_from": frm,
            "sort_key_to": to, "limit": limit})
        return r["items"]

    async def partitions(self):
        return [tuple(p) for p in (await self._call("GET", "/internal/partitions"))["partitions"]]

    async def export(self, parts):
        return (await self._call("POST", "/internal/export",
                                 {"partitions": [list(p) for p in parts]}))["partitions"]

    async def import_(self, exported):
        await self._call("POST", "/internal/import", {"partitions": exported})

    async def drop(self, parts):
        await self._call("POST", "/internal/drop", {"partitions": [list(p) for p in parts]})

    async def health(self):
        return await self._call("GET", "/health")

    async def count(self):
        return (await self.health())["records"]

    async def set_role(self, role: str, leader: "RemoteBackend"):
        await self._call("POST", "/internal/role", {
            "shard_id": self.shard_id, "role": role,
            "leader_id": leader.replica_id, "leader_url": leader.url})

    async def decommission(self):
        await self._call("POST", "/internal/decommission")


class ReplicaSet:

    def __init__(self, shard_id: str):
        self.shard_id = shard_id
        self.replicas: Dict[str, RemoteBackend] = {}
        self.leader_id: Optional[str] = None

    @property
    def leader(self) -> RemoteBackend:
        return self.replicas[self.leader_id]

    @property
    def followers(self) -> List[RemoteBackend]:
        return [r for rid, r in self.replicas.items() if rid != self.leader_id]

    def role_of(self, replica_id: str) -> str:
        return LEADER if replica_id == self.leader_id else FOLLOWER


class RWLock:
    def __init__(self):
        self._readers = 0
        self._writer = False
        self._cond = asyncio.Condition()

    @asynccontextmanager
    async def shared(self):
        async with self._cond:
            await self._cond.wait_for(lambda: not self._writer)
            self._readers += 1
        try:
            yield
        finally:
            async with self._cond:
                self._readers -= 1
                self._cond.notify_all()

    @asynccontextmanager
    async def exclusive(self):
        async with self._cond:
            await self._cond.wait_for(lambda: not self._writer)
            self._writer = True
            await self._cond.wait_for(lambda: self._readers == 0)
        try:
            yield
        finally:
            async with self._cond:
                self._writer = False
                self._cond.notify_all()


def default_client_factory() -> Callable[[str], httpx.AsyncClient]:
    shared = httpx.AsyncClient(
        timeout=10, limits=httpx.Limits(max_connections=200, max_keepalive_connections=100))
    return lambda url: shared


class Cluster:
    def __init__(self, vnodes: int = 100, replication_factor: int = 3,
                 client_factory: Optional[Callable[[str], httpx.AsyncClient]] = None):
        self.ring = ConsistentHashRing(vnodes=vnodes)
        self.sets: Dict[str, ReplicaSet] = {}
        self.replication_factor = replication_factor
        self.local = LocalBackend()
        self.lock = RWLock()
        self._client_factory = client_factory
        self._lazy_factory = None

    def _client(self, url: str) -> httpx.AsyncClient:
        if self._client_factory:
            return self._client_factory(url)
        if self._lazy_factory is None:
            self._lazy_factory = default_client_factory()
        return self._lazy_factory(url)

    @property
    def sharded(self) -> bool:
        return bool(self.sets)

    @property
    def leaders(self) -> Dict[str, RemoteBackend]:
        return {sid: rs.leader for sid, rs in self.sets.items()}


    @staticmethod
    def _resolve(ring: ConsistentHashRing, leaders: Dict[str, RemoteBackend],
                 local: LocalBackend, table: str, pk: str):
        node = ring.get_node(placement_key(table, pk))
        return leaders[node] if node else local

    def replica_set_for(self, table: str, pk: str) -> Optional[ReplicaSet]:
        node = self.ring.get_node(placement_key(table, pk))
        return self.sets[node] if node else None

    def owner(self, table: str, pk: str):
        return self._resolve(self.ring, self.leaders, self.local, table, pk)

    def reader(self, table: str, pk: str):
        return self.owner(table, pk)


    async def _apply_topology(self, new_ring, new_sets: Dict[str, ReplicaSet], sources) -> int:
        new_leaders = {sid: rs.leader for sid, rs in new_sets.items()}
        plan: List[Tuple[Any, Dict[Any, List[Partition]]]] = []
        for source in sources:
            moves: Dict[Any, List[Partition]] = defaultdict(list)
            for table, pk in await source.partitions():
                target = self._resolve(new_ring, new_leaders, self.local, table, pk)
                if target is not source:
                    moves[target].append((table, pk))
            plan.append((source, moves))

        moved = 0
        for source, moves in plan:
            for target, parts in moves.items():
                for i in range(0, len(parts), MIGRATION_BATCH):
                    batch = parts[i:i + MIGRATION_BATCH]
                    await target.import_(await source.export(batch))
                    moved += len(batch)

        self.ring, self.sets = new_ring, new_sets

        for source, moves in plan:
            done = [p for parts in moves.values() for p in parts]
            if done and (source is self.local or source in new_leaders.values()):
                await source.drop(done)
        return moved


    def _registration(self, rs: ReplicaSet, replica_id: str, status: str, moved: int = 0):
        return {"status": status, "role": rs.role_of(replica_id), "leader_id": rs.leader_id,
                "replicas": len(rs.replicas), "moved_partitions": moved}

    async def add_replica(self, shard_id: str, replica_id: str, url: str) -> Dict[str, Any]:
        url = url.rstrip("/")
        rs = self.sets.get(shard_id)
        if rs and replica_id in rs.replicas and rs.replicas[replica_id].url == url:
            return self._registration(rs, replica_id, "already_registered")

        async with self.lock.exclusive():
            rs = self.sets.get(shard_id)
            backend = RemoteBackend(shard_id, replica_id, url, self._client(url))

            if rs is None:
                new_rs = ReplicaSet(shard_id)
                new_rs.replicas[replica_id] = backend
                new_rs.leader_id = replica_id
                await backend.set_role(LEADER, backend)
                new_sets = dict(self.sets)
                new_sets[shard_id] = new_rs
                new_ring = self.ring.copy()
                new_ring.add_node(shard_id)
                sources = [self.local] if not self.sets else list(self.leaders.values())
                moved = await self._apply_topology(new_ring, new_sets, sources)
                return self._registration(new_rs, replica_id, "registered", moved)

            status = "updated" if replica_id in rs.replicas else "registered"
            role = rs.role_of(replica_id)
            leader = backend if role == LEADER else rs.leader
            await backend.set_role(role, leader)
            rs.replicas[replica_id] = backend
            if role == LEADER:
                for follower in rs.followers:
                    try:
                        await follower.set_role(FOLLOWER, backend)
                    except ShardUnavailable:
                        pass
            return self._registration(rs, replica_id, status)

    async def remove_shard(self, shard_id: str, force: bool = False) -> Dict[str, Any]:
        async with self.lock.exclusive():
            if shard_id not in self.sets:
                raise KeyError(shard_id)
            leaving = self.sets[shard_id]
            new_sets = {k: v for k, v in self.sets.items() if k != shard_id}
            new_ring = self.ring.copy()
            new_ring.remove_node(shard_id)
            try:
                moved = await self._apply_topology(new_ring, new_sets, [leaving.leader])
            except ShardUnavailable:
                if not force:
                    raise
                self.ring, self.sets = new_ring, new_sets
                moved = 0
        for replica in leaving.replicas.values():
            try:
                await replica.decommission()
            except ShardUnavailable:
                pass
        return {"status": "removed", "moved_partitions": moved}

    async def remove_replica(self, shard_id: str, replica_id: str, force: bool = False) -> Dict[str, Any]:
        rs = self.sets.get(shard_id)
        if rs is None or replica_id not in rs.replicas:
            raise KeyError(f"{shard_id}/{replica_id}")
        if len(rs.replicas) == 1:
            return await self.remove_shard(shard_id, force)
        if replica_id == rs.leader_id:
            raise LeaderRemovalRefused(
                f"'{replica_id}' is the leader of '{shard_id}'; remove the followers first "
                f"or the whole shard (leader failover is not implemented yet)")
        async with self.lock.exclusive():
            replica = rs.replicas.pop(replica_id)
        try:
            await replica.decommission()
        except ShardUnavailable:
            pass
        return {"status": "removed", "role": FOLLOWER, "replicas": len(rs.replicas)}

    async def describe(self) -> List[Dict[str, Any]]:
        async def one_replica(rs: ReplicaSet, backend: RemoteBackend):
            try:
                h = await backend.health()
                status, records = "up", h["records"]
            except ShardUnavailable:
                status, records = "down", None
            return {"replica_id": backend.replica_id, "url": backend.url,
                    "role": rs.role_of(backend.replica_id), "status": status, "records": records}

        async def one_set(rs: ReplicaSet):
            replicas = await asyncio.gather(*(one_replica(rs, b) for b in rs.replicas.values()))
            up = sum(r["status"] == "up" for r in replicas)
            leader_up = any(r["role"] == LEADER and r["status"] == "up" for r in replicas)
            health = ("unavailable" if not leader_up
                      else "ok" if up >= self.replication_factor else "degraded")
            return {"shard_id": rs.shard_id, "leader_id": rs.leader_id, "status": health,
                    "replication_factor": self.replication_factor,
                    "replicas_up": up, "replicas": list(replicas)}

        return list(await asyncio.gather(*(one_set(rs) for rs in self.sets.values())))
