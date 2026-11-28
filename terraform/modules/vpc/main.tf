resource "aws_vpc" "main" {
  cidr_block           = var.vpc_cidr
  enable_dns_hostnames = true
  enable_dns_support   = true

  tags = {
    Name = "${var.environment}-vpc"
  }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "${var.environment}-igw"
  }
}

resource "aws_subnet" "public" {
  count                   = length(var.public_subnet_cidrs)
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.public_subnet_cidrs[count.index]
  map_public_ip_on_launch = true
  availability_zone       = data.aws_availability_zones.available.names[count.index]

  tags = {
    Name = "${var.environment}-public-${count.index + 1}"
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = {
    Name = "${var.environment}-public-rt"
  }
}

resource "aws_route_table_association" "public" {
  count          = length(var.public_subnet_cidrs)
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_security_group" "k3s_master" {
  name        = "${var.environment}-k3s-master-sg"
  description = "Security group for k3s master node"
  vpc_id      = aws_vpc.main.id

  tags = {
    Name = "${var.environment}-k3s-master-sg"
  }
}

resource "aws_security_group" "k3s_worker" {
  name        = "${var.environment}-k3s-worker-sg"
  description = "Security group for k3s worker node"
  vpc_id      = aws_vpc.main.id

  tags = {
    Name = "${var.environment}-k3s-worker-sg"
  }
}

# Standalone ingress/egress rules for least-privilege

# SSH (22) - allow from anywhere (restrict in production)
resource "aws_vpc_security_group_ingress_rule" "master_ssh" {
  security_group_id = aws_security_group.k3s_master.id
  description       = "SSH access"
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "worker_ssh" {
  security_group_id = aws_security_group.k3s_worker.id
  description       = "SSH access"
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  cidr_ipv4         = "0.0.0.0/0"
}

# HTTP (80) - for ingress
resource "aws_vpc_security_group_ingress_rule" "master_http" {
  security_group_id = aws_security_group.k3s_master.id
  description       = "HTTP ingress"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "worker_http" {
  security_group_id = aws_security_group.k3s_worker.id
  description       = "HTTP ingress"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  cidr_ipv4         = "0.0.0.0/0"
}

# HTTPS (443) - for ingress
resource "aws_vpc_security_group_ingress_rule" "master_https" {
  security_group_id = aws_security_group.k3s_master.id
  description       = "HTTPS ingress"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "worker_https" {
  security_group_id = aws_security_group.k3s_worker.id
  description       = "HTTPS ingress"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}

# k3s API (6443) - allow from anywhere (restrict in production)
resource "aws_vpc_security_group_ingress_rule" "master_k3s_api" {
  security_group_id = aws_security_group.k3s_master.id
  description       = "k3s API server"
  ip_protocol       = "tcp"
  from_port         = 6443
  to_port           = 6443
  cidr_ipv4         = "0.0.0.0/0"
}

# Internal node-to-node communication
# Flannel VXLAN (8472/UDP)
resource "aws_vpc_security_group_ingress_rule" "master_flannel" {
  security_group_id            = aws_security_group.k3s_master.id
  description                  = "Flannel VXLAN"
  ip_protocol                  = "udp"
  from_port                    = 8472
  to_port                      = 8472
  referenced_security_group_id = aws_security_group.k3s_worker.id
}

resource "aws_vpc_security_group_ingress_rule" "worker_flannel" {
  security_group_id            = aws_security_group.k3s_worker.id
  description                  = "Flannel VXLAN"
  ip_protocol                  = "udp"
  from_port                    = 8472
  to_port                      = 8472
  referenced_security_group_id = aws_security_group.k3s_master.id
}

# kubelet API (10250/TCP)
resource "aws_vpc_security_group_ingress_rule" "master_kubelet" {
  security_group_id            = aws_security_group.k3s_master.id
  description                  = "kubelet API"
  ip_protocol                  = "tcp"
  from_port                    = 10250
  to_port                      = 10250
  referenced_security_group_id = aws_security_group.k3s_worker.id
}

resource "aws_vpc_security_group_ingress_rule" "worker_kubelet" {
  security_group_id            = aws_security_group.k3s_worker.id
  description                  = "kubelet API"
  ip_protocol                  = "tcp"
  from_port                    = 10250
  to_port                      = 10250
  referenced_security_group_id = aws_security_group.k3s_master.id
}

# Egress rules - allow all outbound
resource "aws_vpc_security_group_egress_rule" "master_all" {
  security_group_id = aws_security_group.k3s_master.id
  description       = "All outbound"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_egress_rule" "worker_all" {
  security_group_id = aws_security_group.k3s_worker.id
  description       = "All outbound"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

data "aws_availability_zones" "available" {
  state = "available"
}