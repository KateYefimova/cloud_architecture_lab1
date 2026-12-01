# Optional YCSB client inside the VPC (Task 7). Benchmarking from a laptop
# would measure internet latency to us-east-1, not the store.
# Enable with -var bench_client=true -var key_name=vockey, then see BENCHMARK.md.

resource "aws_security_group" "bench" {
  count       = var.bench_client ? 1 : 0
  name        = "${var.project}-bench"
  description = "YCSB client: SSH from client_cidrs"
  vpc_id      = local.vpc_id
  tags        = { Name = "${var.project}-bench" }
}

resource "aws_vpc_security_group_ingress_rule" "bench_ssh" {
  for_each          = var.bench_client ? toset(var.client_cidrs) : toset([])
  security_group_id = aws_security_group.bench[0].id
  description       = "SSH"
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  cidr_ipv4         = each.value
}

resource "aws_vpc_security_group_egress_rule" "bench_all" {
  count             = var.bench_client ? 1 : 0
  security_group_id = aws_security_group.bench[0].id
  description       = "All outbound"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "coordinator_api_bench" {
  count                        = var.bench_client ? 1 : 0
  security_group_id            = aws_security_group.coordinator.id
  description                  = "YCSB client"
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
  referenced_security_group_id = aws_security_group.bench[0].id
}

resource "aws_instance" "bench" {
  count                  = var.bench_client ? 1 : 0
  ami                    = data.aws_ami.al2023.id
  instance_type          = var.bench_instance_type
  subnet_id              = local.subnet_id
  vpc_security_group_ids = [aws_security_group.bench[0].id]
  key_name               = local.key_name
  user_data              = <<-EOT
    #cloud-config
    runcmd:
      - dnf install -y java-21-amazon-corretto-headless python3.11
  EOT

  tags = { Name = "${var.project}-bench", Role = "bench" }

  lifecycle {
    ignore_changes = [ami]
    precondition {
      condition     = local.key_name != null
      error_message = "bench_client needs key_name (e.g. \"vockey\" in AWS Academy) to SSH in and run YCSB."
    }
  }
}
