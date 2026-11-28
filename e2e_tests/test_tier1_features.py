"""Tier 1: Feature Coverage E2E Tests (F1..F14, 5 tests per feature = 70 tests).

All checks are derived strictly from ORIGINAL_REQUEST.md and PROJECT.md
(Feature Inventory & Interface Contracts) using opaque-box verification.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import tomllib

from conftest import (
    docker_available,
    ensure_test_image,
    extract_hcl_block_names,
    extract_hcl_blocks,
    find_pytest_cmd,
    http_request,
    load_yaml_docs,
    load_yaml_single,
    parse_stdout_json_lines,
    pytest,
    r4_clean_env,
    read_tf_dir,
    run_terraform_cold_checks,
    run_uvicorn_server,
    strip_hcl_comments,
)

if pytest is not None:
    pytestmark = pytest.mark.tier1


# ===========================================================================
# F1: FastAPI Service & Endpoints (5 tests)
# ===========================================================================


def test_f1_app_files_and_requirements_exist(project_root: Path) -> None:
    app_dir = project_root / "app"
    assert (app_dir / "src" / "__init__.py").is_file()
    assert (app_dir / "src" / "main.py").is_file()
    req = (app_dir / "requirements.txt").read_text(encoding="utf-8").lower()
    req_dev = (app_dir / "requirements-dev.txt").read_text(encoding="utf-8").lower()
    assert "fastapi" in req
    assert "uvicorn" in req
    assert "pytest" in req_dev


def test_f1_root_endpoint_returns_200_metadata(project_root: Path) -> None:
    with run_uvicorn_server() as srv:
        status, headers, body = http_request(f"{srv.base_url}/")
    assert status == 200
    assert "application/json" in headers.get("content-type", "").lower()
    data = json.loads(body)
    assert data.get("status") == "ok"
    for key in ("service", "version", "environment"):
        assert isinstance(data.get(key), str) and data[key].strip(), f"Missing/empty '{key}'"


def test_f1_health_endpoint_returns_200_healthy(project_root: Path) -> None:
    with run_uvicorn_server() as srv:
        status, _, body = http_request(f"{srv.base_url}/health")
    assert status == 200
    assert json.loads(body) == {"status": "healthy"}


def test_f1_ready_endpoint_returns_200_ready(project_root: Path) -> None:
    with run_uvicorn_server() as srv:
        status, _, body = http_request(f"{srv.base_url}/ready")
    assert status == 200
    assert json.loads(body) == {"status": "ready"}


def test_f1_error_test_endpoint_returns_500_structured_json(project_root: Path) -> None:
    with run_uvicorn_server() as srv:
        status, _, body = http_request(f"{srv.base_url}/error-test")
    assert status == 500
    data = json.loads(body)
    assert data.get("status") == "error"
    assert isinstance(data.get("detail"), str) and data["detail"].strip()
    assert isinstance(data.get("request_id"), str) and data["request_id"].strip()


# ===========================================================================
# F2: Structured JSON Logging (5 tests)
# ===========================================================================


def test_f2_stdout_logs_are_single_line_json(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        for path in ("/", "/health", "/ready"):
            status, _, _ = http_request(f"{srv.base_url}{path}")
            assert status == 200
        stdout_text, _ = srv.stop_and_collect()

    parsed, non_json = parse_stdout_json_lines(stdout_text)
    assert len(parsed) >= 3, f"Expected JSON log lines on stdout, got {len(parsed)}: {stdout_text!r}"
    assert not non_json, f"Found non-JSON lines on stdout: {non_json}"


def test_f2_request_log_contains_required_schema_fields(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        status, _, _ = http_request(f"{srv.base_url}/")
        assert status == 200
        stdout_text, _ = srv.stop_and_collect()

    parsed, _ = parse_stdout_json_lines(stdout_text)
    req_logs = [
        entry for entry in parsed
        if entry.get("path") == "/"
        or ("GET" in str(entry.get("message", "")) and "/" in str(entry.get("message", "")))
    ]
    assert req_logs, f"No JSON log entry found for GET /: {parsed}"
    required = {"timestamp", "level", "logger", "message", "service", "environment", "request_id"}
    for field in required:
        assert field in req_logs[0] and str(req_logs[0][field]).strip(), (
            f"Missing or empty log field '{field}' in {req_logs[0]}"
        )


def test_f2_error_test_emits_error_level_json_log(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        status, _, body = http_request(f"{srv.base_url}/error-test")
        assert status == 500
        resp_data = json.loads(body)
        stdout_text, _ = srv.stop_and_collect()

    parsed, _ = parse_stdout_json_lines(stdout_text)
    error_logs = [entry for entry in parsed if str(entry.get("level", "")).upper() == "ERROR"]
    assert error_logs, f"Expected ERROR-level JSON log on stdout for /error-test; got {parsed}"
    req_id = resp_data["request_id"]
    assert any(entry.get("request_id") == req_id for entry in error_logs), (
        f"ERROR log did not correlate request_id={req_id!r}: {error_logs}"
    )


def test_f2_distinct_requests_have_distinct_request_ids(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        assert http_request(f"{srv.base_url}/")[0] == 200
        assert http_request(f"{srv.base_url}/")[0] == 200
        stdout_text, _ = srv.stop_and_collect()

    parsed, _ = parse_stdout_json_lines(stdout_text)
    root_logs = [
        e for e in parsed
        if e.get("path") == "/" or ("GET" in str(e.get("message", "")) and "/" in str(e.get("message", "")))
    ]
    ids = [str(e["request_id"]) for e in root_logs if e.get("request_id")]
    assert len(ids) >= 2, f"Expected >=2 request_ids for two requests, got {parsed}"
    assert len(set(ids)) >= 2, f"Expected distinct request_ids across requests, got {ids}"


def test_f2_no_access_log_suppresses_uvicorn_plain_access_lines(project_root: Path) -> None:
    with run_uvicorn_server(no_access_log=True) as srv:
        http_request(f"{srv.base_url}/health")
        stdout_text, stderr_text = srv.stop_and_collect()

    combined = stdout_text + "\n" + stderr_text
    plain_access_re = re.compile(r'127\.0\.0\.1:\d+\s+-\s+"GET\s+/health\s+HTTP/')
    assert not plain_access_re.search(combined), (
        f"Uvicorn plain access log leaked despite --no-access-log:\n{combined}"
    )


# ===========================================================================
# F3: Unit Test Suite (5 tests)
# ===========================================================================


def test_f3_unit_test_files_and_pyproject_configs_exist(project_root: Path) -> None:
    root_toml = project_root / "pyproject.toml"
    app_toml = project_root / "app" / "pyproject.toml"
    test_main = project_root / "app" / "tests" / "test_main.py"
    assert root_toml.is_file()
    assert app_toml.is_file()
    assert test_main.is_file()
    with root_toml.open("rb") as fh:
        assert isinstance(tomllib.load(fh), dict)
    with app_toml.open("rb") as fh:
        assert isinstance(tomllib.load(fh), dict)


def test_f3_pytest_succeeds_from_project_root(project_root: Path) -> None:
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
    assert res.returncode == 0, f"Root pytest -v failed:\n{res.stdout}\n{res.stderr}"
    assert "passed" in res.stdout


def test_f3_pytest_succeeds_from_app_directory(project_root: Path) -> None:
    pytest_cmd = find_pytest_cmd()
    res = subprocess.run(
        [*pytest_cmd, "-v"],
        cwd=str(project_root / "app"),
        env=r4_clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert res.returncode == 0, f"app/ pytest -v failed:\n{res.stdout}\n{res.stderr}"
    assert "passed" in res.stdout


def test_f3_unit_tests_cover_all_four_endpoints_and_logging(project_root: Path) -> None:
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
    out_lower = res.stdout.lower()
    for keyword in ("root", "health", "ready", "error", "log"):
        assert keyword in out_lower, (
            f"Expected unit test coverage for '{keyword}' in pytest -v output:\n{res.stdout}"
        )


def test_f3_pyproject_isolates_unit_tests_from_e2e_tests(project_root: Path) -> None:
    pytest_cmd = find_pytest_cmd()
    res = subprocess.run(
        [*pytest_cmd, "--collect-only", "-q"],
        cwd=str(project_root),
        env=r4_clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "e2e_tests" not in res.stdout, (
        f"Root pytest collection leaked into e2e_tests:\n{res.stdout}"
    )
    assert "app/tests" in res.stdout or "tests/test_main.py" in res.stdout


# ===========================================================================
# F4: Hardened Multi-Stage Dockerfile (5 tests)
# ===========================================================================


def test_f4_dockerfile_multi_stage_slim_bookworm(project_root: Path) -> None:
    df_path = project_root / "app" / "Dockerfile"
    assert df_path.is_file()
    content = df_path.read_text(encoding="utf-8")
    from_lines = [
        line.strip() for line in content.splitlines()
        if line.strip().upper().startswith("FROM ")
    ]
    assert len(from_lines) >= 2, f"Expected multi-stage build (>=2 FROM), found {from_lines}"
    assert all("python:3.12-slim-bookworm" in line for line in from_lines), (
        f"Expected python:3.12-slim-bookworm base stages, got {from_lines}"
    )


def test_f4_dockerfile_non_root_numeric_uid_10001(project_root: Path) -> None:
    content = (project_root / "app" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^\s*USER\s+10001(?::10001)?\s*$", content, flags=re.MULTILINE), (
        "Dockerfile must set numeric non-root USER 10001:10001"
    )
    assert re.search(r"^\s*EXPOSE\s+8000\b", content, flags=re.MULTILINE)


def test_f4_dockerfile_healthcheck_and_uvicorn_cmd(project_root: Path) -> None:
    content = (project_root / "app" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^\s*HEALTHCHECK\b", content, flags=re.MULTILINE)
    assert "/health" in content and "8000" in content
    assert "urllib.request" in content or "http.client" in content, (
        "HEALTHCHECK should use Python stdlib (no curl/wget dependency)"
    )
    assert "uvicorn" in content and "src.main:app" in content
    assert "--no-access-log" in content


def test_f4_dockerignore_and_gitignore_rules(project_root: Path) -> None:
    dockerignore = (project_root / "app" / ".dockerignore").read_text(encoding="utf-8")
    gitignore = (project_root / ".gitignore").read_text(encoding="utf-8")
    for pattern in (".venv", "__pycache__", ".pytest_cache"):
        assert pattern in dockerignore, f"Missing {pattern} in app/.dockerignore"
    for pattern in (".venv", "__pycache__", ".pytest_cache", ".terraform", "*.tfstate"):
        assert pattern in gitignore, f"Missing {pattern} in .gitignore"


def test_f4_docker_image_builds_cleanly(project_root: Path) -> None:
    assert docker_available(), "Docker/Podman daemon must be available on host"
    tag = ensure_test_image()
    res = subprocess.run(
        ["docker", "image", "inspect", tag],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert res.returncode == 0, f"Built image {tag} not inspectable: {res.stderr}"


# ===========================================================================
# F5: Terraform VPC & Security Groups Module (5 tests)
# ===========================================================================


def test_f5_vpc_module_files_and_resources_exist(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "vpc"))
    for res_type in ("aws_vpc", "aws_subnet", "aws_internet_gateway", "aws_route_table"):
        assert f'resource "{res_type}"' in hcl, f"Missing {res_type} in modules/vpc"


def test_f5_vpc_module_uses_standalone_sg_rule_resources(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "vpc"))
    assert 'resource "aws_vpc_security_group_ingress_rule"' in hcl
    assert 'resource "aws_vpc_security_group_egress_rule"' in hcl
    sg_blocks = extract_hcl_blocks(hcl, r'resource\s+"aws_security_group"\s+"[^"]+"')
    assert sg_blocks, "Expected aws_security_group resources in modules/vpc"
    for blk in sg_blocks:
        assert not re.search(r"^\s*(ingress|egress)\s*\{", blk, flags=re.MULTILINE), (
            "modules/vpc must use standalone SG rule resources, not inline ingress/egress blocks"
        )


def test_f5_vpc_module_declares_required_ports(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "vpc"))
    for port in ("22", "80", "443", "6443", "8472", "10250"):
        assert re.search(rf"\b(?:from_port|to_port)\s*=\s*{port}\b", hcl), (
            f"Expected SG rule for port {port} in modules/vpc"
        )
    assert re.search(r'ip_protocol\s*=\s*"udp"', hcl, flags=re.IGNORECASE)


def test_f5_vpc_module_declares_contract_outputs(project_root: Path) -> None:
    hcl = read_tf_dir(project_root / "terraform" / "modules" / "vpc")
    outputs = extract_hcl_block_names(hcl, "output")
    expected = {"vpc_id", "public_subnet_ids", "k3s_master_sg_id", "k3s_worker_sg_id"}
    assert expected.issubset(outputs), f"Missing VPC outputs: {expected - outputs}"


def test_f5_vpc_module_standalone_init_validate(project_root: Path) -> None:
    res = run_terraform_cold_checks("terraform/modules/vpc")
    assert res["fmt_rc"] == 0, f"fmt failed:\n{res['fmt_out']}\n{res['fmt_err']}"
    assert res["init_rc"] == 0, f"init failed:\n{res['init_out']}\n{res['init_err']}"
    assert res["val_rc"] == 0, f"validate failed:\n{res['val_out']}\n{res['val_err']}"


# ===========================================================================
# F6: Terraform ECR Module (5 tests)
# ===========================================================================


def test_f6_ecr_module_defines_repo_with_scan_and_encryption(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "ecr"))
    assert 'resource "aws_ecr_repository"' in hcl
    assert re.search(r"scan_on_push\s*=\s*true", hcl)
    assert re.search(r'encryption_type\s*=\s*"AES256"', hcl)
    assert re.search(r"force_delete\s*=\s*true", hcl)


def test_f6_ecr_module_default_repository_name(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "ecr"))
    var_blocks = extract_hcl_blocks(hcl, r'variable\s+"repository_name"')
    assert var_blocks, "Expected variable repository_name in modules/ecr"
    assert re.search(r'default\s*=\s*"fastapi-service"', var_blocks[0])


def test_f6_ecr_module_defines_lifecycle_policy(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "ecr"))
    assert 'resource "aws_ecr_lifecycle_policy"' in hcl
    assert "untagged" in hcl
    assert "imageCountMoreThan" in hcl
    assert "expire" in hcl


def test_f6_ecr_module_declares_contract_outputs(project_root: Path) -> None:
    hcl = read_tf_dir(project_root / "terraform" / "modules" / "ecr")
    outputs = extract_hcl_block_names(hcl, "output")
    expected = {"repository_url", "repository_arn", "repository_name", "registry_id"}
    assert expected.issubset(outputs), f"Missing ECR outputs: {expected - outputs}"


def test_f6_ecr_module_fmt_and_validate(project_root: Path) -> None:
    res = run_terraform_cold_checks("terraform/modules/ecr")
    assert res["fmt_rc"] == 0, res["fmt_out"] + res["fmt_err"]
    assert res["init_rc"] == 0, res["init_out"] + res["init_err"]
    assert res["val_rc"] == 0, res["val_out"] + res["val_err"]


# ===========================================================================
# F7: Terraform GitHub OIDC Module (5 tests)
# ===========================================================================


def test_f7_oidc_module_defines_provider_with_github_url_and_thumbprints(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "github-oidc"))
    assert 'resource "aws_iam_openid_connect_provider"' in hcl
    assert "token.actions.githubusercontent.com" in hcl
    assert "sts.amazonaws.com" in hcl
    assert "thumbprint_list" in hcl


def test_f7_oidc_module_supports_optional_provider_creation(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "github-oidc"))
    oidc_blocks = extract_hcl_blocks(
        hcl, r'resource\s+"aws_iam_openid_connect_provider"\s+"[^"]+"'
    )
    assert oidc_blocks
    assert re.search(r"\bcount\s*=", oidc_blocks[0]), (
        "OIDC provider should support conditional creation via count + boolean variable"
    )
    bool_vars = [
        blk for blk in extract_hcl_blocks(hcl, r'variable\s+"[^"]+"')
        if re.search(r"type\s*=\s*bool", blk)
    ]
    assert bool_vars, "Expected a bool variable controlling OIDC provider creation"


def test_f7_oidc_module_trust_policy_scoped_to_repo(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "github-oidc"))
    assert 'resource "aws_iam_role"' in hcl
    assert "AssumeRoleWithWebIdentity" in hcl
    assert "token.actions.githubusercontent.com:aud" in hcl
    assert "token.actions.githubusercontent.com:sub" in hcl
    assert "repo:" in hcl


def test_f7_oidc_module_least_privilege_ecr_push_permissions(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "github-oidc"))
    assert "ecr:GetAuthorizationToken" in hcl
    for action in (
        "ecr:InitiateLayerUpload",
        "ecr:UploadLayerPart",
        "ecr:CompleteLayerUpload",
        "ecr:PutImage",
        "ecr:BatchCheckLayerAvailability",
    ):
        assert action in hcl, f"Missing least-privilege ECR push action {action}"


def test_f7_oidc_module_outputs_and_validate(project_root: Path) -> None:
    hcl = read_tf_dir(project_root / "terraform" / "modules" / "github-oidc")
    outputs = extract_hcl_block_names(hcl, "output")
    expected = {"role_arn", "role_name", "oidc_provider_arn"}
    assert expected.issubset(outputs), f"Missing github-oidc outputs: {expected - outputs}"
    res = run_terraform_cold_checks("terraform/modules/github-oidc")
    assert res["fmt_rc"] == 0, res["fmt_out"] + res["fmt_err"]
    assert res["init_rc"] == 0, res["init_out"] + res["init_err"]
    assert res["val_rc"] == 0, res["val_out"] + res["val_err"]


# ===========================================================================
# F8: Terraform k3s EC2 + ArgoCD + CWAgent Module (5 tests)
# ===========================================================================


def test_f8_k3s_module_defines_master_worker_ec2_and_iam_profile(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "k3s"))
    instances = extract_hcl_blocks(hcl, r'resource\s+"aws_instance"\s+"[^"]+"')
    assert len(instances) >= 2, "Expected at least 2 aws_instance resources (master & worker)"
    assert 'resource "aws_iam_role"' in hcl
    assert 'resource "aws_iam_instance_profile"' in hcl
    assert "AmazonEC2ContainerRegistryReadOnly" in hcl
    assert "CloudWatchAgentServerPolicy" in hcl
    assert "AmazonSSMManagedInstanceCore" in hcl


def test_f8_k3s_module_enforces_imdsv2_and_min_instance_size(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "k3s"))
    instances = extract_hcl_blocks(hcl, r'resource\s+"aws_instance"\s+"[^"]+"')
    for inst in instances:
        assert re.search(r'http_tokens\s*=\s*"required"', inst), (
            "Every EC2 instance in modules/k3s must enforce IMDSv2 (http_tokens = required)"
        )
    assert not re.search(r'default\s*=\s*"t[23]\.(?:nano|micro)"', hcl), (
        "k3s nodes must default to >= t3.small (not nano/micro)"
    )


def test_f8_k3s_master_userdata_installs_k3s_argocd_cwagent_ecr_refresh(project_root: Path) -> None:
    master_tpl = project_root / "terraform" / "modules" / "k3s" / "templates" / "master_userdata.sh.tftpl"
    assert master_tpl.is_file(), f"Missing {master_tpl}"
    text = master_tpl.read_text(encoding="utf-8")
    assert "k3s" in text and "--tls-san" in text
    assert "argocd" in text
    assert "registries.yaml" in text and "ecr" in text.lower()
    assert "cloudwatch-agent" in text.lower()


def test_f8_k3s_worker_userdata_polls_master_and_joins_with_cwagent(project_root: Path) -> None:
    worker_tpl = project_root / "terraform" / "modules" / "k3s" / "templates" / "worker_userdata.sh.tftpl"
    assert worker_tpl.is_file(), f"Missing {worker_tpl}"
    text = worker_tpl.read_text(encoding="utf-8")
    assert "k3s" in text and ("K3S_URL" in text or "agent" in text)
    assert "until " in text or "while " in text, "Worker userdata should poll master before joining"
    assert "registries.yaml" in text
    assert "cloudwatch-agent" in text.lower()


def test_f8_k3s_module_outputs_and_fmt_check(project_root: Path) -> None:
    hcl = read_tf_dir(project_root / "terraform" / "modules" / "k3s")
    outputs = extract_hcl_block_names(hcl, "output")
    expected = {
        "master_instance_id",
        "master_public_ip",
        "master_private_ip",
        "worker_instance_id",
        "worker_public_ip",
        "worker_private_ip",
        "node_iam_role_arn",
    }
    assert expected.issubset(outputs), f"Missing k3s outputs: {expected - outputs}"
    res = subprocess.run(
        ["terraform", "-chdir=" + str(project_root / "terraform" / "modules" / "k3s"), "fmt", "-check", "-recursive"],
        env=r4_clean_env(),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr


# ===========================================================================
# F9: Terraform Observability Module & Root Wiring (5 tests)
# ===========================================================================


def test_f9_observability_module_defines_log_group_dashboard_alarms(project_root: Path) -> None:
    obs_dir = project_root / "terraform" / "modules" / "observability"
    hcl = strip_hcl_comments(read_tf_dir(obs_dir))
    assert 'resource "aws_cloudwatch_log_group"' in hcl
    assert 'resource "aws_cloudwatch_dashboard"' in hcl
    assert 'resource "aws_cloudwatch_metric_alarm"' in hcl
    outputs = extract_hcl_block_names(hcl, "output")
    expected = {
        "log_group_name",
        "log_group_arn",
        "dashboard_name",
        "dashboard_arn",
        "cpu_alarm_names",
        "cpu_alarm_arns",
    }
    assert expected.issubset(outputs), f"Missing observability outputs: {expected - outputs}"


def test_f9_observability_dashboard_widgets_cover_cpu_mem_disk_logs(project_root: Path) -> None:
    hcl = strip_hcl_comments(read_tf_dir(project_root / "terraform" / "modules" / "observability"))
    assert "CPUUtilization" in hcl
    assert "CWAgent" in hcl
    assert "mem_used_percent" in hcl
    assert "disk_used_percent" in hcl
    assert "InstanceId" in hcl
    assert '"log"' in hcl or "'log'" in hcl, "Expected Logs Insights widget in CloudWatch Dashboard"


def test_f9_root_terraform_files_versions_and_default_tags(project_root: Path) -> None:
    tf_root = project_root / "terraform"
    for fname in (
        "versions.tf",
        "providers.tf",
        "backend.tf",
        "main.tf",
        "variables.tf",
        "outputs.tf",
        "terraform.tfvars.example",
    ):
        assert (tf_root / fname).is_file(), f"Missing terraform/{fname}"

    versions = strip_hcl_comments((tf_root / "versions.tf").read_text(encoding="utf-8"))
    assert "~> 5.45" in versions
    providers = strip_hcl_comments((tf_root / "providers.tf").read_text(encoding="utf-8"))
    assert "default_tags" in providers


def test_f9_root_outputs_match_exact_14_contract_names(project_root: Path) -> None:
    outputs_hcl = (project_root / "terraform" / "outputs.tf").read_text(encoding="utf-8")
    declared = extract_hcl_block_names(outputs_hcl, "output")
    expected = {
        "vpc_id",
        "public_subnet_ids",
        "ecr_repository_url",
        "ecr_repository_name",
        "github_actions_role_arn",
        "k3s_master_public_ip",
        "k3s_master_private_ip",
        "k3s_worker_public_ip",
        "k3s_worker_private_ip",
        "cloudwatch_log_group_name",
        "cloudwatch_dashboard_name",
        "cloudwatch_dashboard_url",
        "cloudwatch_cpu_alarm_names",
        "kubeconfig_ssh_command",
    }
    assert expected.issubset(declared), f"Missing root outputs: {expected - declared}"


def test_f9_root_terraform_fmt_init_and_validate_cold_r4(project_root: Path) -> None:
    res = run_terraform_cold_checks("terraform")
    assert res["fmt_rc"] == 0, f"terraform fmt -check failed:\n{res['fmt_out']}\n{res['fmt_err']}"
    assert res["init_rc"] == 0, f"terraform init -backend=false failed:\n{res['init_out']}\n{res['init_err']}"
    assert res["val_rc"] == 0, f"terraform validate failed:\n{res['val_out']}\n{res['val_err']}"
    assert res["val_json"].get("valid") is True


# ===========================================================================
# F10: Kubernetes GitOps Workload Manifests (5 tests)
# ===========================================================================


def test_f10_all_gitops_app_manifests_parse_cleanly(project_root: Path) -> None:
    app_gitops = project_root / "gitops" / "app"
    for fname in ("deployment.yaml", "service.yaml", "ingress.yaml"):
        docs = load_yaml_docs(app_gitops / fname)
        assert len(docs) >= 1


def test_f10_deployment_replicas_resources_and_probes(project_root: Path) -> None:
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    assert dep.get("kind") == "Deployment"
    assert dep["spec"]["replicas"] == 2
    container = dep["spec"]["template"]["spec"]["containers"][0]
    assert container["resources"]["requests"]["cpu"]
    assert container["resources"]["requests"]["memory"]
    assert container["resources"]["limits"]["cpu"]
    assert container["resources"]["limits"]["memory"]
    assert container["livenessProbe"]["httpGet"]["path"] == "/health"
    assert container["livenessProbe"]["httpGet"]["port"] in (8000, "http")
    assert container["readinessProbe"]["httpGet"]["path"] == "/ready"
    assert container["readinessProbe"]["httpGet"]["port"] in (8000, "http")


def test_f10_deployment_hardened_security_context_and_tmp_emptydir(project_root: Path) -> None:
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    pod_spec = dep["spec"]["template"]["spec"]
    pod_sc = pod_spec.get("securityContext", {})
    c_sc = pod_spec["containers"][0].get("securityContext", {})
    assert pod_sc.get("runAsNonRoot") is True or c_sc.get("runAsNonRoot") is True
    assert (c_sc.get("runAsUser") or pod_sc.get("runAsUser")) == 10001
    assert (c_sc.get("runAsGroup") or pod_sc.get("runAsGroup")) == 10001
    assert c_sc.get("readOnlyRootFilesystem") is True

    mounts = {m["mountPath"]: m["name"] for m in pod_spec["containers"][0].get("volumeMounts", [])}
    assert "/tmp" in mounts, "Expected /tmp volumeMount for readOnlyRootFilesystem"
    vols = {v["name"]: v for v in pod_spec.get("volumes", [])}
    assert "emptyDir" in vols[mounts["/tmp"]]


def test_f10_deployment_initial_image_placeholder(project_root: Path) -> None:
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    image = dep["spec"]["template"]["spec"]["containers"][0]["image"]
    assert image == "000000000000.dkr.ecr.us-east-1.amazonaws.com/fastapi-service:initial"


def test_f10_service_and_ingress_contracts(project_root: Path) -> None:
    dep = load_yaml_single(project_root / "gitops" / "app" / "deployment.yaml")
    svc = load_yaml_single(project_root / "gitops" / "app" / "service.yaml")
    ing = load_yaml_single(project_root / "gitops" / "app" / "ingress.yaml")

    assert svc.get("kind") == "Service"
    assert svc["spec"].get("type", "ClusterIP") == "ClusterIP"
    ports = svc["spec"]["ports"]
    assert any(p["port"] == 80 and p["targetPort"] in (8000, "http") for p in ports)
    pod_labels = dep["spec"]["template"]["metadata"]["labels"]
    for k, v in svc["spec"]["selector"].items():
        assert pod_labels.get(k) == v

    assert ing.get("kind") == "Ingress"
    assert ing["spec"].get("ingressClassName") == "traefik"
    backend = ing["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]
    assert backend["name"] == svc["metadata"]["name"]
    assert backend["port"].get("number") == 80 or backend["port"].get("name") == "http"


# ===========================================================================
# F11: ArgoCD Application Manifest (5 tests)
# ===========================================================================


def test_f11_argocd_application_parses_as_valid_yaml(project_root: Path) -> None:
    app_manifest = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    assert isinstance(app_manifest, dict)


def test_f11_argocd_application_apiversion_kind_and_namespace(project_root: Path) -> None:
    app_manifest = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    assert app_manifest.get("apiVersion") == "argoproj.io/v1alpha1"
    assert app_manifest.get("kind") == "Application"
    assert app_manifest.get("metadata", {}).get("namespace") == "argocd"


def test_f11_argocd_application_source_and_destination(project_root: Path) -> None:
    app_manifest = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    spec = app_manifest["spec"]
    assert spec["source"]["path"] == "gitops/app"
    assert spec["destination"]["namespace"] == "app"
    assert spec["destination"]["server"] == "https://kubernetes.default.svc"


def test_f11_argocd_application_automated_sync_prune_and_selfheal(project_root: Path) -> None:
    app_manifest = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    automated = app_manifest["spec"]["syncPolicy"]["automated"]
    assert automated.get("prune") is True
    assert automated.get("selfHeal") is True


def test_f11_argocd_application_sync_options_create_namespace(project_root: Path) -> None:
    app_manifest = load_yaml_single(project_root / "gitops" / "argocd" / "application.yaml")
    sync_opts = app_manifest["spec"]["syncPolicy"].get("syncOptions", [])
    assert "CreateNamespace=true" in sync_opts


# ===========================================================================
# F12: GitHub Actions App CI/CD Workflow (5 tests)
# ===========================================================================


def test_f12_cicd_workflow_parses_cleanly_with_triggers(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "ci-cd.yml")
    triggers = wf.get("on") or wf.get(True)
    assert isinstance(triggers, dict)
    assert "push" in triggers and "pull_request" in triggers
    assert "jobs" in wf and isinstance(wf["jobs"], dict)


def test_f12_cicd_test_job_runs_pytest_and_docker_build(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "ci-cd.yml")
    test_job = wf["jobs"]["test"]
    steps_text = "\n".join(str(s.get("run", "")) + " " + str(s.get("uses", "")) for s in test_job["steps"])
    assert "pytest -v" in steps_text
    assert "docker build" in steps_text or "docker/build-push-action" in steps_text


def test_f12_cicd_build_and_deploy_uses_oidc_no_static_keys(project_root: Path) -> None:
    wf_path = project_root / ".github" / "workflows" / "ci-cd.yml"
    wf = load_yaml_single(wf_path)
    deploy_job = wf["jobs"]["build-and-deploy"]
    perms = deploy_job.get("permissions") or wf.get("permissions") or {}
    assert perms.get("id-token") == "write"
    assert perms.get("contents") == "write"
    raw = wf_path.read_text(encoding="utf-8")
    assert "aws-actions/configure-aws-credentials" in raw
    assert "secrets.AWS_ROLE_ARN" in raw
    assert "aws-access-key-id" not in raw
    assert "aws-secret-access-key" not in raw


def test_f12_cicd_pushes_sha_tag_updates_gitops_with_skip_ci(project_root: Path) -> None:
    raw = (project_root / ".github" / "workflows" / "ci-cd.yml").read_text(encoding="utf-8")
    assert "github.sha" in raw
    assert "yq" in raw
    assert "gitops/app/deployment.yaml" in raw
    assert "[skip ci]" in raw


def test_f12_cicd_has_concurrency_guard_and_needs_test(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "ci-cd.yml")
    deploy_job = wf["jobs"]["build-and-deploy"]
    needs = deploy_job.get("needs")
    assert needs == "test" or (isinstance(needs, list) and "test" in needs)
    assert "concurrency" in wf or "concurrency" in deploy_job
    cond = str(deploy_job.get("if", ""))
    assert "main" in cond or "pull_request" in cond


# ===========================================================================
# F13: GitHub Actions Terraform PR Workflow (5 tests)
# ===========================================================================


def test_f13_terraform_pr_workflow_parses_cleanly(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "terraform-pr.yml")
    assert isinstance(wf.get("jobs"), dict) and len(wf["jobs"]) >= 1


def test_f13_terraform_pr_triggers_on_pull_request_terraform_paths(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "terraform-pr.yml")
    triggers = wf.get("on") or wf.get(True)
    assert isinstance(triggers, dict) and "pull_request" in triggers
    paths = triggers["pull_request"].get("paths", [])
    assert any("terraform" in p for p in paths), f"Expected terraform/** path filter, got {paths}"


def test_f13_terraform_pr_uses_terraform_working_directory(project_root: Path) -> None:
    wf = load_yaml_single(project_root / ".github" / "workflows" / "terraform-pr.yml")
    job = next(iter(wf["jobs"].values()))
    default_wd = job.get("defaults", {}).get("run", {}).get("working-directory")
    step_wds = [s.get("working-directory") for s in job["steps"] if s.get("working-directory")]
    assert default_wd == "terraform" or ("terraform" in step_wds)


def test_f13_terraform_pr_runs_fmt_init_and_validate(project_root: Path) -> None:
    raw = (project_root / ".github" / "workflows" / "terraform-pr.yml").read_text(encoding="utf-8")
    assert "terraform fmt -check -recursive" in raw
    assert "terraform init -backend=false" in raw
    assert "terraform validate" in raw


def test_f13_terraform_pr_uses_setup_terraform_action(project_root: Path) -> None:
    raw = (project_root / ".github" / "workflows" / "terraform-pr.yml").read_text(encoding="utf-8")
    assert re.search(r"hashicorp/setup-terraform@v\d+", raw)


# ===========================================================================
# F14: Project Documentation (5 tests)
# ===========================================================================


def test_f14_readme_exists_and_has_architecture_diagram(project_root: Path) -> None:
    readme = project_root / "README.md"
    assert readme.is_file()
    text = readme.read_text(encoding="utf-8")
    assert len(text) > 1500, "README.md is unexpectedly short"
    assert "```" in text
    lower = text.lower()
    for term in ("vpc", "ecr", "k3s", "argocd", "cloudwatch"):
        assert term in lower, f"Expected '{term}' in README architecture/content"


def test_f14_readme_documents_prerequisites_and_local_verification(project_root: Path) -> None:
    text = (project_root / "README.md").read_text(encoding="utf-8")
    lower = text.lower()
    assert "prerequisite" in lower
    assert "pytest" in text
    assert "docker build" in text
    assert "terraform fmt" in text and "terraform validate" in text


def test_f14_readme_documents_aws_deploy_and_github_oidc(project_root: Path) -> None:
    text = (project_root / "README.md").read_text(encoding="utf-8")
    assert "terraform.tfvars" in text
    assert "terraform apply" in text
    assert "AWS_ROLE_ARN" in text
    assert "AWS_REGION" in text
    assert "ECR_REPOSITORY" in text


def test_f14_readme_documents_kubeconfig_and_argocd_access(project_root: Path) -> None:
    text = (project_root / "README.md").read_text(encoding="utf-8")
    assert "kubeconfig" in text.lower()
    assert "/etc/rancher/k3s/k3s.yaml" in text or "kubeconfig_ssh_command" in text
    assert "argocd" in text.lower()
    assert "argocd-initial-admin-secret" in text or "port-forward" in text


def test_f14_readme_documents_cloudwatch_and_terraform_destroy(project_root: Path) -> None:
    text = (project_root / "README.md").read_text(encoding="utf-8")
    assert "cloudwatch" in text.lower()
    assert "terraform destroy" in text
