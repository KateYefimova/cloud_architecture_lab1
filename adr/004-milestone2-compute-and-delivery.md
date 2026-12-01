# 4. Milestone 2 Compute Layout and Code Delivery

## Status
Accepted

## Context
Milestone 2 runs one coordinator and N shards. The target is the AWS Academy
sandbox (`voclabs` role, `us-east-1`). Its limits are known from Milestone 1:

* `iam:CreateRole` and `iam:CreatePolicy` are denied, so we cannot create
  instance profiles, ECS task roles or an OIDC role for CI.
* Regions other than `us-east-1` and `us-west-2` are denied by an SCP. In
  Milestone 1, `ec2:CreateVpc` failed in `eu-central-1`.
* Credentials are temporary (with a session token) and expire when the lab
  session ends. Instances are stopped between sessions.

A second account that was available during development (an IAM user in a
shared student account) has a similar profile when probed with read-only and
`--dry-run` calls: EC2, VPC and security groups are allowed; ECR and IAM are
denied.

The VPC comes from the Milestone 1 CloudFormation stack `milestone1-network`
(`milestone1/as/t.yaml`: 10.100.0.0/16, public 10.100.1.0/24, private
10.100.2.0/24, IGW, no NAT). It has to exist in the same region.

## Decision
1. **Separate application stack** (`milestone2/infra`, Terraform). It reads
   the VPC and subnet IDs from the outputs of `milestone1-network`
   (`data "aws_cloudformation_stack"`) and never modifies the network (ADR-002).
2. **One EC2 instance per node** (`t3.micro`): 1 coordinator + `shard_count`
   shards, each running the app as a systemd service.
3. **Public subnet for all nodes, isolation by security groups.** Shards
   accept traffic only from the coordinator's security group; the coordinator
   accepts clients only from `client_cidrs`. The private subnet has no NAT
   gateway (~$33/month, over the sandbox budget), so instances there could not
   install packages.
4. **Fixed private IPs** (`.10` coordinator, `.11+` shards). Shards are
   configured with the coordinator's address, and it stays the same when the
   coordinator is replaced.
5. **Code embedded in `user_data`** (cloud-init `write_files`, gzip+base64).
   No registry and no instance IAM role are needed. Because
   `user_data_replace_on_change = true`, a code change makes `terraform apply`
   replace the instances: an app deploy is an IaC change.

## Alternatives Considered
- **Docker images in ECR:** denied in this account, and pulling also needs an
  instance profile (IAM denied).
- **Public GHCR image or `git clone` on boot:** depends on an external registry
  or repository and on the code being pushed. Worth revisiting in Milestone 3
  if the code outgrows `user_data`.
- **Shards in the private subnet behind a NAT gateway:** better isolation but
  costs more than the whole compute layer.
- **ECS/EKS:** needs IAM roles (task execution role, node role), so not possible here.

## Consequences
- **Positive:** a single `terraform apply` provisions and deploys everything.
  Security groups make shards unreachable from the internet.
- **Negative:**
  - `user_data` is limited to 16 KB (about 13.9 KB is used now; a Terraform
    precondition fails the plan if it is exceeded).
  - Every deploy replaces the instances, and the store is in memory, so a
    deploy wipes data. That is acceptable for Milestone 2; persistence and
    replication come in later milestones.
  - Shards have public IPs, even though no inbound rules allow access through them.
  - In the sandbox, CI uses temporary keys with a session token. These have
    to be refreshed in the GitHub secrets at the start of each lab session.
  - When a lab session ends, AWS Academy wipes the sandbox. On 2026-12-01 we
    observed that the instances were terminated, and the
    `milestone1-network` stack and the state bucket were deleted. Every new
    session starts from nothing: network stack (~45 s), `bootstrap.ps1`
    (~26 s), then `terraform init -reconfigure` and `apply` (~35 s, plus ~60 s
    for cloud-init). This is a strong argument for keeping all of it in code.
  - The Terraform state bucket is created by an AWS CLI script
    (`infra/bootstrap/bootstrap.ps1`), not by Terraform. The sandbox denies
    `s3:GetBucketObjectLockConfiguration`, and the `aws_s3_bucket` resource
    reads it on every create and refresh. The S3 backend does not need it.
