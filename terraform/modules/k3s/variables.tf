variable "instance_type" {
  description = "EC2 instance type for k3s nodes"
  type        = string
}

variable "ami_id" {
  description = "AMI ID for Ubuntu 24.04 LTS"
  type        = string
}

variable "ssh_key_name" {
  description = "SSH key pair name"
  type        = string
}

variable "k3s_version" {
  description = "k3s version to install"
  type        = string
}

variable "argocd_version" {
  description = "ArgoCD version to install"
  type        = string
}

variable "ecr_repository_url" {
  description = "ECR repository URL"
  type        = string
}

variable "vpc_id" {
  description = "VPC ID"
  type        = string
}

variable "public_subnet_ids" {
  description = "Public subnet IDs"
  type        = list(string)
}

variable "master_sg_id" {
  description = "Master security group ID"
  type        = string
}

variable "worker_sg_id" {
  description = "Worker security group ID"
  type        = string
}

variable "environment" {
  description = "Environment name"
  type        = string
}