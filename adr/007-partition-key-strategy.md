# 7. Partition Key Strategy

## Status
Accepted

## Context
Records are addressed by a compound primary key: a **partition key** and an
optional **sort key** (`TableDefinition.sort_key_name`). Besides single-key
operations, the API offers QUERY: all records of one partition ordered by
sort key, optionally within a sort-key range. We need to decide which part of
the key decides the shard. That choice determines which operations can be
served by one shard and how load spreads across shards.

## Decision
- **Placement key = `"<table>/<partition_key>"`** (`cluster.placement_key`).
  The sort key is **not** hashed.
- **All records of a partition live on one shard**, stored together as
  `data[table][partition_key][sort_key]` (`storage.py`). A table without a sort
  key uses an internal empty sort key.
- **The table name is part of the placement key.** The same partition key in
  different tables (e.g. `user42` in `sessions` and in `orders`) lands on
  independent shards, so one popular id does not pile up on one shard.
- **The unit of data movement is the partition.** Rebalancing exports,
  imports and drops whole `(table, partition_key)` pairs (ADR-006).
- **The coordinator validates keys against the table definition:** a sort key
  is required if `sort_key_name` is set, and rejected otherwise (`400`).

## Alternatives Considered
- **Hash the full key (partition + sort):** spreads one large partition over
  all shards, but QUERY would have to ask every shard and merge-sort the
  results (scatter-gather). Every query would cost N requests.
- **Range partitioning on the partition key:** range scans across partitions
  become possible, but sequential keys (timestamps, auto-increment ids)
  create hot shards. It also needs split/merge logic and a range map instead
  of a hash ring.
- **Hash only `partition_key`, without the table name:** slightly simpler,
  but correlated ids across tables would always share a shard.
- **Composite sharding** (partition key plus a hashed suffix of the sort key):
  splits hot partitions, but QUERY needs a fan-out over the suffixes and the
  client must know the suffix count. Too complex for Milestone 2.

## Consequences
- **Positive:**
  - READ, EXISTS, CREATE, DELETE and QUERY each touch exactly **one** shard.
    QUERY returns sorted, ranged results without scatter-gather.
  - Rebalancing never splits a partition, so a partition is always complete
    on exactly one shard.
- **Negative:**
  - **Hot or large partitions cannot be split.** A partition with many sort
    keys, or one heavily accessed key, is limited by one shard's memory and
    CPU. Workloads should pick high-cardinality partition keys (user id,
    device id), not low-cardinality ones (country, status).
  - There is no cross-partition scan, which is why YCSB workload E is not run
    (see `milestone2/BENCHMARK.md`).
  - Balance depends on how evenly partitions are used, not only on how
    evenly keys hash. Under the zipfian YCSB distribution, a few partitions
    receive most requests no matter how many shards there are.
