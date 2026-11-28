output "vpc_id" {
  description = "VPC ID"
  value       = aws_vpc.main.id
}

output "public_subnet_ids" {
  description = "Public subnet IDs"
  value       = aws_subnet.public[*].id
}

output "k3s_master_sg_id" {
  description = "k3s master security group ID"
  value       = aws_security_group.k3s_master.id
}

output "k3s_worker_sg_id" {
  description = "k3s worker security group ID"
  value       = aws_security_group.k3s_worker.id
}