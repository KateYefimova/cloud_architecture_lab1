output "coordinator_url" {
  description = "Public API endpoint"
  value       = "http://${aws_instance.coordinator.public_ip}:8000"
}

output "coordinator_private_ip" {
  value = aws_instance.coordinator.private_ip
}

output "shards" {
  description = "Shard id => private address (reachable only from the coordinator)"
  value       = { for i, s in aws_instance.shard : "shard-${i + 1}" => "http://${s.private_ip}:8000" }
}

output "user_data_bytes" {
  description = "Size of the largest user_data vs the 16384 B EC2 limit"
  value       = max(length(local.coordinator_user_data), [for u in local.shard_user_data : length(u)]...)
}

output "coordinator_security_group_id" {
  description = "CI temporarily opens :8000 here for the runner's IP during the smoke test"
  value       = aws_security_group.coordinator.id
}

output "bench_public_ip" {
  description = "SSH: ssh -i labsuser.pem ec2-user@<ip> (only with bench_client = true)"
  value       = var.bench_client ? aws_instance.bench[0].public_ip : null
}
