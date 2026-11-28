# DevOps GitOps k3s Portfolio Project

A modular, industry-best-practice DevOps GitOps portfolio project on AWS featuring Python (FastAPI), Docker, modular Terraform, self-managed k3s (1 Master + 1 Worker), AWS ECR, GitHub Actions (OIDC), ArgoCD (GitOps), and AWS CloudWatch Dashboard + Alarms.

---

## Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              AWS Cloud (us-east-1)                           │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │                           VPC (10.0.0.0/16)                           │   │
│  │  ┌─────────────────────┐    ┌─────────────────────┐                  │   │
│  │  │  Public Subnet 1    │    │  Public Subnet 2    │                  │   │
│  │  │  (10.0.1.0/24)      │    │  (10.0.2.0/24)      │                  │   │
│  │  │                     │    │                     │                  │   │
│  │  │  ┌───────────────┐  │    │  ┌───────────────┐  │                  │   │
│  │  │  │ k3s Master    │  │    │  │ k3s Worker    │  │                  │   │
│  │  │  │ (t3.small)    │  │    │  │ (t3.small)    │  │                  │   │
│  │  │  │               │  │    │  │               │  │                  │   │
│  │  │  │ • k3s Server  │  │    │  │ • k3s Agent   │  │                  │   │
│  │  │  │ • ArgoCD      │  │    │  │ • CWAgent     │  │                  │   │
│  │  │  │ • CWAgent     │  │    │  │               │  │                  │   │
│  │  │  └───────┬───────┘  │    │  └───────┬───────┘  │                  │   │
│  │  │          │          │    │          │          │                  │   │
│  │  │    SG:   │          │    │    SG:   │          │                  │   │
│  │  │  22,80,  │          │    │  22,80,  │          │                  │   │
│  │  │  443,6443│          │    │  443     │          │                  │   │
│  │  └──────────┼──────────┘    └──────────┼──────────┘                  │   │
│  │             │                          │                              │   │
│  │             │    Internal (SG rules)   │                              │   │
│  │             │  8472/UDP (Flannel)      │                              │   │
│  │             │  10250/TCP (kubelet)     │                              │   │
│  │             └──────────────────────────┘                              │   │
│  └──────────────────────────────────────────────────────────────────────┘   │
│           │                    │                    │                       │
│           ▼                    ▼                    ▼                       │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐             │
│  │   AWS ECR       │  │  GitHub OIDC    │  │  CloudWatch     │             │
│  │  (Private Repo) │  │  (IAM Role)     │  │  (Dashboard +   │             │
│  │  Scan on Push   │  │  Least Privilege│  │   Alarms)       │             │
│  └─────────────────┘  └─────────────────┘  └─────────────────┘             │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    │ GitHub Actions (OIDC)
                                    ▼
                         ┌─────────────────┐
                         │  GitHub Repo    │
                         │  (GitOps)       │
                         │  gitops/app/    │
                         └─────────────────┘
                                    │
                                    │ ArgoCD Sync
                                    ▼
                         ┌─────────────────┐
                         │  k3s Cluster    │
                         │  (ArgoCD)       │
                         └─────────────────┘
```

---

## Prerequisites

- **AWS Account** with appropriate permissions (EC2, VPC, ECR, IAM, CloudWatch, SSM)
- **GitHub Repository** for GitOps and CI/CD
- **SSH Key Pair** in AWS EC2 (for accessing k3s nodes)
- **Local Tools**:
  - Terraform >= 1.6
  - Docker / Podman
  - kubectl
  - yq (for CI/CD image updates)
  - Python 3.12+ (for local testing)

---

## Quick Start: Local Verification (No AWS Required)

```bash
# 1. Clone the repository
git clone <your-repo-url>
cd devops-gitops-k3s-project

# 2. Run unit tests in virtual environment
cd app
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -v
# Expected: 19 passed

# 3. Build Docker image (if Docker/Podman is running)
docker build -t devops-gitops-app:test ./app

# 4. Validate Terraform configuration
cd ../terraform
terraform fmt -check -recursive
terraform init -backend=false
terraform validate

# 5. Validate YAML files
python3 -c "
import yaml, sys
for f in sys.argv[1:]:
    with open(f) as fp:
        yaml.safe_load(fp)
    print(f'✓ {f} parses OK')
