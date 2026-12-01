# The VPC is NOT created here. It belongs to the Milestone 1 network stack
# (CloudFormation, milestone1/as/t.yaml) and is read through its outputs,
# so redeploying the application can never touch the network (ADR-002).

data "aws_cloudformation_stack" "network" {
  name = var.network_stack_name
}

locals {
  vpc_id    = data.aws_cloudformation_stack.network.outputs["VpcId"]
  subnet_id = data.aws_cloudformation_stack.network.outputs["PublicSubnetId"]
}

data "aws_subnet" "public" {
  id = local.subnet_id
}

# Fixed private IPs: shards are configured with the coordinator address, and
# the coordinator keeps the same address when it is replaced on a deploy.
locals {
  coordinator_ip = cidrhost(data.aws_subnet.public.cidr_block, 10)
  shard_ips      = [for i in range(var.shard_count) : cidrhost(data.aws_subnet.public.cidr_block, 11 + i)]
}
