# Coordinator: public API for clients, plus shard heartbeats from inside the VPC.
resource "aws_security_group" "coordinator" {
  name        = "${var.project}-coordinator"
  description = "KV coordinator: API for clients and shard registration"
  vpc_id      = local.vpc_id
  tags        = { Name = "${var.project}-coordinator" }
}

# Shards: reachable ONLY from the coordinator.
resource "aws_security_group" "shard" {
  name        = "${var.project}-shard"
  description = "KV shard: internal API, coordinator only"
  vpc_id      = local.vpc_id
  tags        = { Name = "${var.project}-shard" }
}

resource "aws_vpc_security_group_ingress_rule" "coordinator_api_clients" {
  for_each          = toset(var.client_cidrs)
  security_group_id = aws_security_group.coordinator.id
  description       = "Client API"
  ip_protocol       = "tcp"
  from_port         = 8000
  to_port           = 8000
  cidr_ipv4         = each.value
}

resource "aws_vpc_security_group_ingress_rule" "coordinator_api_shards" {
  security_group_id            = aws_security_group.coordinator.id
  description                  = "Shard registration / heartbeat"
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
  referenced_security_group_id = aws_security_group.shard.id
}

resource "aws_vpc_security_group_ingress_rule" "shard_api_coordinator" {
  security_group_id            = aws_security_group.shard.id
  description                  = "Internal shard API from coordinator"
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
  referenced_security_group_id = aws_security_group.coordinator.id
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  for_each = local.key_name == null ? {} : {
    for pair in setproduct(["coordinator", "shard"], var.client_cidrs) : "${pair[0]}-${pair[1]}" => pair
  }
  security_group_id = each.value[0] == "coordinator" ? aws_security_group.coordinator.id : aws_security_group.shard.id
  description       = "SSH for debugging"
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  cidr_ipv4         = each.value[1]
}

# Outbound: needed to install Python packages from PyPI on boot.
resource "aws_vpc_security_group_egress_rule" "all" {
  for_each          = { coordinator = aws_security_group.coordinator.id, shard = aws_security_group.shard.id }
  security_group_id = each.value
  description       = "All outbound"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}