" ../gitops/app/*.yaml ../gitops/argocd/*.yaml ../.github/workflows/*.yml
```

---

## AWS Deployment

### 1. Configure GitHub OIDC

Before running Terraform, you need to set up GitHub OIDC. The Terraform `github-oidc` module creates:

- An OIDC provider for `token.actions.githubusercontent.com`
- An IAM role scoped to your GitHub repo with least-privilege ECR push permissions

**Required GitHub Secrets/Variables:**
| Name | Type | Value |
|------|------|-------|
| `AWS_ROLE_ARN` | Secret | Output from `terraform apply`: `github_actions_role_arn` |
| `AWS_REGION` | Variable | `us-east-1` (or your region) |
| `ECR_REPOSITORY` | Variable | `fastapi-service` |

### 2. Prepare Terraform Variables

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your values:
# - github_org: your GitHub organization
# - github_repo: your GitHub repository
# - ssh_key_name: existing AWS EC2 key pair name
```

### 3. Initialize and Apply Terraform

```bash
# Initialize
terraform init

# Plan (review changes)
terraform plan

# Apply
terraform apply
```

**Expected outputs after apply:**
- `vpc_id`, `public_subnet_ids`
- `ecr_repository_url`, `ecr_repository_name`
- `github_actions_role_arn` → **Add to GitHub Secrets as `AWS_ROLE_ARN`**
- `k3s_master_public_ip`, `k3s_master_private_ip`
- `k3s_worker_public_ip`, `k3s_worker_private_ip`
- `cloudwatch_log_group_name`, `cloudwatch_dashboard_name`, `cloudwatch_dashboard_url`
- `cloudwatch_cpu_alarm_names`
- `kubeconfig_ssh_command`

### 4. Fetch k3s kubeconfig

```bash
# Use the output command from terraform
ssh -i ~/.ssh/<your-key> ubuntu@<master-public-ip> 'sudo cat /etc/rancher/k3s/k3s.yaml' | sed 's/127.0.0.1/<master-public-ip>/'

# Save to ~/.kube/config or use KUBECONFIG env var
export KUBECONFIG=/path/to/k3s.yaml
kubectl get nodes
# Should show master and worker in Ready state
```

### 5. Access ArgoCD UI

```bash
# Get ArgoCD admin password
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath="{.data.password}" | base64 -d

# Port-forward to access UI
kubectl port-forward -n argocd svc/argocd-server 8080:80

# Open http://localhost:8080
# Username: admin
# Password: (from above command)
```

### 6. Verify CloudWatch Dashboard

1. Open the `cloudwatch_dashboard_url` from Terraform output
2. Verify widgets show:
   - EC2 CPU Utilization (Master & Worker)
   - Memory Utilization (CWAgent)
   - Disk Utilization (CWAgent)
   - Logs Insights (ERROR logs)

### 7. Trigger First Deployment

Push to `main` branch to trigger GitHub Actions CI/CD:

```bash
git add .
git commit -m "Initial deployment"
git push origin main
```

Watch the workflow at: `https://github.com/<org>/<repo>/actions`

ArgoCD will automatically sync the updated image to the cluster.

---

## GitHub OIDC Setup Details

The Terraform `github-oidc` module creates:

1. **OIDC Provider**: `arn:aws:iam::<account>:oidc-provider/token.actions.githubusercontent.com`
2. **IAM Role**: `<env>-github-actions-ecr-push` with trust policy:
   ```json
   {
     "Effect": "Allow",
     "Principal": { "Federated": "<oidc-provider-arn>" },
     "Action": "sts:AssumeRoleWithWebIdentity",
     "Condition": {
       "StringLike": {
         "token.actions.githubusercontent.com:sub": "repo:<org>/<repo>:*"
       }
     }
   }
   ```
3. **IAM Policy**: Least-privilege ECR push permissions:
   - `ecr:GetAuthorizationToken` on `*`
   - `ecr:BatchCheckLayerAvailability`, `ecr:CompleteLayerUpload`, `ecr:InitiateLayerUpload`, `ecr:PutImage`, `ecr:UploadLayerPart` on the specific ECR repository ARN

**No static AWS credentials are used anywhere.**

---

## Project Structure

