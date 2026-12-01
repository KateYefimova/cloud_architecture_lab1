import httpx
import pytest
from fastapi.testclient import TestClient

import coordinator
import shard
from cluster import placement_key


@pytest.fixture
def client(net):
    coordinator.tables_metadata.clear()
    coordinator.cluster = coordinator.Cluster(client_factory=net.client_factory)
    with TestClient(coordinator.app) as c:
        c.post("/tables", json={"table_name": "kv", "partition_key_name": "k"})
        c.post("/tables", json={"table_name": "events", "partition_key_name": "user",
                                "sort_key_name": "ts"})
        yield c


def register(client, net, shard_id):
    url = net.start_shard(shard_id)
    r = client.post("/shards", json={"shard_id": shard_id, "url": url})
    assert r.status_code == 201, r.text
    return url


def leader_records(shard_info):
    return next(r["records"] for r in shard_info["replicas"] if r["role"] == "leader")


def put(client, key, value=None):
    r = client.post("/tables/kv/records", json={"partition_key": key, "value": value or {"v": key}})
    assert r.status_code == 201, r.text


def where_is(net, table, pk):
    return [url for url in net.apps if net.store(url).get(table, pk, None) is not None
            or net.store(url).query(table, pk)]


def assert_placement(net, table, keys):
    ring = coordinator.cluster.ring
    shards = coordinator.cluster.leaders
    for k in keys:
        owner_url = shards[ring.get_node(placement_key(table, k))].url
        assert where_is(net, table, k) == [owner_url], k


def test_registration_is_idempotent(client, net):
    url = register(client, net, "shard-1")
    r = client.post("/shards", json={"shard_id": "shard-1", "url": url})
    assert r.status_code == 200 and r.json()["status"] == "already_registered"
    shards = client.get("/shards").json()
    assert [(s["shard_id"], s["leader_id"], s["status"]) for s in shards] == [("shard-1", "shard-1", "degraded")]
    assert client.get("/health").json()["mode"] == "sharded"


def test_writes_are_distributed_by_ring(client, net):
    for i in range(3):
        register(client, net, f"shard-{i}")
    keys = [f"user{i}" for i in range(300)]
    for k in keys:
        put(client, k)

    assert_placement(net, "kv", keys)
    counts = [leader_records(s) for s in client.get("/shards").json()]
    assert sum(counts) == 300 and all(c > 50 for c in counts)
    assert client.get("/health").json()["local_records"] == 0


def test_partition_stays_on_one_shard(client, net):
    for i in range(3):
        register(client, net, f"shard-{i}")
    for ts in range(20):
        r = client.post("/tables/events/records",
                        json={"partition_key": "alice", "sort_key": f"{ts:03}", "value": {}})
        assert r.status_code == 201
    holders = [u for u in net.apps if net.store(u).query("events", "alice")]
    assert len(holders) == 1
    assert len(net.store(holders[0]).query("events", "alice")) == 20


def test_delete_routed_to_owner(client, net):
    for i in range(3):
        register(client, net, f"shard-{i}")
    put(client, "bob")
    r = client.request("DELETE", "/tables/kv/records", json={"partition_key": "bob"})
    assert r.status_code == 204
    assert where_is(net, "kv", "bob") == []
    r = client.request("DELETE", "/tables/kv/records", json={"partition_key": "bob"})
    assert r.status_code == 404


def test_single_node_data_migrates_to_first_shard(client, net):
    keys = [f"user{i}" for i in range(50)]
    for k in keys:
        put(client, k)
    assert client.get("/health").json()["local_records"] == 50
    url = register(client, net, "shard-0")
    assert net.store(url).count() == 50
    assert client.get("/health").json()["local_records"] == 0


def test_adding_shard_rebalances_only_moved_partitions(client, net):
    for i in range(3):
        register(client, net, f"shard-{i}")
    keys = [f"user{i}" for i in range(600)]
    for k in keys:
        put(client, k)

    url = net.start_shard("shard-3")
    r = client.post("/shards", json={"shard_id": "shard-3", "url": url})
    moved = r.json()["moved_partitions"]
    assert moved == net.store(url).count()
    assert 0.1 < moved / len(keys) < 0.4
    assert_placement(net, "kv", keys)


