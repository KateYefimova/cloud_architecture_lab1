import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from storage import InMemoryStore

log = logging.getLogger("shard")
HEARTBEAT_SECONDS = float(os.getenv("HEARTBEAT_SECONDS", "10"))


class KeyOp(BaseModel):
    table: str
    partition_key: str
    sort_key: Optional[str] = None


class PutOp(KeyOp):
    value: Dict[str, Any]


class QueryOp(BaseModel):
    table: str
    partition_key: str
    sort_key_from: Optional[str] = None
    sort_key_to: Optional[str] = None
    limit: int = 100


class Partitions(BaseModel):
    partitions: List[Tuple[str, str]]


class Exported(BaseModel):
    partitions: List[Dict[str, Any]]


class RoleAssignment(BaseModel):
    shard_id: str
    role: str
    leader_id: str
    leader_url: str


async def register_forever(state, shard_id: str, replica_id: str, shard_url: str,
                           coordinator_url: str) -> None:
    registered = False
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            try:
                r = await client.post(f"{coordinator_url}/shards", json={
                    "shard_id": shard_id, "replica_id": replica_id, "url": shard_url})
                r.raise_for_status()
                body = r.json()
                state.role, state.leader_id = body.get("role", state.role), body.get("leader_id")
                if not registered:
                    log.warning("registered %s/%s (%s) in %s as %s",
                                shard_id, replica_id, shard_url, coordinator_url, state.role)
                registered = True
            except httpx.HTTPError as e:
                registered = False
                log.warning("registration in %s failed: %s", coordinator_url, e)
            await asyncio.sleep(HEARTBEAT_SECONDS if registered else 2)


def create_app(shard_id: Optional[str] = None, replica_id: Optional[str] = None) -> FastAPI:
    shard_id = shard_id or os.getenv("SHARD_ID", "shard-local")
    replica_id = replica_id or os.getenv("REPLICA_ID", shard_id)
    store = InMemoryStore()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        coordinator_url = os.getenv("COORDINATOR_URL")
        if coordinator_url:
            shard_url = os.getenv("SHARD_URL", "http://localhost:8000")
            app.state.registration = asyncio.create_task(
                register_forever(app.state, shard_id, replica_id, shard_url, coordinator_url))
        yield
        if app.state.registration:
            app.state.registration.cancel()

    app = FastAPI(title=f"KV Store - Shard {shard_id} / replica {replica_id}", lifespan=lifespan)
    app.state.store = store
    app.state.registration = None
    app.state.role = "unassigned"
    app.state.leader_id = None
    app.state.leader_url = None

    def require_leader():
        if app.state.role != "leader":
            raise HTTPException(status_code=409, detail=(
                f"replica '{replica_id}' is {app.state.role} of '{shard_id}'; "
                f"writes go to the leader ({app.state.leader_id})"))

    @app.post("/internal/role")
    def set_role(req: RoleAssignment):
        if req.shard_id != shard_id:
            raise HTTPException(status_code=400, detail=f"this replica belongs to '{shard_id}'")
        app.state.role, app.state.leader_id, app.state.leader_url = req.role, req.leader_id, req.leader_url
        return {"replica_id": replica_id, "role": req.role}

    @app.post("/internal/put")
    def put(op: PutOp):
        require_leader()
        store.put(op.table, op.partition_key, op.sort_key, op.value)
        return {"ok": True}

    @app.post("/internal/get")
    def get(op: KeyOp):
        value = store.get(op.table, op.partition_key, op.sort_key)
        return {"found": value is not None, "value": value}

    @app.post("/internal/exists")
    def exists(op: KeyOp):
        return {"exists": store.exists(op.table, op.partition_key, op.sort_key)}

    @app.post("/internal/delete")
    def delete(op: KeyOp):
        require_leader()
        return {"deleted": store.delete(op.table, op.partition_key, op.sort_key)}

    @app.post("/internal/query")
    def query(op: QueryOp):
        return {"items": store.query(op.table, op.partition_key,
                                     op.sort_key_from, op.sort_key_to, op.limit)}


    @app.get("/internal/partitions")
    def partitions():
        return {"partitions": store.partitions()}

    @app.post("/internal/export")
    def export(req: Partitions):
        return {"partitions": store.export(req.partitions)}

    @app.post("/internal/import")
    def import_(req: Exported):
        require_leader()
        store.import_(req.partitions)
        return {"ok": True}

    @app.post("/internal/drop")
    def drop(req: Partitions):
        require_leader()
        store.drop(req.partitions)
        return {"ok": True}

    @app.post("/internal/decommission")
    def decommission():
        if app.state.registration:
            app.state.registration.cancel()
            app.state.registration = None
        for table, pk in store.partitions():
            store.drop([(table, pk)])
        return {"ok": True}

    @app.get("/health")
    def health():
        return {"status": "ok", "shard_id": shard_id, "replica_id": replica_id,
                "role": app.state.role, "leader_id": app.state.leader_id,
                "records": store.count()}

    return app


app = create_app()
