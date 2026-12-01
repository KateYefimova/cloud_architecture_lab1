import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import FastAPI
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


async def register_forever(shard_id: str, shard_url: str, coordinator_url: str) -> None:
    registered = False
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            try:
                r = await client.post(f"{coordinator_url}/shards",
                                      json={"shard_id": shard_id, "url": shard_url})
                r.raise_for_status()
                if not registered:
                    log.warning("registered %s (%s) in %s", shard_id, shard_url, coordinator_url)
                registered = True
            except httpx.HTTPError as e:
                registered = False
                log.warning("registration in %s failed: %s", coordinator_url, e)
            await asyncio.sleep(HEARTBEAT_SECONDS if registered else 2)


def create_app(shard_id: Optional[str] = None) -> FastAPI:
    shard_id = shard_id or os.getenv("SHARD_ID", "shard-local")
    store = InMemoryStore()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        coordinator_url = os.getenv("COORDINATOR_URL")
        if coordinator_url:
            shard_url = os.getenv("SHARD_URL", "http://localhost:8000")
            app.state.registration = asyncio.create_task(
                register_forever(shard_id, shard_url, coordinator_url))
        yield
        if app.state.registration:
            app.state.registration.cancel()

    app = FastAPI(title=f"KV Store - Shard {shard_id}", lifespan=lifespan)
    app.state.store = store
    app.state.registration = None

    @app.post("/internal/put")
    def put(op: PutOp):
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
        store.import_(req.partitions)
        return {"ok": True}

    @app.post("/internal/drop")
    def drop(req: Partitions):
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
        return {"status": "ok", "shard_id": shard_id, "records": store.count()}

    return app


app = create_app()
