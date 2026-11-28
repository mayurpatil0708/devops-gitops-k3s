module "vpc" {
  source = "./modules/vpc"

  vpc_cidr            = var.vpc_cidr
  public_subnet_cidrs = var.public_subnet_cidrs
  environment         = var.environment
}

module "ecr" {
  source = "./modules/ecr"

  repository_name = var.ecr_repository_name
  environment     = var.environment
}

module "github_oidc" {
  source = "./modules/github-oidc"

  github_org         = var.github_org
  github_repo        = var.github_repo
  ecr_repository_arn = module.ecr.repository_arn
  environment        = var.environment
}

module "k3s" {
  source = "./modules/k3s"

  instance_type      = var.instance_type
  ami_id             = var.ami_id
  ssh_key_name       = var.ssh_key_name
  k3s_version        = var.k3s_version
  argocd_version     = var.argocd_version
  ecr_repository_url = module.ecr.repository_url
  vpc_id             = module.vpc.vpc_id
  public_subnet_ids  = module.vpc.public_subnet_ids
  master_sg_id       = module.vpc.k3s_master_sg_id
  worker_sg_id       = module.vpc.k3s_worker_sg_id
  environment        = var.environment
}

module "observability" {
  source = "./modules/observability"

  log_group_name               = "/aws/ec2/k3s"
  log_retention_days           = var.cloudwatch_log_retention_days
  k3s_master_instance_id       = module.k3s.master_instance_id
  k3s_worker_instance_id       = module.k3s.worker_instance_id
  cpu_alarm_threshold          = var.cpu_alarm_threshold
  cpu_alarm_evaluation_periods = var.cpu_alarm_evaluation_periods
  environment                  = var.environment
}