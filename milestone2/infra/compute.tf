data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-kernel-6.*-x86_64"]
  }
}

locals {
  # CI passes an unset GitHub variable as ""; treat it like null (no key pair).
  key_name = var.key_name == "" ? null : var.key_name

  app_dir = "${path.module}/.."
  app_files = {
    for f in ["coordinator.py", "shard.py", "cluster.py", "hash_ring.py", "storage.py", "requirements.txt"] :
    f => base64gzip(file("${local.app_dir}/${f}"))
  }

  coordinator_url = "http://${local.coordinator_ip}:8000"

  coordinator_user_data = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    role      = "coordinator"
    module    = "coordinator"
    app_files = local.app_files
    env       = { VNODES = var.vnodes }
  })

  shard_user_data = [
    for i in range(var.shard_count) : templatefile("${path.module}/cloud-init.yaml.tftpl", {
      role      = "shard-${i + 1}"
      module    = "shard"
      app_files = local.app_files
      env = {
        SHARD_ID        = "shard-${i + 1}"
        SHARD_URL       = "http://${local.shard_ips[i]}:8000"
        COORDINATOR_URL = local.coordinator_url
      }
    })
  ]
}

resource "aws_instance" "coordinator" {
  ami                         = data.aws_ami.al2023.id
  instance_type               = var.instance_type
  subnet_id                   = local.subnet_id
  private_ip                  = local.coordinator_ip
  vpc_security_group_ids      = [aws_security_group.coordinator.id]
  key_name                    = local.key_name
  user_data                   = local.coordinator_user_data
  user_data_replace_on_change = true

  root_block_device {
    volume_type = "gp3"
    volume_size = 8
  }

  tags = { Name = "${var.project}-coordinator", Role = "coordinator" }

  lifecycle {
    # A newer AMI alone must not recreate the cluster.
    ignore_changes = [ami]
    precondition {
      condition     = length(local.coordinator_user_data) <= 16384
      error_message = "user_data exceeds the 16 KB EC2 limit: the embedded app is too large."
    }
  }
}

resource "aws_instance" "shard" {
  count                       = var.shard_count
  ami                         = data.aws_ami.al2023.id
  instance_type               = var.instance_type
  subnet_id                   = local.subnet_id
  private_ip                  = local.shard_ips[count.index]
  vpc_security_group_ids      = [aws_security_group.shard.id]
  key_name                    = local.key_name
  user_data                   = local.shard_user_data[count.index]
  user_data_replace_on_change = true

  root_block_device {
    volume_type = "gp3"
    volume_size = 8
  }

  tags = { Name = "${var.project}-shard-${count.index + 1}", Role = "shard" }

  lifecycle {
    ignore_changes = [ami]
    precondition {
      condition     = length(local.shard_user_data[count.index]) <= 16384
      error_message = "user_data exceeds the 16 KB EC2 limit: the embedded app is too large."
    }
  }
}
