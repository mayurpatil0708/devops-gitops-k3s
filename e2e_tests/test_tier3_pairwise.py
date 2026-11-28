"""Tier 3: Cross-Feature Pairwise Integration E2E Tests (15 tests).

Verifies interface contracts across App, Docker, Terraform, GitOps, CI/CD, and README.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

from conftest import (
    ensure_test_image,
    extract_hcl_block_names,
    find_pytest_cmd,
    http_request,
    load_yaml_single,
    parse_stdout_json_lines,
    pytest,
    r4_clean_env,
    read_tf_dir,
    run_container_ephemeral,
    run_terraform_cold_checks,
    run_uvicorn_server,
    strip_hcl_comments,
)

if pytest is not None:
    pytestmark = pytest.mark.tier3


def test_pair_f1_f10_app_endpoints_match_k8s_probes_and_ports(project_root: Path) -> None:
    """F1 <-> F10: Live app port/probes match Deployment & Service manifests."""
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    svc = load_yaml_single(project_root / "gitops" / "app" / "service.yaml")
    container = dep["spec"]["template"]["spec"]["containers"][0]
    live_path = container["livenessProbe"]["httpGet"]["path"]
    ready_path = container["readinessProbe"]["httpGet"]["path"]
    container_ports = [p["containerPort"] for p in container["ports"]]
    assert 8000 in container_ports
    assert any(p["targetPort"] in (8000, "http") for p in svc["spec"]["ports"])

    with run_uvicorn_server() as srv:
        s_live, _, b_live = http_request(f"{srv.base_url}{live_path}")
        s_ready, _, b_ready = http_request(f"{srv.base_url}{ready_path}")
    assert s_live == 200 and json.loads(b_live) == {"status": "healthy"}
    assert s_ready == 200 and json.loads(b_ready) == {"status": "ready"}


def test_pair_f4_f10_dockerfile_uid_10001_matches_k8s_security_context(project_root: Path) -> None:
    """F4 <-> F10: Dockerfile non-root UID/GID 10001 matches Deployment securityContext."""
    df = (project_root / "app" / "Dockerfile").read_text(encoding="utf-8")
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    assert re.search(r"^\s*USER\s+10001:10001\s*$", df, flags=re.MULTILINE)
    assert re.search(r"^\s*EXPOSE\s+8000\b", df, flags=re.MULTILINE)
    pod_sc = dep["spec"]["template"]["spec"].get("securityContext", {})
    c_sc = dep["spec"]["template"]["spec"]["containers"][0].get("securityContext", {})
    assert (c_sc.get("runAsUser") or pod_sc.get("runAsUser")) == 10001
    assert (c_sc.get("runAsGroup") or pod_sc.get("runAsGroup")) == 10001
    assert pod_sc.get("fsGroup") == 10001


def test_pair_f1_f4_f10_container_runs_under_k8s_readonly_security_constraints(project_root: Path) -> None:
    """F1 <-> F4 <-> F10: Built container runs with UID 10001 + read-only root + /tmp tmpfs."""
    tag = ensure_test_image()
    with run_container_ephemeral(
        tag,
        extra_run_args=[
            "--user", "10001:10001",
            "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid",
            "--cap-drop", "ALL",
        ],
    ) as (base_url, _):
        assert http_request(f"{base_url}/health")[0] == 200
        assert http_request(f"{base_url}/ready")[0] == 200
        assert http_request(f"{base_url}/")[0] == 200


def test_pair_f2_f3_unit_tests_and_live_app_share_json_log_schema(project_root: Path) -> None:
    """F2 <-> F3: Unit test suite passes and live app emits valid JSON log schema."""
    pytest_cmd = find_pytest_cmd()
    unit_res = subprocess.run(
        [*pytest_cmd, "-v"],
        cwd=str(project_root),
        env=r4_clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert unit_res.returncode == 0, unit_res.stdout + unit_res.stderr

    with run_uvicorn_server(no_access_log=True) as srv:
        assert http_request(f"{srv.base_url}/error-test")[0] == 500
        stdout_text, _ = srv.stop_and_collect()

    parsed, non_json = parse_stdout_json_lines(stdout_text)
    assert parsed and not non_json
    err_entries = [e for e in parsed if str(e.get("level", "")).upper() == "ERROR"]
    assert err_entries
    for req_field in ("timestamp", "level", "logger", "message", "service", "environment", "request_id"):
        assert req_field in err_entries[0]


def test_pair_f3_f12_ci_pytest_command_works_from_repo_root(project_root: Path) -> None:
    """F3 <-> F12: Exact `pytest -v` command from ci-cd.yml passes at repo root."""
    ci_raw = (project_root / ".github" / "workflows" / "ci-cd.yml").read_text(encoding="utf-8")
    assert "pytest -v" in ci_raw
    pytest_cmd = find_pytest_cmd()
    res = subprocess.run(
        [*pytest_cmd, "-v"],
        cwd=str(project_root),
        env=r4_clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_pair_f6_f10_f12_ecr_repo_name_image_placeholder_and_ci_yq_target(project_root: Path) -> None:
    """F6 <-> F10 <-> F12: ECR default repo name matches Deployment image & CI/CD yq target."""
    ecr_hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "ecr"))
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    ci_raw = (project_root / ".github" / "workflows" / "ci-cd.yml").read_text(encoding="utf-8")

    assert re.search(r'default\s*=\s*"fastapi-service"', ecr_hcl)
    dep_image = dep["spec"]["template"]["spec"]["containers"][0]["image"]
    assert "/fastapi-service:" in dep_image
    assert "fastapi-service" in ci_raw
    assert "gitops/app/deployment.yaml" in ci_raw
    assert ".spec.template.spec.containers[0].image" in ci_raw


def test_pair_f7_f12_oidc_role_and_github_contract_match_ci(project_root: Path) -> None:
    """F7 <-> F12: Terraform OIDC role output maps to ci-cd.yml AWS_ROLE_ARN OIDC auth."""
    root_outputs = extract_hcl_block_names(
        (project_root / "terraform" / "outputs.tf").read_text(encoding="utf-8"),
        "output",
    )
    main_hcl = strip_hcl_comments((project_root / "terraform" / "main.tf").read_text(encoding="utf-8"))
    ci_raw = (project_root / ".github" / "workflows" / "ci-cd.yml").read_text(encoding="utf-8")

    assert "github_actions_role_arn" in root_outputs
    assert "module.github_oidc" in main_hcl or "github-oidc" in main_hcl
    assert "secrets.AWS_ROLE_ARN" in ci_raw
    assert "token.actions.githubusercontent.com" in strip_hcl_comments(
        read_tf_dir(project_root / "terraform" / "modules" / "github-oidc")
    )


def test_pair_f5_f10_vpc_ingress_ports_cover_k8s_ingress_and_api(project_root: Path) -> None:
    """F5 <-> F10: VPC SG rules allow Traefik HTTP(80)/HTTPS(443) and k3s API(6443)."""
    vpc_hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "vpc"))
    ing = load_yaml_single(project_root / "gitops" / "app" / "ingress.yaml")
    svc = load_yaml_single(project_root / "gitops" / "app" / "service.yaml")

    assert ing["spec"]["ingressClassName"] == "traefik"
    assert any(p["port"] == 80 for p in svc["spec"]["ports"])
    for port in ("80", "443", "6443"):
        assert re.search(rf"\b(?:from_port|to_port)\s*=\s*{port}\b", vpc_hcl)


def test_pair_f8_f11_k3s_argocd_namespace_matches_argocd_application(project_root: Path) -> None:
    """F8 <-> F11: k3s master userdata ArgoCD namespace matches ArgoCD Application manifest."""
    master_tpl = (
        project_root / "terraform" / "modules" / "k3s" / "templates" / "master_userdata.sh.tftpl"
    ).read_text(encoding="utf-8")
    argocd_app = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    ns = argocd_app["metadata"]["namespace"]
    assert ns == "argocd"
    assert ns in master_tpl


def test_pair_f10_f11_argocd_source_path_and_namespace_match_gitops_app(project_root: Path) -> None:
    """F10 <-> F11: ArgoCD Application source.path & destination.namespace match gitops/app/."""
    argocd_app = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    src_path = argocd_app["spec"]["source"]["path"]
    dest_ns = argocd_app["spec"]["destination"]["namespace"]
    assert src_path == "gitops/app"
    assert dest_ns == "app"

    app_dir = project_root / src_path
    assert (app_dir / "deployment.yaml").is_file()
    assert (app_dir / "service.yaml").is_file()
    assert (app_dir / "ingress.yaml").is_file()
    for fname in ("deployment.yaml", "service.yaml", "ingress.yaml"):
        doc = load_yaml_single(app_dir / fname)
        assert doc["metadata"].get("namespace") in (None, dest_ns)


def test_pair_f8_f9_k3s_cwagent_metrics_and_logs_match_observability(project_root: Path) -> None:
    """F8 <-> F9: k3s CWAgent metrics/log group dimensions match Observability dashboard."""
    master_tpl = (
        project_root / "terraform" / "modules" / "k3s" / "templates" / "master_userdata.sh.tftpl"
    ).read_text(encoding="utf-8")
    obs_hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "observability"))

    for token in ("mem_used_percent", "disk_used_percent", "InstanceId"):
        assert token in master_tpl, f"k3s userdata CWAgent missing {token}"
        assert token in obs_hcl, f"observability module missing {token}"


def test_pair_f9_f13_terraform_pr_commands_pass_against_root_terraform(project_root: Path) -> None:
    """F9 <-> F13: Exact validation commands in terraform-pr.yml pass on terraform/."""
    pr_raw = (project_root / ".github" / "workflows" / "terraform-pr.yml").read_text(encoding="utf-8")
    assert "terraform fmt -check -recursive" in pr_raw
    assert "terraform init -backend=false" in pr_raw
    assert "terraform validate" in pr_raw

    res = run_terraform_cold_checks("terraform")
    assert res["fmt_rc"] == 0, res["fmt_out"] + res["fmt_err"]
    assert res["init_rc"] == 0, res["init_out"] + res["init_err"]
    assert res["val_rc"] == 0, res["val_out"] + res["val_err"]


def test_pair_f6_f8_ecr_pull_permissions_and_k3s_registries_refresh(project_root: Path) -> None:
    """F6 <-> F8: k3s EC2 IAM profile grants ECR pull & user_data refreshes registries.yaml."""
    k3s_hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "k3s"))
    master_tpl = (
        project_root / "terraform" / "modules" / "k3s" / "templates" / "master_userdata.sh.tftpl"
    ).read_text(encoding="utf-8")
    worker_tpl = (
        project_root / "terraform" / "modules" / "k3s" / "templates" / "worker_userdata.sh.tftpl"
    ).read_text(encoding="utf-8")

    assert "AmazonEC2ContainerRegistryReadOnly" in k3s_hcl
    assert "registries.yaml" in master_tpl and "ecr" in master_tpl.lower()
    assert "registries.yaml" in worker_tpl and "ecr" in worker_tpl.lower()


def test_pair_f9_f14_readme_outputs_and_ssh_user_match_terraform_contracts(project_root: Path) -> None:
    """F9 <-> F14: README SSH user (`ubuntu`) and Terraform outputs align with terraform/."""
    readme = (project_root / "README.md").read_text(encoding="utf-8")
    outputs_hcl = (project_root / "terraform" / "outputs.tf").read_text(encoding="utf-8")
    declared = extract_hcl_block_names(outputs_hcl, "output")

    assert "ubuntu" in readme
    assert "ubuntu" in outputs_hcl
    for name in (
        "kubeconfig_ssh_command",
        "k3s_master_public_ip",
        "cloudwatch_dashboard_url",
        "github_actions_role_arn",
    ):
        assert name in declared and name in readme


def test_pair_f12_f14_readme_github_vars_secrets_match_cicd_workflow(project_root: Path) -> None:
    """F12 <-> F14: README GitHub Actions secrets & vars match .github/workflows/ci-cd.yml."""
    readme = (project_root / "README.md").read_text(encoding="utf-8")
    ci_raw = (project_root / ".github" / "workflows" / "ci-cd.yml").read_text(encoding="utf-8")

    for token in ("AWS_ROLE_ARN", "AWS_REGION", "ECR_REPOSITORY"):
        assert token in ci_raw, f"{token} missing in ci-cd.yml"
        assert token in readme, f"{token} missing in README.md"