```
.
├── app/                          # FastAPI microservice
│   ├── src/
│   │   ├── main.py              # App factory, endpoints
│   │   ├── config.py            # Settings via pydantic-settings
│   │   ├── logging_config.py    # Structured JSON logging
│   │   ├── models.py            # (unused, kept for reference)
│   │   └── database.py          # (unused, kept for reference)
│   ├── tests/                   # Unit tests (19 tests)
│   ├── Dockerfile               # Multi-stage, non-root (UID 10001)
│   ├── requirements.txt         # Runtime deps
│   └── requirements-dev.txt     # Test deps
├── terraform/                   # Modular Terraform
│   ├── versions.tf              # Terraform >= 1.6, AWS ~> 5.45
│   ├── providers.tf             # AWS provider + default_tags
│   ├── variables.tf             # Root variables
│   ├── main.tf                  # Module composition
│   ├── outputs.tf               # Root outputs
│   ├── terraform.tfvars.example
│   └── modules/
│       ├── vpc/                 # VPC, subnets, IGW, SG rules
│       ├── ecr/                 # ECR repo + lifecycle policy
│       ├── github-oidc/         # OIDC provider + IAM role
│       ├── k3s/                 # EC2 master/worker + user_data
│       └── observability/       # CW Log Group, Dashboard, Alarms
├── gitops/                      # GitOps manifests
│   ├── app/
│   │   ├── deployment.yaml      # Deployment (replicas=2, probes, securityContext)
│   │   ├── service.yaml         # ClusterIP Service (80->8000)
│   │   └── ingress.yaml         # Traefik Ingress
│   └── argocd/
│       └── application.yaml     # ArgoCD Application (auto-sync, prune, selfHeal)
├── .github/workflows/
│   ├── ci-cd.yml               # Test, build, push, update GitOps
│   └── terraform-pr.yml        # Terraform fmt/validate on PR
├── e2e_tests/                   # 4-tier E2E test suite
├── pyproject.toml               # Root pytest config
├── PROJECT.md                   # Architecture & contracts
├── HANDOVER.md                  # Project status & next steps
├── TEST_INFRA.md                # E2E test infrastructure
└── README.md                    # This file
```

---

## Key Design Decisions

| Area | Decision | Rationale |
|------|----------|-----------|
| **Terraform** | Modular (5 modules) | Separation of concerns, reusability, testability |
| **Security Groups** | Standalone `aws_vpc_security_group_{ingress,egress}_rule` | Least-privilege, explicit rules, no inline SG rules |
| **ECR** | `scan_on_push=true`, lifecycle (keep 10), AES256 | Security, cost control, compliance |
| **GitHub Auth** | OIDC only, no static keys | Zero long-lived credentials, short-lived tokens |
| **k3s** | 1 Master + 1 Worker, IMDSv2, `--tls-san` | Production-like, secure API access |
| **ArgoCD** | Helm install, auto-sync (prune, selfHeal) | GitOps best practices, drift detection |
| **CloudWatch** | CWAgent for memory/disk, Dashboard + Alarms | Full observability stack |
| **Container** | Non-root UID 10001, readOnlyRootFilesystem, HEALTHCHECK | Hardened runtime, security best practices |

---

## Cleanup

To destroy all AWS resources:

```bash
cd terraform
terraform destroy
```

**Note**: This will delete:
- EC2 instances (master + worker)
- VPC, subnets, IGW, security groups
- ECR repository (all images)
- IAM roles, policies, OIDC provider
- CloudWatch log group, dashboard, alarms
- SSM parameters (k3s node token)

---

## Troubleshooting

### k3s Nodes Not Ready
```bash
# SSH to master
ssh -i ~/.ssh/<key> ubuntu@<master-ip>
sudo systemctl status k3s
sudo journalctl -u k3s -f

# Check worker join
ssh -i ~/.ssh/<key> ubuntu@<worker-ip>
sudo journalctl -u k3s-agent -f
```

### ArgoCD Not Syncing
```bash
kubectl -n argocd get application fastapi-service
kubectl -n argocd logs -l app.kubernetes.io/name=argocd-application-controller
```

### ECR Pull Errors
```bash
# Check registries.yaml on nodes
ssh -i ~/.ssh/<key> ubuntu@<node-ip> 'cat /etc/rancher/k3s/registries.yaml'

# Manual ECR login test
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin <account>.dkr.ecr.us-east-1.amazonaws.com
```

### GitHub Actions OIDC Fails
- Verify `AWS_ROLE_ARN` secret matches Terraform output `github_actions_role_arn`
- Check OIDC provider thumbprint: `6938fd4d98bab03faadb97b34396831e3780aea1`
- Ensure repo subject format: `repo:<org>/<repo>:*`

---

## License

MIT License - feel free to use this as a template for your own projects.