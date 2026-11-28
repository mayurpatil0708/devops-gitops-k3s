variable "github_org" {
  description = "GitHub organization name"
  type        = string
}

variable "github_repo" {
  description = "GitHub repository name"
  type        = string
}

variable "ecr_repository_arn" {
  description = "ECR repository ARN for push permissions"
  type        = string
}

variable "environment" {
  description = "Environment name"
  type        = string
}