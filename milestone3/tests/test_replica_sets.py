import pytest
from fastapi.testclient import TestClient

import coordinator
from cluster import placement_key


@pytest.fixture
def client(net):
    coordinator.tables_metadata.clear()
    coordinator.cluster = coordinator.Cluster(client_factory=net.client_factory, replication_factor=3)
    with TestClient(coordinator.app) as c:
        c.post("/tables", json={"table_name": "kv", "partition_key_name": "k"})
        yield c


def add_replica(client, net, shard_id, replica_id):
    url = net.start_shard(shard_id, replica_id)
    r = client.post("/shards", json={"shard_id": shard_id, "replica_id": replica_id, "url": url})
    assert r.status_code == 201, r.text
    return url, r.json()


def add_set(client, net, shard_id, n=3):
    return [add_replica(client, net, shard_id, f"{shard_id}-{chr(ord('a') + i)}")[0] for i in range(n)]


def health(net, url):
    return net.apps[url].state


def test_first_replica_leads_the_rest_follow(client, net):
    _, first = add_replica(client, net, "shard-1", "shard-1-a")
    _, second = add_replica(client, net, "shard-1", "shard-1-b")
    _, third = add_replica(client, net, "shard-1", "shard-1-c")
    assert (first["role"], second["role"], third["role"]) == ("leader", "follower", "follower")
    assert third["leader_id"] == "shard-1-a" and third["replicas"] == 3

    assert health(net, "http://shard-1-a:8000").role == "leader"
    for r in ("b", "c"):
        st = health(net, f"http://shard-1-{r}:8000")
        assert st.role == "follower" and st.leader_id == "shard-1-a"
        assert st.leader_url == "http://shard-1-a:8000"


def test_shards_listing_shows_replica_sets(client, net):
    add_set(client, net, "shard-1", 3)
    add_set(client, net, "shard-2", 2)
    sets = {s["shard_id"]: s for s in client.get("/shards").json()}
    assert sets["shard-1"]["status"] == "ok" and sets["shard-1"]["replicas_up"] == 3
    assert sets["shard-2"]["status"] == "degraded" and sets["shard-2"]["replicas_up"] == 2
    roles = [(r["replica_id"], r["role"]) for r in sets["shard-1"]["replicas"]]
    assert roles == [("shard-1-a", "leader"), ("shard-1-b", "follower"), ("shard-1-c", "follower")]
    h = client.get("/health").json()
    assert (h["shards"], h["replicas"]) == (2, 5)


def test_ring_is_built_over_replica_sets_not_replicas(client, net):
    add_set(client, net, "shard-1")
    add_set(client, net, "shard-2")
    assert sorted(coordinator.cluster.ring.nodes) == ["shard-1", "shard-2"]
    _, reg = add_replica(client, net, "shard-1", "shard-1-d")
    assert reg["role"] == "follower" and reg["moved_partitions"] == 0


def test_writes_go_to_the_leader_of_the_owning_set(client, net):
    add_set(client, net, "shard-1")
    add_set(client, net, "shard-2")
    keys = [f"user{i}" for i in range(100)]
    for k in keys:
        assert client.post("/tables/kv/records", json={"partition_key": k, "value": {"v": k}}).status_code == 201
    for k in keys:
        owner = coordinator.cluster.ring.get_node(placement_key("kv", k))
        assert net.store(f"http://{owner}-a:8000").get("kv", k, None) == {"v": k}
        assert client.post("/tables/kv/records/read", json={"partition_key": k}).json()["value"] == {"v": k}
    total_on_leaders = sum(net.store(f"http://shard-{i}-a:8000").count() for i in (1, 2))
    assert total_on_leaders == len(keys)


def test_follower_rejects_direct_writes(client, net):
    add_set(client, net, "shard-1")
    follower = TestClient(net.apps["http://shard-1-b:8000"])
    r = follower.post("/internal/put", json={"table": "kv", "partition_key": "x", "value": {}})
    assert r.status_code == 409 and "leader" in r.json()["detail"]
    leader = TestClient(net.apps["http://shard-1-a:8000"])
    assert leader.post("/internal/put", json={"table": "kv", "partition_key": "x", "value": {}}).status_code == 200


def test_unassigned_replica_rejects_writes(net):
    url = net.start_shard("shard-9", "shard-9-a")
    r = TestClient(net.apps[url]).post("/internal/put", json={"table": "kv", "partition_key": "x", "value": {}})
    assert r.status_code == 409


def test_heartbeat_is_idempotent_and_returns_role(client, net):
    url, _ = add_replica(client, net, "shard-1", "shard-1-a")
    add_replica(client, net, "shard-1", "shard-1-b")
    r = client.post("/shards", json={"shard_id": "shard-1", "replica_id": "shard-1-b",
                                     "url": "http://shard-1-b:8000"})
    assert r.status_code == 200
    assert r.json()["status"] == "already_registered" and r.json()["role"] == "follower"


def test_remove_follower(client, net):
    add_set(client, net, "shard-1")
    r = client.delete("/shards/shard-1/replicas/shard-1-c")
    assert r.status_code == 200 and r.json()["replicas"] == 2
    assert health(net, "http://shard-1-c:8000").registration is None
    s = client.get("/shards").json()[0]
    assert s["status"] == "degraded" and [x["replica_id"] for x in s["replicas"]] == ["shard-1-a", "shard-1-b"]
    assert client.delete("/shards/shard-1/replicas/shard-1-c").status_code == 404


def test_removing_the_leader_is_refused_while_followers_remain(client, net):
    add_set(client, net, "shard-1")
    r = client.delete("/shards/shard-1/replicas/shard-1-a")
    assert r.status_code == 409 and "leader" in r.json()["detail"]


def test_removing_a_whole_set_moves_its_data(client, net):
    add_set(client, net, "shard-1")
    add_set(client, net, "shard-2")
    keys = [f"user{i}" for i in range(100)]
    for k in keys:
        client.post("/tables/kv/records", json={"partition_key": k, "value": {"v": k}})
    assert client.delete("/shards/shard-2").status_code == 200
    assert sorted(coordinator.cluster.sets) == ["shard-1"]
    assert net.store("http://shard-1-a:8000").count() == len(keys)
    for r in "abc":
        assert net.store(f"http://shard-2-{r}:8000").count() == 0
    for k in keys:
        assert client.post("/tables/kv/records/read", json={"partition_key": k}).status_code == 200
