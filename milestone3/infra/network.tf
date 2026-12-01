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

locals {
  coordinator_ip = cidrhost(data.aws_subnet.public.cidr_block, 10)
  shard_ips      = [for i in range(var.shard_count) : cidrhost(data.aws_subnet.public.cidr_block, 11 + i)]
}
