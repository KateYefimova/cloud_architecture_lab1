import os
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from cluster import Cluster, LeaderRemovalRefused, ShardUnavailable

NAME_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"

app = FastAPI(
    title="Sharded Distributed KV Store - Coordinator (replicated shards)",
    version="1.3.0",
)

tables_metadata: Dict[str, "TableDefinition"] = {}
cluster = Cluster(vnodes=int(os.getenv("VNODES", "100")),
                  replication_factor=int(os.getenv("REPLICATION_FACTOR", "3")))


@app.exception_handler(ShardUnavailable)
async def shard_unavailable(request: Request, exc: ShardUnavailable):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


class TableDefinition(BaseModel):
    table_name: str = Field(pattern=NAME_PATTERN)
    partition_key_name: str = Field(min_length=1)
    sort_key_name: Optional[str] = None


class PrimaryKey(BaseModel):
    partition_key: str = Field(min_length=1)
    sort_key: Optional[str] = None


class Record(PrimaryKey):
    value: Dict[str, Any]


class ShardRegistration(BaseModel):
    shard_id: str = Field(pattern=NAME_PATTERN)
    replica_id: Optional[str] = Field(default=None, pattern=NAME_PATTERN)
    url: str = Field(pattern=r"^https?://")


class QueryRequest(BaseModel):
    partition_key: str = Field(min_length=1)
    sort_key_from: Optional[str] = None
    sort_key_to: Optional[str] = None
    limit: int = Field(default=100, ge=1, le=1000)


def get_table_or_404(table_name: str) -> TableDefinition:
    table = tables_metadata.get(table_name)
    if table is None:
        raise HTTPException(status_code=404, detail=f"Table '{table_name}' not found")
    return table


def validate_key(table: TableDefinition, key: PrimaryKey) -> None:
    if table.sort_key_name and not key.sort_key:
        raise HTTPException(
            status_code=400,
            detail=f"Table '{table.table_name}' requires sort key '{table.sort_key_name}'",
        )
    if not table.sort_key_name and key.sort_key:
        raise HTTPException(
            status_code=400,
            detail=f"Table '{table.table_name}' has no sort key",
        )


@app.get("/shards")
async def list_shards():
    return await cluster.describe()


@app.post("/shards")
async def register_replica(reg: ShardRegistration, response: Response):
    replica_id = reg.replica_id or reg.shard_id
    result = await cluster.add_replica(reg.shard_id, replica_id, reg.url)
    response.status_code = 200 if result["status"] == "already_registered" else 201
    return {"shard_id": reg.shard_id, "replica_id": replica_id, **result}


@app.delete("/shards/{shard_id}")
async def remove_shard(shard_id: str, force: bool = False):
    try:
        return {"shard_id": shard_id, **await cluster.remove_shard(shard_id, force)}
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Shard '{shard_id}' not registered")


@app.delete("/shards/{shard_id}/replicas/{replica_id}")
async def remove_replica(shard_id: str, replica_id: str, force: bool = False):
    try:
        return {"shard_id": shard_id, "replica_id": replica_id,
                **await cluster.remove_replica(shard_id, replica_id, force)}
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Replica '{shard_id}/{replica_id}' not registered")
    except LeaderRemovalRefused as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.get("/tables")
def list_tables():
    return list(tables_metadata.values())


@app.post("/tables", status_code=201)
def create_table(defn: TableDefinition):
    if defn.table_name in tables_metadata:
        raise HTTPException(status_code=409, detail=f"Table '{defn.table_name}' already exists")
    tables_metadata[defn.table_name] = defn
    return defn


@app.get("/tables/{table_name}")
def get_table(table_name: str):
    return get_table_or_404(table_name)


@app.post("/tables/{table_name}/records", status_code=201)
async def create_record(table_name: str, record: Record):
    table = get_table_or_404(table_name)
    validate_key(table, record)
    async with cluster.lock.shared():
        backend = cluster.owner(table_name, record.partition_key)
        await backend.put(table_name, record.partition_key, record.sort_key, record.value)
    return {"partition_key": record.partition_key, "sort_key": record.sort_key}


@app.post("/tables/{table_name}/records/read")
async def read_record(table_name: str, key: PrimaryKey):
    table = get_table_or_404(table_name)
    validate_key(table, key)
    async with cluster.lock.shared():
        backend = cluster.reader(table_name, key.partition_key)
        value = await backend.get(table_name, key.partition_key, key.sort_key)
    if value is None:
        raise HTTPException(status_code=404, detail="Record not found")
    return {"partition_key": key.partition_key, "sort_key": key.sort_key, "value": value}


@app.post("/tables/{table_name}/records/exists")
async def check_exists(table_name: str, key: PrimaryKey):
    table = get_table_or_404(table_name)
    validate_key(table, key)
    async with cluster.lock.shared():
        backend = cluster.reader(table_name, key.partition_key)
        exists = await backend.exists(table_name, key.partition_key, key.sort_key)
    return {"exists": exists}


@app.delete("/tables/{table_name}/records", status_code=204)
async def delete_record(table_name: str, key: PrimaryKey):
    table = get_table_or_404(table_name)
    validate_key(table, key)
    async with cluster.lock.shared():
        backend = cluster.owner(table_name, key.partition_key)
        deleted = await backend.delete(table_name, key.partition_key, key.sort_key)
    if not deleted:
        raise HTTPException(status_code=404, detail="Record not found")
    return Response(status_code=204)


@app.post("/tables/{table_name}/records/query")
async def query_partition(table_name: str, req: QueryRequest):
    get_table_or_404(table_name)
    async with cluster.lock.shared():
        backend = cluster.reader(table_name, req.partition_key)
        items = await backend.query(
            table_name, req.partition_key, req.sort_key_from, req.sort_key_to, req.limit)
    return {"items": items}


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "mode": "sharded" if cluster.sharded else "single-node",
        "shards": len(cluster.sets),
        "replicas": sum(len(rs.replicas) for rs in cluster.sets.values()),
        "local_records": await cluster.local.count(),
    }
