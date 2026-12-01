from hash_ring import ConsistentHashRing

KEYS = [f"table/user{i}" for i in range(20000)]


def test_empty_ring():
    assert ConsistentHashRing().get_node("x") is None


def test_deterministic():
    a = ConsistentHashRing(["s1", "s2", "s3"])
    b = ConsistentHashRing(["s3", "s1", "s2"])
    assert all(a.get_node(k) == b.get_node(k) for k in KEYS[:1000])


def test_balanced_distribution():
    ring = ConsistentHashRing(["s1", "s2", "s3"], vnodes=100)
    counts = ring.distribution(KEYS)
    for n in counts.values():
        assert abs(n - len(KEYS) / 3) / (len(KEYS) / 3) < 0.15  


def test_adding_node_moves_only_its_share():
    ring = ConsistentHashRing(["s1", "s2", "s3"])
    before = {k: ring.get_node(k) for k in KEYS}
    ring.add_node("s4")
    moved = [k for k in KEYS if ring.get_node(k) != before[k]]
    assert all(ring.get_node(k) == "s4" for k in moved)
    assert 0.15 < len(moved) / len(KEYS) < 0.35


def test_removing_node_moves_only_its_keys():
    ring = ConsistentHashRing(["s1", "s2", "s3", "s4"])
    before = {k: ring.get_node(k) for k in KEYS}
    ring.remove_node("s2")
    for k in KEYS:
        if before[k] != "s2":
            assert ring.get_node(k) == before[k]
        else:
            assert ring.get_node(k) != "s2"
