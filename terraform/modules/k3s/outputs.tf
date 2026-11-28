output "master_instance_id" {
  description = "k3s master instance ID"
  value       = aws_instance.master.id
}

output "master_public_ip" {
  description = "k3s master public IP"
  value       = aws_instance.master.public_ip
}

output "master_private_ip" {
  description = "k3s master private IP"
  value       = aws_instance.master.private_ip
}

output "worker_instance_id" {
  description = "k3s worker instance ID"
  value       = aws_instance.worker.id
}

output "worker_public_ip" {
  description = "k3s worker public IP"
  value       = aws_instance.worker.public_ip
}

output "worker_private_ip" {
  description = "k3s worker private IP"
  value       = aws_instance.worker.private_ip
}

output "node_iam_role_arn" {
  description = "Node IAM role ARN"
  value       = aws_iam_role.k3s_node.arn
}