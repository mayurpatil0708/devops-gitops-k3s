data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd/ubuntu-noble-24.04-amd64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

locals {
  ecr_registry_host = replace(var.ecr_repository_url, "/.*", "")
}

resource "aws_iam_role" "k3s_node" {
  name = "${var.environment}-k3s-node-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Service = "ec2.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "k3s_node_ecr" {
  role       = aws_iam_role.k3s_node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
}

resource "aws_iam_role_policy_attachment" "k3s_node_cwagent" {
  role       = aws_iam_role.k3s_node.name
  policy_arn = "arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy"
}

resource "aws_iam_role_policy_attachment" "k3s_node_ssm" {
  role       = aws_iam_role.k3s_node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "k3s_node_ssm_parameters" {
  name = "${var.environment}-k3s-node-ssm-parameters"
  role = aws_iam_role.k3s_node.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ssm:PutParameter",
          "ssm:GetParameter",
          "ssm:GetParameters"
        ]
        Resource = "arn:aws:ssm:*:*:parameter/k3s/*"
      }
    ]
  })
}

resource "aws_iam_instance_profile" "k3s_node" {
  name = "${var.environment}-k3s-node-profile"
  role = aws_iam_role.k3s_node.name
}

resource "aws_instance" "master" {
  ami                    = var.ami_id != "" ? var.ami_id : data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  key_name               = var.ssh_key_name
  vpc_security_group_ids = [var.master_sg_id]
  subnet_id              = var.public_subnet_ids[0]
  iam_instance_profile   = aws_iam_instance_profile.k3s_node.name
  user_data = templatefile("${path.module}/templates/master_userdata.sh.tftpl", {
    k3s_version        = var.k3s_version
    argocd_version     = var.argocd_version
    ecr_repository_url = var.ecr_repository_url
    ecr_registry_host  = local.ecr_registry_host
  })
  metadata_options {
    http_tokens = "required"
  }

  tags = {
    Name = "${var.environment}-k3s-master"
    Role = "master"
  }
}

resource "aws_instance" "worker" {
  ami                    = var.ami_id != "" ? var.ami_id : data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  key_name               = var.ssh_key_name
  vpc_security_group_ids = [var.worker_sg_id]
  subnet_id              = var.public_subnet_ids[1]
  iam_instance_profile   = aws_iam_instance_profile.k3s_node.name
  user_data = templatefile("${path.module}/templates/worker_userdata.sh.tftpl", {
    k3s_version        = var.k3s_version
    argocd_version     = var.argocd_version
    ecr_repository_url = var.ecr_repository_url
    ecr_registry_host  = local.ecr_registry_host
  })
  metadata_options {
    http_tokens = "required"
  }

  tags = {
    Name = "${var.environment}-k3s-worker"
    Role = "worker"
  }
}