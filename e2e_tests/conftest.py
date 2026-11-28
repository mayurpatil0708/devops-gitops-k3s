"""Shared fixtures and opaque-box test helpers for the E2E suite.

Designed to work seamlessly under `pytest -c e2e_tests/pytest.ini` AND via the
standalone `python3 e2e_tests/run_e2e.py` runner without requiring external
dependencies beyond stdlib + PyYAML.
"""

from __future__ import annotations

import atexit
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterator
import urllib.error
import urllib.request
import yaml

try:
    import pytest
except ImportError:  # pragma: no cover - allows standalone runner without global pytest
    pytest = None  # type: ignore[assignment]


PROJECT_ROOT = Path(__file__).resolve().parent.parent
E2E_DIR = Path(__file__).resolve().parent

_AWS_CRED_ENV_KEYS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_PROFILE",
    "AWS_DEFAULT_PROFILE",
    "AWS_SHARED_CREDENTIALS_FILE",
    "AWS_CONFIG_FILE",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_ROLE_ARN",
)

_IMAGE_TAG = "e2e-fastapi-portfolio:test"
_BUILT_IMAGE: str | None = None
_TEMP_DIRS_TO_CLEAN: list[Path] = []
_TF_CACHE: dict[str, dict[str, Any]] = {}


def _cleanup_resources() -> None:
    if _BUILT_IMAGE and shutil.which("docker"):
        subprocess.run(
            ["docker", "rmi", "-f", _BUILT_IMAGE],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    for d in _TEMP_DIRS_TO_CLEAN:
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_cleanup_resources)


def tier_mark(name: str):
    """Attach pytest.mark.<name> when pytest is available; no-op otherwise."""
    if pytest is not None:
        return getattr(pytest.mark, name)
    return lambda obj: obj


def _fixture(**kwargs):
    if pytest is not None:
        return pytest.fixture(**kwargs)
    return lambda fn: fn


@_fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT


def r4_clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return environment copy with all AWS credential variables stripped (R4)."""
    env = os.environ.copy()
    for key in _AWS_CRED_ENV_KEYS:
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def find_app_python() -> str:
    """Return app/.venv python if present, otherwise system python3."""
    venv_py = PROJECT_ROOT / "app" / ".venv" / "bin" / "python"
    if venv_py.is_file() and os.access(venv_py, os.X_OK):
        return str(venv_py)
    return sys.executable


def find_pytest_cmd() -> list[str]:
    """Return command prefix to invoke pytest, failing explicitly if unavailable."""
    venv_pytest = PROJECT_ROOT / "app" / ".venv" / "bin" / "pytest"
    if venv_pytest.is_file() and os.access(venv_pytest, os.X_OK):
        return [str(venv_pytest)]
    app_py = find_app_python()
    probe = subprocess.run(
        [app_py, "-m", "pytest", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode == 0:
        return [app_py, "-m", "pytest"]
    global_pytest = shutil.which("pytest")
    if global_pytest:
        return [global_pytest]
    raise AssertionError(
        "pytest is not installed in app/.venv or system PATH; cannot execute pytest suite."
    )


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http_request(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, str], str]:
    """Execute HTTP request without raising on 4xx/5xx status codes."""
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, body
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        return err.code, {k.lower(): v for k, v in err.headers.items()}, body


@dataclass
class LiveAppServer:
    base_url: str
    port: int
    proc: subprocess.Popen[str]
    _stdout: str | None = None
    _stderr: str | None = None

    def stop_and_collect(self) -> tuple[str, str]:
        if self._stdout is not None and self._stderr is not None:
            return self._stdout, self._stderr
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                out, err = self.proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                out, err = self.proc.communicate(timeout=5)
        else:
            out, err = self.proc.communicate(timeout=5)
        self._stdout = out
        self._stderr = err
        return out, err


@contextmanager
def run_uvicorn_server(
    extra_env: dict[str, str] | None = None,
    no_access_log: bool = True,
    startup_timeout: float = 15.0,
) -> Iterator[LiveAppServer]:
    """Boot real `uvicorn src.main:app` subprocess on an ephemeral localhost port."""
    app_dir = PROJECT_ROOT / "app"
    main_py = app_dir / "src" / "main.py"
    assert main_py.is_file(), f"Missing microservice entrypoint: {main_py}"

    app_py = find_app_python()
    port = find_free_port()
    cmd = [
        app_py,
        "-m",
        "uvicorn",
        "src.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    if no_access_log:
        cmd.append("--no-access-log")

    proc = subprocess.Popen(
        cmd,
        cwd=str(app_dir),
        env=r4_clean_env(extra_env),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    server = LiveAppServer(base_url=f"http://127.0.0.1:{port}", port=port, proc=proc)
    try:
        deadline = time.monotonic() + startup_timeout
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out, err = server.stop_and_collect()
                raise AssertionError(
                    f"uvicorn exited prematurely (code {proc.returncode}).\n"
                    f"stdout:\n{out}\nstderr:\n{err}"
                )
            try:
                status, _, _ = http_request(f"{server.base_url}/health", timeout=1.0)
                if status == 200:
                    break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            time.sleep(0.15)
        else:
            out, err = server.stop_and_collect()
            raise AssertionError(
                f"uvicorn did not become healthy within {startup_timeout}s "
                f"(last error: {last_err}).\nstdout:\n{out}\nstderr:\n{err}"
            )
        yield server
    finally:
        server.stop_and_collect()


def parse_stdout_json_lines(stdout_text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse non-empty stdout lines into JSON dicts and non-JSON remainder lines."""
    parsed: list[dict[str, Any]] = []
    non_json: list[str] = []
    for raw_line in stdout_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            non_json.append(line)
            continue
        if isinstance(obj, dict):
            parsed.append(obj)
        else:
            non_json.append(line)
    return parsed, non_json


