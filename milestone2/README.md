# Milestone 2 — Sharding the load

A key-value store with tables and a compound primary key (partition key + sort
key). A **coordinator** routes every request to one of N **shards** using a
consistent hashing ring.

```
client ──HTTP──► coordinator ──/internal/*──► shard-1
                 (tables, ring)        ├────► shard-2
                                       └────► shard-3
```

| File | Purpose |
|---|---|
| `api-spec.yaml` | OpenAPI 3.0 spec of the public API (Task 1) |
| `coordinator.py` | Coordinator: tables, CRUD + QUERY, `/shards` registry (Tasks 2–4) |
| `cluster.py` | Shard registry, routing, rebalancing on join/leave |
| `hash_ring.py` | Consistent hashing ring with virtual nodes |
| `shard.py` | Shard node; registers itself in the coordinator, then heartbeats |
| `storage.py` | In-memory storage engine (used by single-node mode and by shards) |
| `infra/` | Terraform for AWS (Task 5) |
| `.github/workflows/milestone2.yml` (repo root) | CI/CD pipeline (Task 6) |
| `bench/`, `BENCHMARK.md` | YCSB binding and the M2 baseline numbers (Task 7) |
| `tests/` | 27 tests: API in single-node and 3-shard mode, ring, sharding |
| `VERIFICATION.md` | Step-by-step checks for every task, including AWS Academy |

Design decisions are recorded in `../adr/`:
- ADR-004 — compute layout and code delivery;
- ADR-005 — API protocol and format;
- ADR-006 — hash function and virtual nodes;
- ADR-007 — partition key strategy.

## Design in short
- **Placement key** is `<table>/<partition_key>`. All sort keys of a
  partition live on one shard, so QUERY is served by a single shard.
- **Ring:** 100 virtual nodes per shard. Adding a 4th shard moves about 1/4
  of the partitions, not all of them.
- **Rebalancing:** copy to the new owner, switch the ring, then drop from the
  old owner. This runs under an exclusive lock, so no write can be lost.
- **Single-node mode:** until the first shard registers, the coordinator
  stores data itself. That data then migrates to the shards.
- **Removing a shard:** `DELETE /shards/{id}` moves its data away and
  decommissions the shard, so its heartbeat does not re-add it.
- If a shard is unreachable, the coordinator answers `503`.

