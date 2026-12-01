variable "region" {
  description = "AWS region. AWS Academy sandbox allows us-east-1 (eu-central-1 is denied by SCP). Must match the network stack."
  type        = string
  default     = "us-east-1"
}

variable "project" {
  description = "Name prefix for every resource (the AWS account is shared, keep it unique)."
  type        = string
  default     = "kv-m2"
}

variable "owner" {
  description = "Value of the Owner tag, to tell your resources apart in the shared account."
  type        = string
}

variable "network_stack_name" {
  description = "CloudFormation stack from Milestone 1 that owns the VPC (ADR-002: network is a separate stack)."
  type        = string
  default     = "milestone1-network"
}

variable "shard_count" {
  description = "Number of shard nodes."
  type        = number
  default     = 3

  validation {
    condition     = var.shard_count >= 1 && var.shard_count <= 10
    error_message = "shard_count must be between 1 and 10."
  }
}

variable "instance_type" {
  description = "EC2 type for coordinator and shards."
  type        = string
  default     = "t3.micro"
}

variable "client_cidrs" {
  description = "CIDRs allowed to call the coordinator API on :8000 (and SSH, if key_name is set). Use your public IP as x.x.x.x/32."
  type        = list(string)

  validation {
    condition     = alltrue([for c in var.client_cidrs : can(cidrhost(c, 0))])
    error_message = "Every entry must be a valid CIDR, e.g. 203.0.113.7/32."
  }
}

variable "key_name" {
  description = "Existing EC2 key pair for SSH debugging. null = no SSH access."
  type        = string
  default     = null
}

variable "vnodes" {
  description = "Virtual nodes per shard on the consistent hashing ring."
  type        = number
  default     = 100
}

variable "bench_client" {
  description = "Create a YCSB client instance in the same subnet (Task 7). Needs key_name for SSH."
  type        = bool
  default     = false
}

variable "bench_instance_type" {
  description = "EC2 type of the YCSB client; keep it bigger than the nodes so the client is not the bottleneck."
  type        = string
  default     = "t3.small"
}