def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    res = subprocess.run(
        ["docker", "info"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return res.returncode == 0


def ensure_test_image() -> str:
    """Build app/Dockerfile once per session and return the image tag."""
    global _BUILT_IMAGE
    app_dir = PROJECT_ROOT / "app"
    dockerfile = app_dir / "Dockerfile"
    assert dockerfile.is_file(), f"Missing Dockerfile: {dockerfile}"
    assert docker_available(), "Docker/Podman daemon is not available."

    if _BUILT_IMAGE is not None:
        return _BUILT_IMAGE

    res = subprocess.run(
        ["docker", "build", "-t", _IMAGE_TAG, str(app_dir)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert res.returncode == 0, (
        f"docker build failed (exit {res.returncode}):\n"
        f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"
    )
    _BUILT_IMAGE = _IMAGE_TAG
    return _IMAGE_TAG


@contextmanager
def run_container_ephemeral(
    image_tag: str,
    extra_run_args: list[str] | None = None,
    startup_timeout: float = 20.0,
) -> Iterator[tuple[str, str]]:
    """Run container detached on an ephemeral host port and remove on exit."""
    port = find_free_port()
    cmd = ["docker", "run", "-d", "-p", f"127.0.0.1:{port}:8000"]
    if extra_run_args:
        cmd.extend(extra_run_args)
    cmd.append(image_tag)

    start_res = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    assert start_res.returncode == 0, (
        f"docker run failed: {start_res.stderr}\n{start_res.stdout}"
    )
    container_id = start_res.stdout.strip().splitlines()[-1].strip()
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + startup_timeout
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            inspect_res = subprocess.run(
                ["docker", "inspect", "-f", "{{.State.Running}}", container_id],
                capture_output=True,
                text=True,
                check=False,
            )
            if inspect_res.returncode == 0 and inspect_res.stdout.strip() == "false":
                logs_res = subprocess.run(
                    ["docker", "logs", container_id],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                raise AssertionError(
                    f"Container exited prematurely.\nlogs:\n{logs_res.stdout}\n{logs_res.stderr}"
                )
            try:
                status, _, _ = http_request(f"{base_url}/health", timeout=1.0)
                if status == 200:
                    break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            time.sleep(0.25)
        else:
            logs_res = subprocess.run(
                ["docker", "logs", container_id],
                capture_output=True,
                text=True,
                check=False,
            )
            raise AssertionError(
                f"Container health endpoint did not respond 200 within {startup_timeout}s "
                f"(last error: {last_err}).\nlogs:\n{logs_res.stdout}\n{logs_res.stderr}"
            )
        yield base_url, container_id
    finally:
        subprocess.run(
            ["docker", "rm", "-f", container_id],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )


def run_terraform_cold_checks(tf_rel_path: str) -> dict[str, Any]:
    """Run fmt -check, init -backend=false, and validate -json in a clean temp copy (R4)."""
    if tf_rel_path in _TF_CACHE:
        return _TF_CACHE[tf_rel_path]

    src_dir = PROJECT_ROOT / tf_rel_path
    assert src_dir.is_dir(), f"Missing Terraform directory: {src_dir}"
    assert shutil.which("terraform"), "terraform binary not found in PATH"

    tmp_root = Path(tempfile.mkdtemp(prefix="e2e_tf_"))
    _TEMP_DIRS_TO_CLEAN.append(tmp_root)
    work_dir = tmp_root / "tf"
    shutil.copytree(
        src_dir,
        work_dir,
        ignore=shutil.ignore_patterns(".terraform", ".terraform.lock.hcl", "*.tfstate*"),
    )

    env = r4_clean_env({"TF_IN_AUTOMATION": "1"})

    fmt_res = subprocess.run(
        ["terraform", f"-chdir={work_dir}", "fmt", "-check", "-recursive", "-no-color"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    init_res = subprocess.run(
        ["terraform", f"-chdir={work_dir}", "init", "-backend=false", "-input=false", "-no-color"],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    val_res = subprocess.run(
        ["terraform", f"-chdir={work_dir}", "validate", "-json", "-no-color"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    val_json: dict[str, Any] = {}
    if val_res.stdout.strip():
        try:
            val_json = json.loads(val_res.stdout)
        except json.JSONDecodeError:
            val_json = {}

    result = {
        "fmt_rc": fmt_res.returncode,
        "fmt_out": fmt_res.stdout,
        "fmt_err": fmt_res.stderr,
        "init_rc": init_res.returncode,
        "init_out": init_res.stdout,
        "init_err": init_res.stderr,
        "val_rc": val_res.returncode,
        "val_out": val_res.stdout,
        "val_err": val_res.stderr,
        "val_json": val_json,
    }
    _TF_CACHE[tf_rel_path] = result
    return result


def read_tf_dir(tf_dir: Path) -> str:
    """Read and concatenate all *.tf files in a directory."""
    assert tf_dir.is_dir(), f"Missing Terraform directory: {tf_dir}"
    tf_files = sorted(p for p in tf_dir.glob("*.tf") if p.is_file())
    assert tf_files, f"No .tf files found in {tf_dir}"
    return "\n\n".join(p.read_text(encoding="utf-8") for p in tf_files)


def read_tf_tree(tf_dir: Path) -> str:
    """Read and concatenate all *.tf files recursively excluding .terraform."""
    assert tf_dir.is_dir(), f"Missing Terraform directory: {tf_dir}"
    tf_files = sorted(
        p for p in tf_dir.rglob("*.tf")
        if p.is_file() and ".terraform" not in p.parts
    )
    assert tf_files, f"No .tf files found in {tf_dir}"
    return "\n\n".join(p.read_text(encoding="utf-8") for p in tf_files)


def strip_hcl_comments(text: str) -> str:
    """Strip #, //, and /* */ comments while preserving string literals."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif text[i:i + 2] == "//":
            while i < n and text[i] != "\n":
                i += 1
        elif text[i:i + 2] == "/*":
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def extract_hcl_blocks(text: str, header_regex: str) -> list[str]:
    """Extract brace-balanced HCL blocks matching header_regex."""
    cleaned = strip_hcl_comments(text)
    blocks: list[str] = []
    for m in re.finditer(header_regex, cleaned, flags=re.MULTILINE):
        brace_start = cleaned.find("{", m.start())
        if brace_start == -1:
            continue
        depth = 0
        in_str = False
        i = brace_start
        n = len(cleaned)
        while i < n:
            ch = cleaned[i]
            if in_str:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        blocks.append(cleaned[m.start():i + 1])
                        break
            i += 1
    return blocks


def extract_hcl_block_names(text: str, block_type: str) -> set[str]:
    """Return declared names for HCL blocks like `output "foo"` or `variable "bar"`."""
    cleaned = strip_hcl_comments(text)
    pattern = rf'^\s*{re.escape(block_type)}\s+"([^"]+)"\s*\{{'
    return set(re.findall(pattern, cleaned, flags=re.MULTILINE))


def load_yaml_docs(path: Path) -> list[Any]:
    assert path.is_file(), f"Missing YAML file: {path}"
    content = path.read_text(encoding="utf-8")
    docs = list(yaml.safe_load_all(content))
    return [d for d in docs if d is not None]


def load_yaml_single(path: Path) -> dict[str, Any]:
    docs = load_yaml_docs(path)
    assert len(docs) == 1, f"Expected single YAML document in {path}, got {len(docs)}"
    assert isinstance(docs[0], dict), f"Expected YAML mapping in {path}"
    return docs[0]


def k8s_cpu_to_millicores(val: str | int | float) -> float:
    s = str(val).strip()
    if s.endswith("m"):
        return float(s[:-1])
    return float(s) * 1000.0


def k8s_mem_to_bytes(val: str | int | float) -> float:
    s = str(val).strip()
    units = {
        "Ki": 1024,
        "Mi": 1024 ** 2,
        "Gi": 1024 ** 3,
        "Ti": 1024 ** 4,
        "K": 1000,
        "M": 1000 ** 2,
        "G": 1000 ** 3,
        "T": 1000 ** 4,
    }
    for suffix, mult in units.items():
        if s.endswith(suffix):
            return float(s[:-len(suffix)]) * mult
    return float(s)
