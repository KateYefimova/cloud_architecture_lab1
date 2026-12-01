# 5. API Protocol and Format

## Status
Accepted

## Context
Milestone 2 needs a public API to register tables and run CRUD over records
with a compound primary key (partition key + sort key). The same API must be
usable by people (manual checks, Swagger UI, curl), by the CI smoke test and
by the YCSB benchmark client. The coordinator also needs an internal API to
talk to the shards.

A primary key is two free-form strings. A sort key may be absent, and may
contain characters such as `/`, `?` or spaces.

## Decision
- **Protocol:** REST over HTTP/1.1, JSON bodies, served by FastAPI
  (`coordinator.py`).
- **Contract:** OpenAPI 3.0 (`milestone2/api-spec.yaml`), validated in CI with
  `openapi-spec-validator`. Request models are pydantic classes that mirror
  the spec, so invalid input is rejected with `422`.
- **Keys go in the JSON body, not in the URL.** READ, EXISTS and QUERY are
  `POST /tables/{t}/records/{read|exists|query}`, and DELETE takes a body.
  A compound key with an optional sort key needs no URL escaping and no
  special "empty sort key" marker.
- **Endpoints:**
  - `POST/GET /tables`, `GET /tables/{t}`;
  - `POST /tables/{t}/records` (CREATE = upsert);
  - `.../read`, `.../exists`, `.../query` and `DELETE /tables/{t}/records`;
  - `GET/POST /shards`, `DELETE /shards/{id}` for cluster membership.
- **Status codes:**
  - `201` created, `204` deleted;
  - `404` unknown table or record, `409` table already exists;
  - `400` key does not match the table definition, `422` schema violation;
  - `503` a shard did not respond.
- **Internal API** (`shard.py`, `/internal/*`): the same JSON-over-HTTP style,
  with the table name in the body. It also includes bulk partition
  operations (`partitions`, `export`, `import`, `drop`) for rebalancing, and
  `decommission`. It is not part of the public spec and is reachable only from
  the coordinator's security group (ADR-004).

## Alternatives Considered
- **RESTful GET with the key in the path** (`GET /tables/{t}/records/{pk}/{sk}`):
  more idiomatic and cacheable. However, it needs escaping for arbitrary
  keys and a separate route for tables without a sort key. HTTP caching
  brings no benefit for a mutable store.
- **gRPC + Protobuf:** smaller messages, cheaper (de)serialization and
  HTTP/2 multiplexing. It needs code generation and is hard to call by hand
  or from a shell-based smoke test. A better fit once raw throughput matters
  (see consequences).
- **GraphQL:** flexible queries are not needed for key-value access. It adds
  a resolver layer and makes caching and error handling harder.

## Consequences
- **Positive:**
  - Self-documenting: Swagger UI at `/docs`, a machine-checked spec, and
    readable payloads in logs.
  - The same API serves people, CI (`scripts/smoke_test.py`, stdlib only) and
    YCSB (`ShardedKVClient`, one HTTP call per YCSB operation).
- **Negative:**
  - Text JSON over HTTP/1.1 costs CPU. Every client request is parsed and
    validated, then re-sent to a shard as another HTTP request. In the M2
    benchmark (`milestone2/BENCHMARK.md`) the single coordinator process
    saturates one core at ~300 ops/s.
  - Reads use `POST`, which is not safe or idempotent by HTTP semantics.
    Generic HTTP tooling (proxies, caches, automatic retries) cannot know
    these requests are read-only.
  - No partial update: CREATE overwrites the whole value. YCSB therefore runs
    with `writeallfields=true`.
