variable "aws_region" {
  description = "AWS region for all resources"
  type        = string
  default     = "ap-south-1"
}

variable "environment" {
  description = "Environment name (e.g., dev, staging, prod)"
  type        = string
  default     = "dev"
}

variable "vpc_cidr" {
  description = "CIDR block for VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "public_subnet_cidrs" {
  description = "List of CIDR blocks for public subnets"
  type        = list(string)
  default     = ["10.0.1.0/24", "10.0.2.0/24"]
}

variable "ecr_repository_name" {
  description = "Name of the ECR repository"
  type        = string
  default     = "fastapi-service"
}

variable "github_org" {
  description = "GitHub organization name for OIDC"
  type        = string
}

variable "github_repo" {
  description = "GitHub repository name for OIDC"
  type        = string
}

variable "instance_type" {
  description = "EC2 instance type for k3s nodes"
  type        = string
  default     = "t3.small"
}

variable "ami_id" {
  description = "AMI ID for Ubuntu 24.04 LTS (optional, will use latest if not specified)"
  type        = string
  default     = ""
}

variable "ssh_key_name" {
  description = "Name of the SSH key pair for EC2 instances"
  type        = string
}

variable "k3s_version" {
  description = "Version of k3s to install"
  type        = string
  default     = "v1.30.4+k3s1"
}

variable "argocd_version" {
  description = "Version of ArgoCD to install"
  type        = string
  default     = "v2.12.5"
}

variable "cloudwatch_log_retention_days" {
  description = "CloudWatch log retention in days"
  type        = number
  default     = 30
}

variable "cpu_alarm_threshold" {
  description = "CPU utilization threshold for CloudWatch alarm (percentage)"
  type        = number
  default     = 80
}

variable "cpu_alarm_evaluation_periods" {
  description = "Number of evaluation periods for CPU alarm"
  type        = number
  default     = 3
}