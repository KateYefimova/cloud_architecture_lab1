# 6. Hash Function and Number of Virtual Nodes

## Status
Accepted

## Context
The coordinator must map every partition to exactly one shard. Shards are
added and removed at runtime: they register themselves via `POST /shards`,
and `DELETE /shards/{id}` decommissions them. A topology change must move as
little data as possible, and the mapping must be identical in every process
and after every restart. The ring is rebuilt from registrations, so nothing
about it is persisted.

## Decision
- **Consistent hashing ring** (`milestone2/hash_ring.py`). A key belongs to
  the first ring point clockwise from `hash(key)`, found by binary search
  over sorted points.
- **Hash function:** MD5 of the UTF-8 string, first 8 bytes read as a
  big-endian 64-bit integer. The same function places both ring points and
  keys.
- **Virtual nodes:** each shard is put on the ring **100 times**, as
  `"<shard_id>#<i>"`. The default is configurable with the coordinator's
  `VNODES` environment variable (Terraform variable `vnodes`).
- **Rebalancing** (`cluster.py`): on join or leave, only partitions whose
  owner changes are moved, in this order: copy to the new owner, switch the
  ring, drop from the old owner. This runs under an exclusive lock, so no
  write is lost.

## Alternatives Considered
- **`hash(key) % N`:** trivial, but changing N reassigns almost every key, so
  adding one shard would move nearly all data.
- **Python's built-in `hash()`:** randomized per process (`PYTHONHASHSEED`),
  so it is not stable across restarts or between processes. Unusable.
- **Faster non-cryptographic hashes (xxHash, MurmurHash3):** several times
  faster than MD5 and equally well distributed. They need a third-party
  package, while MD5 is in the standard library. Hashing is not the
  bottleneck: the coordinator spends its CPU on HTTP and JSON (ADR-005).
- **Rendezvous (HRW) hashing:** no ring and perfectly even, but every lookup
  is O(N shards) instead of O(log(N × vnodes)). Fine for 3 shards, worse as N
  grows.
- **Jump consistent hash:** O(1) memory and very even, but shards must be
  numbered 0..N-1, and only the last shard can be removed cheaply. That does
  not fit arbitrary `shard_id`s that join and leave.
- **Fewer or more virtual nodes:** with ~10 vnodes, a shard's share of keys
  can easily be off by 50%. With 1000+, the ring has 3000+ points per 3 shards
  for little additional balance gain.

## Consequences
- **Positive:**
  - Adding a shard moves about 1/N of the partitions. A test checks this: in
    `tests/test_hash_ring.py`, 4 shards move 15–35% of 20 000 keys. It was
    also observed in AWS, where scaling 1 → 3 shards redistributed 11 423
    records automatically.
  - Distribution is reasonably even: tests require ±15% of the fair share
    for 20 000 keys. In the AWS benchmark the busiest of 3 shards held
    **+19%** over the mean (4 537 vs 3 807 records, with fewer keys).
  - The mapping is deterministic, so a restarted coordinator rebuilds the
    exact same ring once the shards re-register.
- **Negative:**
  - MD5 is cryptographically broken. That does not matter for placement, but
    a security scanner may flag it.
  - A ±19% imbalance means the busiest shard fills up and saturates first.
    More vnodes or weighted vnodes per shard would reduce it.
  - The ring lives in the coordinator's memory. Several coordinator
    processes, the main fix for the bottleneck found in the M2 benchmark,
    would need a shared, consistent view of membership.
