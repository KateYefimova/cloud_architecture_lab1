# Milestone 3 — Adding durability with replication

Builds on Milestone 2 (`../milestone2`): the same public API, consistent
hashing and coordinator. Every **shard is now a replica set**: one leader plus
followers, with a target replication factor of 3.

```
client ──► coordinator ──writes──► shard-1 leader (shard-1-a)   followers: shard-1-b, shard-1-c
           (ring over      ──────► shard-2 leader (shard-2-a)   followers: shard-2-b, shard-2-c
            replica sets)
```

## Progress
| Task | Status |
|---|---|
| 1. Replica set per shard | ✅ done |
| 2. Leader writes + replication log | ⏳ |
| 3. Followers consume the log, reads balanced, offset resync | ⏳ |
| 4. Quorum reads (R + W > N) | ⏳ |
| 5. (Optional) Divergence detection (Merkle trees) | ⏳ |
| 6. YCSB vs M2 baseline | ⏳ |

## Task 1: replica sets
- **Registration.** A replica registers with `shard_id` (its replica set) and
  `replica_id` (`POST /shards`). The first replica of a shard becomes its
  **leader**, and later ones become **followers**.
- **Roles.** The coordinator is the source of truth for roles. It pushes the
  role to the replica (`POST /internal/role`) and repeats it in every
  heartbeat answer, so a restarted replica learns its role again.
- **Ring.** The consistent hashing ring is built over **replica sets**, not
  individual replicas. Adding a follower moves no data. Adding or removing a
  replica set rebalances partitions between leaders, as in M2.
- **Writes** (CREATE, DELETE, rebalancing import/drop) go to the leader.
  Followers and unassigned replicas reject writes with `409`.
- **Reads** go through `cluster.reader()`. In Task 1 that is still the leader;
  Task 3 spreads reads over all replicas.
- **Health.** `GET /shards` lists each set with its replicas, roles, status
  and record counts. A set is `ok` when its leader is up and at least
  `REPLICATION_FACTOR` replicas are up, `degraded` with fewer replicas, and
  `unavailable` when the leader is down.
- **Removing replicas.**
  - `DELETE /shards/{id}/replicas/{replica_id}` removes a follower.
  - Removing the leader while followers remain is refused with `409`
    (failover is not part of this milestone yet).
  - `DELETE /shards/{id}` removes the whole set and moves its data away.
- **Heartbeats.** A re-registration that changes nothing no longer takes the
  coordinator's exclusive lock. In M2 every heartbeat paused all requests for
  a moment.

## Run locally
```powershell
..\milestone2\.venv\Scripts\python.exe -m pytest -v      # 37 tests
```
Cluster (each command in its own terminal):
```powershell
..\milestone2\.venv\Scripts\python.exe -m uvicorn coordinator:app --host 127.0.0.1 --port 8000
$env:SHARD_ID="shard-1"; $env:REPLICA_ID="shard-1-a"; $env:SHARD_URL="http://127.0.0.1:8001"; $env:COORDINATOR_URL="http://127.0.0.1:8000"; ..\milestone2\.venv\Scripts\python.exe -m uvicorn shard:app --host 127.0.0.1 --port 8001
$env:SHARD_ID="shard-1"; $env:REPLICA_ID="shard-1-b"; $env:SHARD_URL="http://127.0.0.1:8002"; $env:COORDINATOR_URL="http://127.0.0.1:8000"; ..\milestone2\.venv\Scripts\python.exe -m uvicorn shard:app --host 127.0.0.1 --port 8002
# ... shard-1-c, shard-2-a/b/c the same way
```
Or `docker compose up --build`, which starts 2 shards × 3 replicas.
