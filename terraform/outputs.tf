output "vpc_id" {
  description = "VPC ID"
  value       = module.vpc.vpc_id
}

output "public_subnet_ids" {
  description = "Public subnet IDs"
  value       = module.vpc.public_subnet_ids
}

output "ecr_repository_url" {
  description = "ECR repository URL"
  value       = module.ecr.repository_url
}

output "ecr_repository_name" {
  description = "ECR repository name"
  value       = module.ecr.repository_name
}

output "github_actions_role_arn" {
  description = "GitHub Actions OIDC role ARN"
  value       = module.github_oidc.role_arn
}

output "k3s_master_public_ip" {
  description = "k3s master public IP"
  value       = module.k3s.master_public_ip
}

output "k3s_master_private_ip" {
  description = "k3s master private IP"
  value       = module.k3s.master_private_ip
}

output "k3s_worker_public_ip" {
  description = "k3s worker public IP"
  value       = module.k3s.worker_public_ip
}

output "k3s_worker_private_ip" {
  description = "k3s worker private IP"
  value       = module.k3s.worker_private_ip
}

output "cloudwatch_log_group_name" {
  description = "CloudWatch log group name"
  value       = module.observability.log_group_name
}

output "cloudwatch_dashboard_name" {
  description = "CloudWatch dashboard name"
  value       = module.observability.dashboard_name
}

output "cloudwatch_dashboard_url" {
  description = "CloudWatch dashboard URL"
  value       = module.observability.dashboard_url
}

output "cloudwatch_cpu_alarm_names" {
  description = "CloudWatch CPU alarm names"
  value       = module.observability.cpu_alarm_names
}

output "kubeconfig_ssh_command" {
  description = "SSH command to fetch kubeconfig from master node"
  value       = "ssh -i ~/.ssh/${var.ssh_key_name} ubuntu@${module.k3s.master_public_ip} 'sudo cat /etc/rancher/k3s/k3s.yaml' | sed 's/127.0.0.1/${module.k3s.master_public_ip}/'"
}