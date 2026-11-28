"""Tier 2: Boundary, Error Handling, Security & Escaping E2E Tests (F1..F14, 5 per feature = 70 tests).

Derived strictly from ORIGINAL_REQUEST.md and PROJECT.md Interface Contracts.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import tomllib

from conftest import (
    ensure_test_image,
    extract_hcl_block_names,
    extract_hcl_blocks,
    find_app_python,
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
    run_container_ephemeral,
    run_terraform_cold_checks,
    run_uvicorn_server,
    strip_hcl_comments,
)

if pytest is not None:
    pytestmark = pytest.mark.tier2


# ===========================================================================
# F1: FastAPI Service & Endpoints — Boundary & Error Cases (5 tests)
# ===========================================================================


def test_f1_ready_returns_503_when_not_ready(project_root: Path) -> None:
    """Contract §1: GET /ready -> 503 {'status': 'not_ready'} when app.state.ready is False."""
    app_py = find_app_python()
    script = (
        "import json; "
        "from fastapi.testclient import TestClient; "
        "from src.main import app; "
        "client = TestClient(app); "
        "app.state.ready = False; "
        "resp = client.get('/ready'); "
        "print(json.dumps({'code': resp.status_code, 'body': resp.json()}))"
    )
    res = subprocess.run(
        [app_py, "-c", script],
        cwd=str(project_root / "app"),
        env=r4_clean_env(),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert res.returncode == 0, f"Subprocess failed:\n{res.stdout}\n{res.stderr}"
    last_line = res.stdout.strip().splitlines()[-1]
    payload = json.loads(last_line)
    assert payload["code"] == 503
    assert payload["body"] == {"status": "not_ready"}


def test_f1_unknown_route_returns_404(project_root: Path) -> None:
    with run_uvicorn_server() as srv:
        status, _, body = http_request(f"{srv.base_url}/does-not-exist-e2e")
    assert status == 404
    assert isinstance(json.loads(body), dict)


def test_f1_unsupported_http_method_returns_405(project_root: Path) -> None:
    with run_uvicorn_server() as srv:
        for method, path in (("POST", "/health"), ("DELETE", "/ready"), ("PUT", "/")):
            status, _, _ = http_request(f"{srv.base_url}{path}", method=method)
            assert status == 405, f"Expected 405 for {method} {path}, got {status}"
        # Service remains healthy afterward
        assert http_request(f"{srv.base_url}/health")[0] == 200


def test_f1_concurrent_requests_to_endpoints(project_root: Path) -> None:
    paths = ["/", "/health", "/ready"] * 5
    with run_uvicorn_server() as srv:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda p: http_request(f"{srv.base_url}{p}"), paths))
    for status, _, body in results:
        assert status == 200
        assert isinstance(json.loads(body), dict)


def test_f1_query_params_and_recovery_after_error_test(project_root: Path) -> None:
    with run_uvicorn_server() as srv:
        s_err, _, _ = http_request(f"{srv.base_url}/error-test")
        assert s_err == 500
        s_root, _, body_root = http_request(f"{srv.base_url}/?probe=1&x=abc")
        s_health, _, body_health = http_request(f"{srv.base_url}/health")
        s_ready, _, body_ready = http_request(f"{srv.base_url}/ready")
    assert s_root == 200 and json.loads(body_root)["status"] == "ok"
    assert s_health == 200 and json.loads(body_health) == {"status": "healthy"}
    assert s_ready == 200 and json.loads(body_ready) == {"status": "ready"}


# ===========================================================================
# F2: Structured JSON Logging — Boundary & Escaping Cases (5 tests)
# ===========================================================================


def test_f2_error_log_remains_single_line_no_raw_traceback_leak(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        status, _, _ = http_request(f"{srv.base_url}/error-test")
        assert status == 500
        stdout_text, _ = srv.stop_and_collect()

    assert "Traceback (most recent call last):" not in stdout_text
    parsed, non_json = parse_stdout_json_lines(stdout_text)
    assert parsed
    assert not non_json, f"Non-JSON line found after /error-test: {non_json}"


def test_f2_special_chars_and_query_params_escaped_in_json_log(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        status, _, _ = http_request(
            f"{srv.base_url}/?q=%22hello%22%5Cn%5Ct%3Cscript%3E&k=v",
            headers={"User-Agent": 'E2E-Agent/"1.0"\\test'},
        )
        assert status == 200
        stdout_text, _ = srv.stop_and_collect()

    parsed, non_json = parse_stdout_json_lines(stdout_text)
    assert parsed
    assert not non_json, f"Special characters broke single-line JSON formatting: {non_json}"


def test_f2_request_id_present_with_or_without_client_header(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        assert http_request(f"{srv.base_url}/", headers={"X-Request-ID": "e2e-trace-999"})[0] == 200
        assert http_request(f"{srv.base_url}/")[0] == 200
        stdout_text, _ = srv.stop_and_collect()

    parsed, _ = parse_stdout_json_lines(stdout_text)
    root_logs = [e for e in parsed if e.get("request_id")]
    assert len(root_logs) >= 2
    for entry in root_logs:
        assert isinstance(entry["request_id"], str) and len(entry["request_id"].strip()) >= 4


def test_f2_timestamp_is_valid_iso8601_utc(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        assert http_request(f"{srv.base_url}/health")[0] == 200
        stdout_text, _ = srv.stop_and_collect()

    parsed, _ = parse_stdout_json_lines(stdout_text)
    assert parsed
    for entry in parsed:
        ts = str(entry.get("timestamp", ""))
        assert ts, f"Missing timestamp in {entry}"
        normalized = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
        dt = datetime.fromisoformat(normalized)
        assert dt.year >= 2024


def test_f2_404_and_500_status_codes_logged_without_dropping_logs(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        assert http_request(f"{srv.base_url}/missing-e2e-path")[0] == 404
        assert http_request(f"{srv.base_url}/error-test")[0] == 500
        assert http_request(f"{srv.base_url}/health")[0] == 200
        stdout_text, _ = srv.stop_and_collect()

    parsed, non_json = parse_stdout_json_lines(stdout_text)
    assert not non_json
    assert len(parsed) >= 3
    assert any(str(e.get("level", "")).upper() == "ERROR" for e in parsed)


# ===========================================================================
# F3: Unit Test Suite — Boundary & Config Cases (5 tests)
# ===========================================================================


def test_f3_root_pyproject_has_testpaths_and_pythonpath(project_root: Path) -> None:
    with (project_root / "pyproject.toml").open("rb") as fh:
        data = tomllib.load(fh)
    opts = data["tool"]["pytest"]["ini_options"]
    assert opts["testpaths"] == ["app/tests"]
    assert opts["pythonpath"] == ["app"]


def test_f3_app_pyproject_has_testpaths_and_pythonpath(project_root: Path) -> None:
    with (project_root / "app" / "pyproject.toml").open("rb") as fh:
        data = tomllib.load(fh)
    opts = data["tool"]["pytest"]["ini_options"]
    assert opts["testpaths"] == ["tests"]
    assert opts["pythonpath"] == ["."]


def test_f3_unit_tests_pass_with_clean_environment(project_root: Path) -> None:
    pytest_cmd = find_pytest_cmd()
    res = subprocess.run(
        [*pytest_cmd, "-v"],
        cwd=str(project_root),
        env=r4_clean_env({"ENVIRONMENT": "ci-clean-check"}),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_f3_unit_tests_minimum_count_and_no_skipped_tests(project_root: Path) -> None:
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
    m = re.search(r"(\d+)\s+passed", res.stdout)
    assert m and int(m.group(1)) >= 5, f"Expected >=5 passing unit tests:\n{res.stdout}"
    assert "skipped" not in res.stdout.lower()
    assert "failed" not in res.stdout.lower()


def test_f3_unit_tests_run_idempotently_twice(project_root: Path) -> None:
    pytest_cmd = find_pytest_cmd()
    for run_idx in (1, 2):
        res = subprocess.run(
            [*pytest_cmd, "-v"],
            cwd=str(project_root),
            env=r4_clean_env(),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert res.returncode == 0, f"Run #{run_idx} failed:\n{res.stdout}\n{res.stderr}"


# ===========================================================================
# F4: Hardened Multi-Stage Dockerfile — Boundary & Runtime Cases (5 tests)
# ===========================================================================


def test_f4_dockerfile_avoids_buildkit_only_syntax(project_root: Path) -> None:
    df = (project_root / "app" / "Dockerfile").read_text(encoding="utf-8")
    assert "# syntax=" not in df.lower()
    assert "--mount=" not in df


def test_f4_container_runs_as_non_root_uid_10001(project_root: Path) -> None:
    tag = ensure_test_image()
    res = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "id", tag],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "uid=10001" in res.stdout and "gid=10001" in res.stdout, (
        f"Expected uid=10001 gid=10001, got: {res.stdout}"
    )


def test_f4_container_serves_endpoints_and_healthcheck_passes(project_root: Path) -> None:
    tag = ensure_test_image()
    with run_container_ephemeral(tag) as (base_url, _):
        s_root, _, b_root = http_request(f"{base_url}/")
        s_health, _, b_health = http_request(f"{base_url}/health")
        s_ready, _, b_ready = http_request(f"{base_url}/ready")
        s_err, _, b_err = http_request(f"{base_url}/error-test")
    assert s_root == 200 and json.loads(b_root)["status"] == "ok"
    assert s_health == 200 and json.loads(b_health) == {"status": "healthy"}
    assert s_ready == 200 and json.loads(b_ready) == {"status": "ready"}
    assert s_err == 500 and json.loads(b_err)["status"] == "error"


def test_f4_container_runs_with_readonly_root_and_tmpfs(project_root: Path) -> None:
    tag = ensure_test_image()
    with run_container_ephemeral(
        tag,
        extra_run_args=["--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid"],
    ) as (base_url, _):
        status, _, body = http_request(f"{base_url}/health")
    assert status == 200 and json.loads(body) == {"status": "healthy"}


def test_f4_dockerfile_no_hardcoded_secrets_or_aws_keys(project_root: Path) -> None:
    for rel in ("app/Dockerfile", "app/.dockerignore"):
        text = (project_root / rel).read_text(encoding="utf-8")
        assert not re.search(r"AKIA[0-9A-Z]{16}", text)
        assert "AWS_SECRET_ACCESS_KEY" not in text
        assert "AWS_ACCESS_KEY_ID" not in text


# ===========================================================================
# F5: Terraform VPC & Security Groups — Least-Privilege & Boundary (5 tests)
# ===========================================================================


def test_f5_vpc_module_no_literal_0000_on_ssh_or_k3s_api(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "vpc"))
    ingress_blocks = extract_hcl_blocks(
        hcl, r'resource\s+"aws_vpc_security_group_ingress_rule"\s+"[^"]+"'
    )
    assert ingress_blocks
    for blk in ingress_blocks:
        if re.search(r"\b(?:from_port|to_port)\s*=\s*(?:22|6443)\b", blk):
            assert not re.search(r'cidr_ipv4\s*=\s*"0\.0\.0\.0/0"', blk), (
                f"Port 22/6443 ingress rule must not hardcode 0.0.0.0/0:\n{blk}"
            )


def test_f5_vpc_module_internal_k3s_ports_scoped_not_world_open(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "vpc"))
    ingress_blocks = extract_hcl_blocks(
        hcl, r'resource\s+"aws_vpc_security_group_ingress_rule"\s+"[^"]+"'
    )
    internal_checked = 0
    for blk in ingress_blocks:
        if re.search(r"\b(?:from_port|to_port)\s*=\s*(?:8472|10250)\b", blk):
            internal_checked += 1
            assert "0.0.0.0/0" not in blk, (
                f"Internal k3s port 8472/10250 must not be open to 0.0.0.0/0:\n{blk}"
            )
            assert "referenced_security_group_id" in blk or "vpc" in blk.lower()
    assert internal_checked >= 2


def test_f5_vpc_module_igw_route_and_subnet_association(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "vpc"))
    assert "0.0.0.0/0" in hcl
    assert "aws_internet_gateway" in hcl
    assert 'resource "aws_route_table_association"' in hcl


def test_f5_vpc_module_variables_have_types_and_descriptions(project_root: Path) -> None:
    hcl = strip_hcl_comments((project_root / "terraform" / "modules" / "vpc" / "variables.tf").read_text(encoding="utf-8"))
    var_blocks = extract_hcl_blocks(hcl, r'variable\s+"[^"]+"')
    assert var_blocks
    for blk in var_blocks:
        assert re.search(r"\btype\s*=", blk), f"Variable missing type:\n{blk}"
        assert re.search(r"\bdescription\s*=", blk), f"Variable missing description:\n{blk}"


def test_f5_vpc_module_no_inline_sg_rules_or_wildcard_all_traffic_ingress(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "vpc"))
    ingress_blocks = extract_hcl_blocks(
        hcl, r'resource\s+"aws_vpc_security_group_ingress_rule"\s+"[^"]+"'
    )
    for blk in ingress_blocks:
        if 'ip_protocol = "-1"' in re.sub(r"\s+", " ", blk):
            assert "0.0.0.0/0" not in blk, f"All-protocol ingress open to world:\n{blk}"


# ===========================================================================
# F6: Terraform ECR Module — Lifecycle & Hygiene Boundaries (5 tests)
# ===========================================================================


def test_f6_ecr_lifecycle_policy_valid_json_structure(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "ecr"))
    for key in ("rulePriority", "tagStatus", "countType", "countNumber", "expire"):
        assert key in hcl, f"Missing lifecycle policy key '{key}' in modules/ecr"


def test_f6_ecr_lifecycle_policy_distinct_priorities(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "ecr"))
    priorities = [
        int(m.group(1))
        for m in re.finditer(r'"?rulePriority"?\s*[:=]\s*(\d+)', hcl)
    ]
    assert len(priorities) >= 2, f"Expected >=2 lifecycle rules with rulePriority, got {priorities}"
    assert all(p >= 1 for p in priorities)
    assert len(priorities) == len(set(priorities)), f"Duplicate rulePriority values: {priorities}"


def test_f6_ecr_module_uses_private_ecr_not_public(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "ecr"))
    assert 'resource "aws_ecr_repository"' in hcl
    assert "aws_ecrpublic_repository" not in hcl


def test_f6_ecr_module_variables_have_types_and_descriptions(project_root: Path) -> None:
    hcl = strip_hcl_comments((project_root / "terraform" / "modules" / "ecr" / "variables.tf").read_text(encoding="utf-8"))
    var_blocks = extract_hcl_blocks(hcl, r'variable\s+"[^"]+"')
    assert var_blocks
    for blk in var_blocks:
        assert re.search(r"\btype\s*=", blk)
        assert re.search(r"\bdescription\s*=", blk)


def test_f6_ecr_module_no_hardcoded_account_ids_or_secrets(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "ecr"))
    assert not re.search(r"\b\d{12}\b", hcl), "Found hardcoded 12-digit AWS account ID"
    assert not re.search(r"AKIA[0-9A-Z]{16}", hcl)


# ===========================================================================
# F7: Terraform GitHub OIDC Module — Least-Privilege Boundaries (5 tests)
# ===========================================================================


def test_f7_oidc_no_static_iam_access_keys_or_users(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "github-oidc"))
    assert "aws_iam_access_key" not in hcl
    assert "aws_iam_user" not in hcl


def test_f7_oidc_no_wildcard_admin_policy(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "github-oidc"))
    assert "AdministratorAccess" not in hcl
    assert "PowerUserAccess" not in hcl
    assert not re.search(r'actions\s*=\s*\[\s*"\*"\s*\]', hcl)
    assert not re.search(r'"Action"\s*:\s*"\*"', hcl)


def test_f7_oidc_trust_policy_prevents_unscoped_wildcard_repo(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "github-oidc"))
    assert not re.search(r'"repo:\*"', hcl), "OIDC trust sub must not allow repo:*"
    assert re.search(r"repo:\$\{", hcl), "OIDC sub must interpolate org/repo variables"


def test_f7_oidc_variables_have_types_and_descriptions(project_root: Path) -> None:
    hcl = strip_hcl_comments((project_root / "terraform" / "modules" / "github-oidc" / "variables.tf").read_text(encoding="utf-8"))
    var_blocks = extract_hcl_blocks(hcl, r'variable\s+"[^"]+"')
    assert var_blocks
    for blk in var_blocks:
        assert re.search(r"\btype\s*=", blk)
        assert re.search(r"\bdescription\s*=", blk)


def test_f7_oidc_no_hardcoded_account_ids_or_secrets(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "github-oidc"))
    assert not re.search(r"\b\d{12}\b", hcl)
    assert not re.search(r"AKIA[0-9A-Z]{16}", hcl)


# ===========================================================================
# F8: Terraform k3s EC2 + ArgoCD + CWAgent — Template & Security Boundaries (5 tests)
# ===========================================================================


def test_f8_k3s_userdata_templates_escape_bash_variables(project_root: Path) -> None:
    tpl_dir = project_root / "terraform" / "modules" / "k3s" / "templates"
    for name in ("master_userdata.sh.tftpl", "worker_userdata.sh.tftpl"):
        text = (tpl_dir / name).read_text(encoding="utf-8")
        assert "$${" in text, f"Expected $${{...}} escaped bash variables in {name}"
    res = run_terraform_cold_checks("terraform")
    assert res["val_rc"] == 0, res["val_out"] + res["val_err"]


def test_f8_k3s_ami_ubuntu_2404_with_optional_override(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "k3s"))
    assert "aws_ami" in hcl
    assert "noble" in hcl or "24.04" in hcl, "Expected Ubuntu 24.04 LTS AMI filter"
    assert re.search(r'variable\s+"ami_id"', hcl), "Expected optional var.ami_id override"


def test_f8_k3s_worker_depends_on_master_and_uses_master_private_ip(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "k3s"))
    assert "private_ip" in hcl
    assert "depends_on" in hcl or re.search(r"aws_instance\.\w+\.private_ip", hcl)


def test_f8_k3s_userdata_uses_strict_bash_and_no_hardcoded_creds(project_root: Path) -> None:
    tpl_dir = project_root / "terraform" / "modules" / "k3s" / "templates"
    for name in ("master_userdata.sh.tftpl", "worker_userdata.sh.tftpl"):
        text = (tpl_dir / name).read_text(encoding="utf-8")
        assert text.startswith("#!/bin/bash") or text.startswith("#!/usr/bin/env bash")
        assert "set -e" in text
        assert not re.search(r"AKIA[0-9A-Z]{16}", text)
        assert "AWS_SECRET_ACCESS_KEY" not in text


def test_f8_k3s_cwagent_config_collects_mem_disk_and_logs(project_root: Path) -> None:
    master_tpl = (
        project_root / "terraform" / "modules" / "k3s" / "templates" / "master_userdata.sh.tftpl"
    ).read_text(encoding="utf-8")
    assert "mem_used_percent" in master_tpl
    assert "disk_used_percent" in master_tpl
    assert "InstanceId" in master_tpl
    assert "logs" in master_tpl


# ===========================================================================
# F9: Terraform Observability & Root — Boundary & Validation Cases (5 tests)
# ===========================================================================


def test_f9_observability_log_group_has_retention_policy(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "observability"))
    lg_blocks = extract_hcl_blocks(hcl, r'resource\s+"aws_cloudwatch_log_group"\s+"[^"]+"')
    assert lg_blocks
    assert any("retention_in_days" in blk for blk in lg_blocks)


def test_f9_observability_cpu_alarm_threshold_and_period_valid(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "observability"))
    alarms = extract_hcl_blocks(hcl, r'resource\s+"aws_cloudwatch_metric_alarm"\s+"[^"]+"')
    assert alarms
    for blk in alarms:
        assert "CPUUtilization" in blk
        assert "AWS/EC2" in blk
        assert "evaluation_periods" in blk
        assert "period" in blk
        assert "InstanceId" in blk


def test_f9_root_main_wires_all_five_modules(project_root: Path) -> None:
    main_hcl = strip_hcl_comments((project_root / "terraform" / "main.tf").read_text(encoding="utf-8"))
    for mod in ("vpc", "ecr", "github-oidc", "k3s", "observability"):
        assert f"./modules/{mod}" in main_hcl, f"Root main.tf does not wire ./modules/{mod}"


def test_f9_tfvars_example_has_no_real_secrets_or_placeholder_creds(project_root: Path) -> None:
    tfvars = (project_root / "terraform" / "terraform.tfvars.example").read_text(encoding="utf-8")
    assert len(tfvars.strip()) > 20
    assert not re.search(r"AKIA[0-9A-Z]{16}", tfvars)
    assert "BEGIN RSA PRIVATE KEY" not in tfvars


def test_f9_root_terraform_validate_json_zero_errors_zero_warnings(project_root: Path) -> None:
    res = run_terraform_cold_checks("terraform")
    val_json = res["val_json"]
    assert val_json.get("valid") is True, f"validate JSON invalid: {val_json}"
    assert val_json.get("error_count") == 0
    assert val_json.get("warning_count") == 0


# ===========================================================================
# F10: Kubernetes GitOps Workload Manifests — Hardening & Schema (5 tests)
# ===========================================================================


def test_f10_deployment_drops_all_capabilities_and_disables_priv_esc(project_root: Path) -> None:
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    c_sc = dep["spec"]["template"]["spec"]["containers"][0]["securityContext"]
    assert c_sc.get("allowPrivilegeEscalation") is False
    assert "ALL" in c_sc.get("capabilities", {}).get("drop", [])


def test_f10_deployment_selector_matches_pod_template_labels(project_root: Path) -> None:
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    selector = dep["spec"]["selector"]["matchLabels"]
    pod_labels = dep["spec"]["template"]["metadata"]["labels"]
    assert selector
    for k, v in selector.items():
        assert pod_labels.get(k) == v


def test_f10_deployment_resource_limits_ge_requests(project_root: Path) -> None:
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    res = dep["spec"]["template"]["spec"]["containers"][0]["resources"]
    req_cpu = k8s_cpu_to_millicores(res["requests"]["cpu"])
    lim_cpu = k8s_cpu_to_millicores(res["limits"]["cpu"])
    req_mem = k8s_mem_to_bytes(res["requests"]["memory"])
    lim_mem = k8s_mem_to_bytes(res["limits"]["memory"])
    assert 0 < req_cpu <= lim_cpu
    assert 0 < req_mem <= lim_mem


def test_f10_no_host_network_privileged_or_host_path(project_root: Path) -> None:
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    pod_spec = dep["spec"]["template"]["spec"]
    assert not pod_spec.get("hostNetwork")
    assert not pod_spec.get("hostPID")
    assert not pod_spec.get("hostIPC")
    for c in pod_spec["containers"]:
        assert not c.get("securityContext", {}).get("privileged")
    for vol in pod_spec.get("volumes", []):
        assert "hostPath" not in vol


def test_f10_k8s_manifests_have_valid_apiversion_kind_metadata_and_namespace(project_root: Path) -> None:
    for fname in ("deployment.yaml", "service.yaml", "ingress.yaml"):
        for doc in load_yaml_docs(project_root / "gitops" / "app" / fname):
            assert doc.get("apiVersion")
            assert doc.get("kind")
            meta = doc.get("metadata", {})
            assert meta.get("name")
            assert meta.get("namespace") in (None, "app")


# ===========================================================================
# F11: ArgoCD Application Manifest — Boundary & Hygiene (5 tests)
# ===========================================================================


def test_f11_argocd_application_has_project_and_target_revision(project_root: Path) -> None:
    app_m = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    assert isinstance(app_m["spec"].get("project"), str) and app_m["spec"]["project"].strip()
    rev = app_m["spec"]["source"].get("targetRevision")
    assert isinstance(rev, str) and rev.strip()


def test_f11_argocd_application_repo_url_not_empty_or_malformed(project_root: Path) -> None:
    app_m = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    repo_url = app_m["spec"]["source"].get("repoURL", "")
    assert isinstance(repo_url, str) and (
        repo_url.startswith("https://") or repo_url.startswith("git@")
    ), f"Unexpected repoURL format: {repo_url!r}"


def test_f11_argocd_application_valid_metadata_name(project_root: Path) -> None:
    app_m = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    name = app_m["metadata"]["name"]
    assert re.fullmatch(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?", name), f"Invalid k8s DNS label: {name}"


def test_f11_argocd_source_path_resolves_to_existing_gitops_dir(project_root: Path) -> None:
    app_m = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    src_dir = project_root / app_m["spec"]["source"]["path"]
    assert src_dir.is_dir()
    assert list(src_dir.glob("*.yaml"))


def test_f11_argocd_manifest_contains_no_plain_secrets(project_root: Path) -> None:
    raw = (project_root / "gitops" / "argocd" / "application.yaml").read_text(encoding="utf-8")
    assert not re.search(r"AKIA[0-9A-Z]{16}", raw)
    assert "BEGIN RSA PRIVATE KEY" not in raw
    assert "ghp_" not in raw


# ===========================================================================
# F12: GitHub Actions App CI/CD — Security & Loop Prevention (5 tests)
# ===========================================================================


def test_f12_cicd_prevents_loop_via_paths_ignore_or_skip_ci(project_root: Path) -> None:
    wf_path = project_root / ".github" / "workflows" / "ci-cd.yml"
    wf = load_yaml_single(wf_path)
    triggers = wf.get("on") or wf.get(True)
    push_cfg = triggers.get("push", {}) if isinstance(triggers, dict) else {}
    raw = wf_path.read_text(encoding="utf-8")
    assert "[skip ci]" in raw
    paths_ignore = push_cfg.get("paths-ignore", []) if isinstance(push_cfg, dict) else []
    assert any("gitops" in p for p in paths_ignore) or "[skip ci]" in raw


def test_f12_cicd_uses_vars_aws_region_and_ecr_repository(project_root: Path) -> None:
    raw = (project_root / ".github" / "workflows" / "ci-cd.yml").read_text(encoding="utf-8")
    assert "vars.AWS_REGION" in raw
    assert "us-east-1" in raw
    assert "vars.ECR_REPOSITORY" in raw
    assert "fastapi-service" in raw


def test_f12_cicd_actions_use_pinned_versions(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "ci-cd.yml")
    for job_name, job in wf["jobs"].items():
        for step in job.get("steps", []):
            if "uses" in step:
                uses_val = str(step["uses"])
                assert re.search(r"@(?:v\d+[\w.-]*|[0-9a-f]{40})$", uses_val), (
                    f"Unpinned action in {job_name}: {uses_val}"
                )


def test_f12_cicd_no_hardcoded_aws_account_id_or_secrets(project_root: Path) -> None:
    raw = (project_root / ".github" / "workflows" / "ci-cd.yml").read_text(encoding="utf-8")
    no_comments = "\n".join(
        line.split("#", 1)[0] for line in raw.splitlines()
    )
    assert not re.search(r"\b\d{12}\b", no_comments)
    assert not re.search(r"AKIA[0-9A-Z]{16}", raw)


def test_f12_cicd_concurrency_prevents_mid_deploy_cancellation_or_race(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "ci-cd.yml")
    deploy_job = wf["jobs"]["build-and-deploy"]
    conc = deploy_job.get("concurrency") or wf.get("concurrency")
    assert isinstance(conc, dict) and conc.get("group")


# ===========================================================================
# F13: GitHub Actions Terraform PR — Safety & Boundary Cases (5 tests)
# ===========================================================================


def test_f13_terraform_pr_never_runs_apply_or_destroy(project_root: Path) -> None:
    raw = (project_root / ".github" / "workflows" / "terraform-pr.yml").read_text(encoding="utf-8")
    assert "terraform apply" not in raw
    assert "terraform destroy" not in raw


def test_f13_terraform_pr_requires_no_static_aws_credentials(project_root: Path) -> None:
    raw = (project_root / ".github" / "workflows" / "terraform-pr.yml").read_text(encoding="utf-8")
    assert "AWS_ACCESS_KEY_ID" not in raw
    assert "AWS_SECRET_ACCESS_KEY" not in raw


def test_f13_terraform_pr_sets_minimal_read_permissions(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "terraform-pr.yml")
    perms = wf.get("permissions")
    if perms is None:
        job = next(iter(wf["jobs"].values()))
        perms = job.get("permissions", {})
    assert perms, "Expected explicit permissions block in terraform-pr.yml"
    for scope, level in perms.items():
        assert level == "read", f"Expected read-only permission on {scope}, got {level}"


def test_f13_terraform_pr_all_actions_pinned(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "terraform-pr.yml")
    for job_name, job in wf["jobs"].items():
        for step in job.get("steps", []):
            if "uses" in step:
                uses_val = str(step["uses"])
                assert re.search(r"@(?:v\d+[\w.-]*|[0-9a-f]{40})$", uses_val), (
                    f"Unpinned action in {job_name}: {uses_val}"
                )


def test_f13_terraform_pr_valid_runner_and_steps_structure(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "terraform-pr.yml")
    for job in wf["jobs"].values():
        assert job.get("runs-on")
        assert isinstance(job.get("steps"), list) and len(job["steps"]) >= 3


# ===========================================================================
# F14: Project Documentation — Integrity & Link Boundaries (5 tests)
# ===========================================================================


def test_f14_readme_code_fences_are_balanced(project_root: Path) -> None:
    text = (project_root / "README.md").read_text(encoding="utf-8")
    fences = re.findall(r"^\s*```", text, flags=re.MULTILINE)
    assert len(fences) >= 2 and len(fences) % 2 == 0, (
        f"Unbalanced Markdown code fences in README.md ({len(fences)} found)"
    )


def test_f14_readme_referenced_local_paths_exist(project_root: Path) -> None:
    text = (project_root / "README.md").read_text(encoding="utf-8")
    expected_paths = (
        "app/Dockerfile",
        "terraform/terraform.tfvars.example",
        "gitops/argocd/application.yaml",
        ".github/workflows/ci-cd.yml",
    )
    for rel in expected_paths:
        assert rel in text, f"Expected {rel} referenced in README.md"
        assert (project_root / rel).is_file(), f"Referenced path missing on disk: {rel}"


def test_f14_readme_referenced_terraform_outputs_exist_in_outputs_tf(project_root: Path) -> None:
    readme = (project_root / "README.md").read_text(encoding="utf-8")
    outputs_hcl = (project_root / "terraform" / "outputs.tf").read_text(encoding="utf-8")
    declared = extract_hcl_block_names(outputs_hcl, "output")
    for output_name in (
        "github_actions_role_arn",
        "kubeconfig_ssh_command",
        "cloudwatch_dashboard_url",
        "ecr_repository_url",
    ):
        assert output_name in readme, f"README.md missing Terraform output '{output_name}'"
        assert output_name in declared, f"terraform/outputs.tf missing '{output_name}'"


def test_f14_readme_contains_no_real_credentials(project_root: Path) -> None:
    readme = (project_root / "README.md").read_text(encoding="utf-8")
    assert not re.search(r"AKIA[0-9A-Z]{16}", readme)
    assert "BEGIN RSA PRIVATE KEY" not in readme
    assert "BEGIN OPENSSH PRIVATE KEY" not in readme


def test_f14_readme_no_broken_relative_markdown_links(project_root: Path) -> None:
    readme = (project_root / "README.md").read_text(encoding="utf-8")
    links = re.findall(r"\[[^\]]+\]\(([^)]+)\)", readme)
    for target in links:
        clean = target.split("#", 1)[0].strip()
        if not clean or clean.startswith(("http://", "https://", "mailto:")):
            continue
        assert (project_root / clean).exists(), f"Broken relative Markdown link in README.md: {target}"