def test_removing_shard_moves_its_data(client, net):
    for i in range(3):
        register(client, net, f"shard-{i}")
    keys = [f"user{i}" for i in range(300)]
    for k in keys:
        put(client, k)

    r = client.delete("/shards/shard-1")
    assert r.status_code == 200
    assert net.store("http://shard-1:8000").count() == 0
    net.apps.pop("http://shard-1:8000")
    assert sorted(coordinator.cluster.sets) == ["shard-0", "shard-2"]
    assert_placement(net, "kv", keys)
    assert client.delete("/shards/shard-1").status_code == 404


def test_unreachable_shard_gives_503(client, net):
    register(client, net, "ghost")

    def refuse(request):
        raise httpx.ConnectError("connection refused")
    coordinator.cluster.sets["ghost"].leader.client = httpx.AsyncClient(
        transport=httpx.MockTransport(refuse))
    r = client.post("/tables/kv/records", json={"partition_key": "a", "value": {}})
    assert r.status_code == 503
    assert client.delete("/shards/ghost").status_code == 503
    assert client.delete("/shards/ghost?force=true").status_code == 200


def read(client, table, key):
    return client.post(f"/tables/{table}/records/read", json=key)


def test_reads_served_by_owner_shard(client, net):
    for i in range(3):
        register(client, net, f"shard-{i}")
    keys = [f"user{i}" for i in range(200)]
    for k in keys:
        put(client, k, {"v": k})
    for k in keys:
        r = read(client, "kv", {"partition_key": k})
        assert r.status_code == 200 and r.json()["value"] == {"v": k}
        assert client.post("/tables/kv/records/exists",
                           json={"partition_key": k}).json() == {"exists": True}
    assert read(client, "kv", {"partition_key": "nobody"}).status_code == 404
    assert client.post("/tables/kv/records/exists",
                       json={"partition_key": "nobody"}).json() == {"exists": False}


def test_query_served_by_one_shard(client, net):
    for i in range(3):
        register(client, net, f"shard-{i}")
    for user in ["alice", "bob"]:
        for ts in range(10):
            client.post("/tables/events/records", json={
                "partition_key": user, "sort_key": f"{ts:03}", "value": {"u": user}})
    items = client.post("/tables/events/records/query", json={
        "partition_key": "alice", "sort_key_from": "003", "sort_key_to": "006"}).json()["items"]
    assert [i["sort_key"] for i in items] == ["003", "004", "005", "006"]
    assert all(i["value"] == {"u": "alice"} for i in items)


def test_reads_survive_topology_changes(client, net):
    keys = [f"user{i}" for i in range(400)]
    for k in keys[:100]:
        put(client, k, {"v": k})
    register(client, net, "shard-0")
    for k in keys[100:200]:
        put(client, k, {"v": k})
    for i in range(1, 4):
        register(client, net, f"shard-{i}")
    for k in keys[200:]:
        put(client, k, {"v": k})
    client.delete("/shards/shard-2")

    for k in keys:
        r = read(client, "kv", {"partition_key": k})
        assert r.status_code == 200 and r.json()["value"] == {"v": k}, k
    total = sum(leader_records(s) for s in client.get("/shards").json())
    assert total == len(keys)


def test_read_from_unreachable_shard_gives_503(client, net):
    register(client, net, "ghost")
    put(client, "a")

    def refuse(request):
        raise httpx.ConnectError("connection refused")
    coordinator.cluster.sets["ghost"].leader.client = httpx.AsyncClient(
        transport=httpx.MockTransport(refuse))
    assert read(client, "kv", {"partition_key": "a"}).status_code == 503
    assert client.post("/tables/kv/records/exists", json={"partition_key": "a"}).status_code == 503
