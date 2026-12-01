import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from hash_ring import ConsistentHashRing
from storage import InMemoryStore

MIGRATION_BATCH = 500
Partition = Tuple[str, str]


def placement_key(table: str, partition_key: str) -> str:
    return f"{table}/{partition_key}"


class ShardUnavailable(Exception):
    def __init__(self, shard_id: str, cause: Exception):
        super().__init__(f"shard '{shard_id}' unavailable: {cause}")
        self.shard_id = shard_id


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
    def __init__(self, shard_id: str, url: str, client: httpx.AsyncClient):
        self.name = shard_id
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

    async def count(self):
        return (await self._call("GET", "/health"))["records"]

    async def decommission(self):
        await self._call("POST", "/internal/decommission")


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
    def __init__(self, vnodes: int = 100,
                 client_factory: Optional[Callable[[str], httpx.AsyncClient]] = None):
        self.ring = ConsistentHashRing(vnodes=vnodes)
        self.shards: Dict[str, RemoteBackend] = {}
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
        return bool(self.shards)

    @staticmethod
    def _resolve(ring: ConsistentHashRing, shards: Dict[str, RemoteBackend],
                 local: LocalBackend, table: str, pk: str):
        node = ring.get_node(placement_key(table, pk))
        return shards[node] if node else local

    def owner(self, table: str, pk: str):
        return self._resolve(self.ring, self.shards, self.local, table, pk)

    async def _apply_topology(self, new_ring, new_shards, sources) -> int:
        plan: List[Tuple[Any, Dict[Any, List[Partition]]]] = []
        for source in sources:
            moves: Dict[Any, List[Partition]] = defaultdict(list)
            for table, pk in await source.partitions():
                target = self._resolve(new_ring, new_shards, self.local, table, pk)
                if target.name != source.name:
                    moves[target].append((table, pk))
            plan.append((source, moves))

        moved = 0
        for source, moves in plan:
            for target, parts in moves.items():
                for i in range(0, len(parts), MIGRATION_BATCH):
                    batch = parts[i:i + MIGRATION_BATCH]
                    await target.import_(await source.export(batch))
                    moved += len(batch)

        self.ring, self.shards = new_ring, new_shards

        for source, moves in plan:
            done = [p for parts in moves.values() for p in parts]
            if done and (source.name == "local" or source.name in new_shards):
                await source.drop(done)
        return moved

    async def add_shard(self, shard_id: str, url: str) -> Dict[str, Any]:
        url = url.rstrip("/")
        async with self.lock.exclusive():
            existing = self.shards.get(shard_id)
            if existing and existing.url == url:
                return {"status": "already_registered", "moved_partitions": 0}

            new_shards = dict(self.shards)
            new_shards[shard_id] = RemoteBackend(shard_id, url, self._client(url))
            new_ring = self.ring.copy()
            new_ring.add_node(shard_id)

            if not self.shards:
                sources = [self.local]  
            else:
                sources = [s for sid, s in self.shards.items() if sid != shard_id]
            moved = await self._apply_topology(new_ring, new_shards, sources)
            return {"status": "updated" if existing else "registered",
                    "moved_partitions": moved}

    async def remove_shard(self, shard_id: str, force: bool = False) -> Dict[str, Any]:
        async with self.lock.exclusive():
            if shard_id not in self.shards:
                raise KeyError(shard_id)
            new_shards = {k: v for k, v in self.shards.items() if k != shard_id}
            new_ring = self.ring.copy()
            new_ring.remove_node(shard_id)
            leaving = self.shards[shard_id]
            try:
                moved = await self._apply_topology(new_ring, new_shards, [leaving])
            except ShardUnavailable:
                if not force:
                    raise
                self.ring, self.shards = new_ring, new_shards
                return {"status": "removed", "moved_partitions": 0}
        try:
            await leaving.decommission()  
        except ShardUnavailable:
            pass
        return {"status": "removed", "moved_partitions": moved}

    async def describe(self) -> List[Dict[str, Any]]:
        async def one(backend):
            try:
                records = await backend.count()
                status = "up"
            except ShardUnavailable:
                records, status = None, "down"
            return {"shard_id": backend.name, "url": backend.url,
                    "status": status, "records": records}
        return list(await asyncio.gather(*(one(b) for b in self.shards.values())))