## Run locally
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -v
```
Start a cluster. Each command runs in its own terminal:
```powershell
.\.venv\Scripts\python.exe -m uvicorn coordinator:app --port 8000
$env:SHARD_ID="shard-1"; $env:SHARD_URL="http://localhost:8001"; $env:COORDINATOR_URL="http://localhost:8000"; .\.venv\Scripts\python.exe -m uvicorn shard:app --port 8001
$env:SHARD_ID="shard-2"; $env:SHARD_URL="http://localhost:8002"; $env:COORDINATOR_URL="http://localhost:8000"; .\.venv\Scripts\python.exe -m uvicorn shard:app --port 8002
```
Swagger UI is at http://localhost:8000/docs. With Docker running,
`docker compose up --build` does the same thing.

## Deploy to AWS (Task 5)
Infrastructure is in `infra/` (see ADR-004 for the reasoning):
- **Network:** the VPC comes from the Milestone 1 CloudFormation stack
  `milestone1-network`. This stack only reads it.
- **Instances:** 1 coordinator and `shard_count` shards on `t3.micro`, with
  fixed private IPs `10.100.1.10`, `.11` and so on.
- **Security groups:** shards accept traffic only from the coordinator. The
  coordinator accepts clients only from `client_cidrs`.
- **Code delivery:** the app code is embedded in cloud-init `user_data`. A
  code change makes `terraform apply` replace the instances, which is how an
  app deploy happens.

```powershell
cd infra
Copy-Item terraform.tfvars.example terraform.tfvars   # set owner and client_cidrs
# backend.hcl is written by bootstrap\bootstrap.ps1 (see "One-time setup" below)
terraform init -backend-config=backend.hcl
terraform plan
terraform apply
```
After about 2–3 minutes of boot (installing Python and the packages):
```powershell
$U = terraform output -raw coordinator_url
Invoke-RestMethod "$U/health"   # mode: sharded, shards: 3
Invoke-RestMethod "$U/shards"
```
Tear down when you are done, because instances cost money even when idle:
`terraform destroy`.

## CI/CD (Task 6)
The pipeline is `.github/workflows/milestone2.yml` at the repository root. It
runs only when `milestone2/**` or the workflow itself changes.

| Event | Jobs |
|---|---|
| Pull request | `test` (pytest + OpenAPI validation), `validate` (terraform fmt/validate), `plan` (preview shown in the run summary) |
| Push to `main` | `test`, `validate` → **`deploy`**: plan → apply → smoke test |
| Manual run, `action=deploy` | same as a push to `main` |
| Manual run, `action=destroy` | `terraform destroy` (use it after every work session to save credits) |

**Infra and app updates go through the same `terraform apply`:**
- a change in `infra/*.tf` updates the infrastructure;
- a change in `*.py` changes the instances' `user_data`, so Terraform replaces
  them and they boot with the new code.

After the apply, `scripts/smoke_test.py` waits until all shards have
registered, then runs CREATE/READ/EXISTS/QUERY/DELETE through the public API.
For the duration of the test the job opens the coordinator's port for the
runner's IP and closes it afterwards. The same script works by hand:
`python scripts/smoke_test.py http://<ip>:8000 --shards 3`.

State is kept in S3 (`use_lockfile = true` for S3-native locking), so the
pipeline and a laptop see the same infrastructure. A `concurrency` group makes
sure two applies never run at once.

### Setup
The AWS Academy sandbox deletes everything between lab sessions, including
the network stack and the bucket. So repeat step 1 whenever the sandbox has
been reset, and update the three AWS secrets from step 2 every session.
1. **Create the network stack and the state bucket** (from a laptop, with the
   AWS Academy profile active):
   ```powershell
   aws cloudformation deploy --template-file milestone1/as/t.yaml --stack-name milestone1-network
   ```
   ```powershell
   cd milestone2\infra\bootstrap
   .\bootstrap.ps1 -Owner <your-name>      # prints the bucket, writes ..\backend.hcl
   ```
   The bucket is created by an AWS CLI script, not by Terraform. In the sandbox, the
   `voclabs` role is denied `s3:GetBucketObjectLockConfiguration`, and the
   Terraform `aws_s3_bucket` resource calls it on every create and refresh.
   The S3 backend itself does not need that call.
2. **In GitHub, open Settings → Secrets and variables → Actions.**

   Secrets:

   | Name | Value |
   |---|---|
   | `AWS_ACCESS_KEY_ID` | access key of the IAM user |
   | `AWS_SECRET_ACCESS_KEY` | its secret |
   | `AWS_SESSION_TOKEN` | AWS Academy only: the session token (expires with the lab session, update it every time) |

   Variables:

   | Name | Example | Required |
   |---|---|---|
   | `TF_STATE_BUCKET` | `kv-m2-tfstate-<account-id>` | yes |
   | `TF_OWNER` | `your-name` | yes |
   | `CLIENT_CIDRS` | `["203.0.113.7/32"]` | your IP, to call the API yourself |
   | `AWS_REGION` | `us-east-1` | default `us-east-1` |
   | `SHARD_COUNT` | `3` | default `3` |
   | `KEY_NAME` | `vockey` | must equal `key_name` in your `terraform.tfvars`, or CI and the laptop keep replacing the instances |
3. **Optional:** in Settings → Environments → `aws`, add *Required reviewers*.
   Every deploy and destroy then waits for a manual approval.

The AWS Academy sandbox does not allow creating IAM roles, so GitHub OIDC
cannot be used. The pipeline authenticates with the lab's temporary keys from
secrets, so they must be refreshed at the start of each lab session.

Step-by-step verification of all tasks, including AWS Academy: see
[VERIFICATION.md](VERIFICATION.md).

## Benchmark (Task 7)
YCSB 0.17.0 with a custom binding (`bench/`) ran from a client instance
inside the VPC, against 1 and 3 shards. Results and analysis:
[BENCHMARK.md](BENCHMARK.md). In short:
- **Throughput:** ~300 ops/s.
- **Average latency:** ~50 ms at 16 client threads.
- **Scaling:** 3 shards are only 3–8% faster than 1 shard, because the
  single-process coordinator saturates one core.

This is the baseline for M3 and M5.
