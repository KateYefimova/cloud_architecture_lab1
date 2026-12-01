import pytest
from fastapi.testclient import TestClient

import coordinator


@pytest.fixture(params=["single-node", "3-shards"])
def client(request, net):
    coordinator.tables_metadata.clear()
    coordinator.cluster = coordinator.Cluster(client_factory=net.client_factory)
    with TestClient(coordinator.app) as c:
        if request.param == "3-shards":
            for i in range(3):
                for r in "abc":
                    url = net.start_shard(f"shard-{i}", f"shard-{i}-{r}")
                    assert c.post("/shards", json={"shard_id": f"shard-{i}", "replica_id": f"shard-{i}-{r}",
                                                   "url": url}).status_code == 201
            assert c.get("/health").json()["mode"] == "sharded"
        yield c


def make_tables(client):
    assert client.post("/tables", json={
        "table_name": "sessions", "partition_key_name": "user_id",
        "sort_key_name": "ts"}).status_code == 201
    assert client.post("/tables", json={
        "table_name": "kv", "partition_key_name": "key"}).status_code == 201


def test_table_registration(client):
    make_tables(client)
    assert client.post("/tables", json={
        "table_name": "kv", "partition_key_name": "key"}).status_code == 409
    assert client.get("/tables/kv").json()["partition_key_name"] == "key"
    assert client.get("/tables/missing").status_code == 404
    assert {t["table_name"] for t in client.get("/tables").json()} == {"sessions", "kv"}
    assert client.post("/tables", json={
        "table_name": "bad name!", "partition_key_name": "k"}).status_code == 422


def test_crud_with_compound_key(client):
    make_tables(client)
    key = {"partition_key": "u1", "sort_key": "001"}
    base = "/tables/sessions/records"

    assert client.post(f"{base}/exists", json=key).json() == {"exists": False}
    assert client.post(f"{base}/read", json=key).status_code == 404

    r = client.post(base, json={**key, "value": {"device": "iOS"}})
    assert r.status_code == 201
    assert client.post(f"{base}/exists", json=key).json() == {"exists": True}
    assert client.post(f"{base}/read", json=key).json()["value"] == {"device": "iOS"}

    client.post(base, json={**key, "value": {"device": "Android"}})
    assert client.post(f"{base}/read", json=key).json()["value"] == {"device": "Android"}

    other = {"partition_key": "u1", "sort_key": "002"}
    assert client.post(f"{base}/exists", json=other).json() == {"exists": False}

    assert client.request("DELETE", base, json=key).status_code == 204
    assert client.post(f"{base}/exists", json=key).json() == {"exists": False}
    assert client.request("DELETE", base, json=key).status_code == 404


def test_simple_key_table(client):
    make_tables(client)
    base = "/tables/kv/records"
    assert client.post(base, json={"partition_key": "a", "value": {"x": 1}}).status_code == 201
    assert client.post(f"{base}/read", json={"partition_key": "a"}).json()["value"] == {"x": 1}


def test_key_validation(client):
    make_tables(client)
    r = client.post("/tables/sessions/records", json={"partition_key": "u1", "value": {}})
    assert r.status_code == 400
    r = client.post("/tables/kv/records",
                    json={"partition_key": "a", "sort_key": "x", "value": {}})
    assert r.status_code == 400
    r = client.post("/tables/kv/records", json={"partition_key": "", "value": {}})
    assert r.status_code == 422
    assert client.post("/tables/nope/records",
                       json={"partition_key": "a", "value": {}}).status_code == 404
    assert client.post("/tables/nope/records/exists",
                       json={"partition_key": "a"}).status_code == 404


def test_query_partition(client):
    make_tables(client)
    base = "/tables/sessions/records"
    for ts in ["003", "001", "002", "004"]:
        client.post(base, json={"partition_key": "u1", "sort_key": ts, "value": {"ts": ts}})
    client.post(base, json={"partition_key": "u2", "sort_key": "001", "value": {}})

    items = client.post(f"{base}/query", json={"partition_key": "u1"}).json()["items"]
    assert [i["sort_key"] for i in items] == ["001", "002", "003", "004"]

    items = client.post(f"{base}/query", json={
        "partition_key": "u1", "sort_key_from": "002", "sort_key_to": "003"}).json()["items"]
    assert [i["sort_key"] for i in items] == ["002", "003"]

    items = client.post(f"{base}/query", json={"partition_key": "u1", "limit": 2}).json()["items"]
    assert len(items) == 2

    assert client.post(f"{base}/query", json={"partition_key": "zz"}).json() == {"items": []}
