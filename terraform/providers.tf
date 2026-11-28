provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "devops-gitops-k3s"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}