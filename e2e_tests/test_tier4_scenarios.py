"""Tier 4: Real-World End-to-End Scenarios (8 complete local workflows).

Derived strictly from ORIGINAL_REQUEST.md (R1..R5, Acceptance Criteria)
and PROJECT.md Interface Contracts.
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import subprocess
import yaml

from conftest import (
    ensure_test_image,
    extract_hcl_block_names,
    extract_hcl_blocks,
    find_pytest_cmd,
    http_request,
    k8s_cpu_to_millicores,
    k8s_mem_to_bytes,
    load_yaml_docs,
    load_yaml_single,
    parse_stdout_json_lines,
    pytest,
    r4_clean_env,
    read_tf_dir,
    read_tf_tree,
    run_container_ephemeral,
    run_terraform_cold_checks,
    run_uvicorn_server,
    strip_hcl_comments,
)

if pytest is not None:
    pytestmark = pytest.mark.tier4


def test_scenario_1_microservice_http_and_json_logs_lifecycle(project_root: Path) -> None:
    """Scenario 1: Boot live microservice, exercise all endpoints, validate stdout JSON logs."""
    with run_uvicorn_server(no_access_log=True) as srv:
        s_root, _, b_root = http_request(f"{srv.base_url}/")
        s_health, _, b_health = http_request(f"{srv.base_url}/health")
        s_ready, _, b_ready = http_request(f"{srv.base_url}/ready")
        s_err, _, b_err = http_request(f"{srv.base_url}/error-test")
        s_404, _, _ = http_request(f"{srv.base_url}/nonexistent-endpoint")
        stdout_text, stderr_text = srv.stop_and_collect()

    assert s_root == 200 and json.loads(b_root)["status"] == "ok"
    assert s_health == 200 and json.loads(b_health) == {"status": "healthy"}
    assert s_ready == 200 and json.loads(b_ready) == {"status": "ready"}
    assert s_err == 500
    err_payload = json.loads(b_err)
    assert err_payload["status"] == "error" and err_payload["request_id"]
    assert s_404 == 404

    parsed, non_json = parse_stdout_json_lines(stdout_text)
    assert not non_json, f"Non-JSON lines emitted to stdout: {non_json}"
    assert len(parsed) >= 5
    for entry in parsed:
        ts = str(entry["timestamp"])
        datetime.fromisoformat(ts[:-1] + "+00:00" if ts.endswith("Z") else ts)
        assert entry["level"]
        assert entry["logger"]
        assert entry["message"]
        assert entry["service"]
        assert entry["environment"]

    req_logs = [e for e in parsed if isinstance(e.get("request_id"), str) and e["request_id"].strip()]
    assert len(req_logs) >= 5, f"Expected >=5 request/error logs with request_id, got {len(req_logs)}"

    err_logs = [e for e in parsed if str(e.get("level", "")).upper() == "ERROR"]
    assert any(e.get("request_id") == err_payload["request_id"] for e in err_logs)
    assert not re.search(r'127\.0\.0\.1:\d+\s+-\s+"GET\s+/health', stdout_text + stderr_text)


def test_scenario_2_unit_tests_from_root_and_app_dir(project_root: Path) -> None:
    """Scenario 2: Execute pytest -v from root & app/, verifying unit coverage and E2E isolation."""
    pytest_cmd = find_pytest_cmd()
    for workdir in (project_root, project_root / "app"):
        res = subprocess.run(
            [*pytest_cmd, "-v"],
            cwd=str(workdir),
            env=r4_clean_env(),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert res.returncode == 0, f"pytest -v failed in {workdir}:\n{res.stdout}\n{res.stderr}"
        assert "failed" not in res.stdout.lower()
        assert "e2e_tests" not in res.stdout


def test_scenario_3_container_build_nonroot_readonly_probe_e2e(project_root: Path) -> None:
    """Scenario 3: Build Dockerfile, run read-only non-root container, probe endpoints & logs."""
    tag = ensure_test_image()
    uid_res = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "id", tag],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert uid_res.returncode == 0
    assert "uid=10001" in uid_res.stdout and "gid=10001" in uid_res.stdout

    with run_container_ephemeral(
        tag,
        extra_run_args=["--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid"],
    ) as (base_url, cid):
        assert http_request(f"{base_url}/")[0] == 200
        assert http_request(f"{base_url}/health")[0] == 200
        assert http_request(f"{base_url}/ready")[0] == 200
        s_err, _, _ = http_request(f"{base_url}/error-test")
        assert s_err == 500
        logs_res = subprocess.run(
            ["docker", "logs", cid],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert logs_res.returncode == 0
        parsed, non_json = parse_stdout_json_lines(logs_res.stdout)
        assert not non_json, f"Container stdout contained non-JSON lines: {non_json}"
        assert len(parsed) >= 4
        assert any(str(e.get("level", "")).upper() == "ERROR" for e in parsed)


def test_scenario_4_terraform_cold_fmt_init_validate_r4(project_root: Path) -> None:
    """Scenario 4: Cold Terraform fmt, init -backend=false, validate -json with AWS creds unset."""
    res = run_terraform_cold_checks("terraform")
    assert res["fmt_rc"] == 0, f"fmt diffs:\n{res['fmt_out']}\n{res['fmt_err']}"
    assert res["init_rc"] == 0, f"init error:\n{res['init_out']}\n{res['init_err']}"
    assert res["val_rc"] == 0, f"validate error:\n{res['val_out']}\n{res['val_err']}"
    assert res["val_json"].get("valid") is True
    assert res["val_json"].get("error_count") == 0
    assert res["val_json"].get("warning_count") == 0

    declared_outputs = extract_hcl_block_names(
        (project_root / "terraform" / "outputs.tf").read_text(encoding="utf-8"),
        "output",
    )
    assert len(declared_outputs) >= 14


def test_scenario_5_terraform_security_and_least_privilege_audit(project_root: Path) -> None:
    """Scenario 5: End-to-end security audit across all 5 Terraform modules + root providers."""
    tf_tree = strip_hcl_comments(read_tf_tree(project_root / "terraform"))
    assert "aws_iam_access_key" not in tf_tree
    assert not re.search(r"AKIA[0-9A-Z]{16}", tf_tree)
    assert "default_tags" in strip_hcl_comments(
        (project_root / "terraform" / "providers.tf").read_text(encoding="utf-8")
    )

    vpc_hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "vpc"))
    for sg_blk in extract_hcl_blocks(vpc_hcl, r'resource\s+"aws_security_group"\s+"[^"]+"'):
        assert not re.search(r"^\s*(ingress|egress)\s*\{", sg_blk, flags=re.MULTILINE)
    for ing_blk in extract_hcl_blocks(
        vpc_hcl, r'resource\s+"aws_vpc_security_group_ingress_rule"\s+"[^"]+"'
    ):
        if re.search(r"\b(?:from_port|to_port)\s*=\s*(?:22|6443|8472|10250)\b", ing_blk):
            assert "0.0.0.0/0" not in ing_blk

    k3s_hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "k3s"))
    for inst in extract_hcl_blocks(k3s_hcl, r'resource\s+"aws_instance"\s+"[^"]+"'):
        assert re.search(r'http_tokens\s*=\s*"required"', inst)

    oidc_hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "github-oidc"))
    assert "repo:" in oidc_hcl and '"repo:*"' not in oidc_hcl
    assert "AdministratorAccess" not in oidc_hcl


def test_scenario_6_full_gitops_and_cicd_contract_audit(project_root: Path) -> None:
    """Scenario 6: Parse & cross-validate all YAML across gitops/ and .github/workflows/."""
    yaml_files = sorted(
        list((project_root / "gitops").rglob("*.yaml"))
        + list((project_root / "gitops").rglob("*.yml"))
        + list((project_root / ".github" / "workflows").glob("*.yml"))
        + list((project_root / ".github" / "workflows").glob("*.yaml"))
    )
    assert len(yaml_files) >= 6
    for yf in yaml_files:
        docs = load_yaml_docs(yf)
        assert docs, f"Empty YAML file: {yf}"

    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    svc = load_yaml_single(project_root / "gitops" / "app" / "service.yaml")
    ing = load_yaml_single(project_root / "gitops" / "app" / "ingress.yaml")
    argo = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    ci = load_yaml_single(project_root / ".github" / "workflows" / "ci-cd.yml")
    tf_pr = load_yaml_single(project_root / ".github" / "workflows" / "terraform-pr.yml")

    assert dep["spec"]["replicas"] == 2
    res = dep["spec"]["template"]["spec"]["containers"][0]["resources"]
    assert k8s_cpu_to_millicores(res["limits"]["cpu"]) >= k8s_cpu_to_millicores(res["requests"]["cpu"])
    assert k8s_mem_to_bytes(res["limits"]["memory"]) >= k8s_mem_to_bytes(res["requests"]["memory"])
    assert svc["spec"]["type"] == "ClusterIP"
    assert ing["spec"]["ingressClassName"] == "traefik"
    assert argo["spec"]["source"]["path"] == "gitops/app"
    assert argo["spec"]["syncPolicy"]["automated"]["prune"] is True
    assert argo["spec"]["syncPolicy"]["automated"]["selfHeal"] is True
    assert "CreateNamespace=true" in argo["spec"]["syncPolicy"]["syncOptions"]
    assert "test" in ci["jobs"] and "build-and-deploy" in ci["jobs"]
    assert len(tf_pr["jobs"]) >= 1


def test_scenario_7_ci_yq_deployment_update_simulation(project_root: Path, tmp_path: Path) -> None:
    """Scenario 7: Simulate SHA-tag update on temp deployment.yaml and verify manifest integrity."""
    src_dep = project_root / "gitops" / "app" / "deployment.yaml"
    tmp_dep = tmp_path / "deployment.yaml"
    shutil.copy2(src_dep, tmp_dep)

    new_image = "123456789012.dkr.ecr.us-east-1.amazonaws.com/fastapi-service:deadbeef1234"
    yq_bin = shutil.which("yq")
    if yq_bin:
        res = subprocess.run(
            [yq_bin, "-i", f'.spec.template.spec.containers[0].image = "{new_image}"', str(tmp_dep)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert res.returncode == 0, res.stderr
    else:
        doc = load_yaml_single(tmp_dep)
        doc["spec"]["template"]["spec"]["containers"][0]["image"] = new_image
        tmp_dep.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")

    updated = load_yaml_single(tmp_dep)
    assert updated["spec"]["template"]["spec"]["containers"][0]["image"] == new_image
    assert updated["spec"]["replicas"] == 2
    assert updated["spec"]["template"]["spec"]["containers"][0]["livenessProbe"]["httpGet"]["path"] == "/health"
    assert updated["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]["httpGet"]["path"] == "/ready"


def test_scenario_8_full_readme_operational_audit(project_root: Path) -> None:
    """Scenario 8: Audit README.md completeness against R5, Acceptance Criteria, and contracts."""
    readme = (project_root / "README.md").read_text(encoding="utf-8")
    lower = readme.lower()

    required_sections = (
        "architecture",
        "prerequisite",
        "pytest",
        "docker build",
        "terraform init",
        "terraform apply",
        "terraform fmt",
        "terraform validate",
        "terraform destroy",
        "kubeconfig",
        "argocd",
        "cloudwatch",
        "oidc",
    )
    for token in required_sections:
        assert token in lower, f"README.md missing operational topic: {token}"

    for exact in (
        "AWS_ROLE_ARN",
        "AWS_REGION",
        "ECR_REPOSITORY",
        "github_actions_role_arn",
        "kubeconfig_ssh_command",
        "cloudwatch_dashboard_url",
    ):
        assert exact in readme, f"README.md missing contract identifier: {exact}"

    fences = re.findall(r"^\s*```", readme, flags=re.MULTILINE)
    assert len(fences) >= 2 and len(fences) % 2 == 0
