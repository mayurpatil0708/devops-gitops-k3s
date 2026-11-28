#!/usr/bin/env python3
"""Unified E2E test suite runner for e2e_tests/.

Usage:
    python3 e2e_tests/run_e2e.py                # Auto-detects pytest (app/.venv or PATH), else standalone
    python3 e2e_tests/run_e2e.py --standalone   # Forces pure-Python runner (stdlib + PyYAML)
    python3 e2e_tests/run_e2e.py --tier 1       # Run only Tier 1 (or 2, 3, 4)
"""

from __future__ import annotations

import argparse
import importlib.util
import inspect
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

E2E_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = E2E_DIR.parent

TIER_FILES = {
    "1": "test_tier1_features.py",
    "2": "test_tier2_boundaries.py",
    "3": "test_tier3_pairwise.py",
    "4": "test_tier4_scenarios.py",
}


def _find_pytest() -> list[str] | None:
    venv_pytest = PROJECT_ROOT / "app" / ".venv" / "bin" / "pytest"
    if venv_pytest.is_file():
        return [str(venv_pytest)]
    probe = subprocess.run(
        [sys.executable, "-m", "pytest", "--version"],
        capture_output=True,
        check=False,
    )
    if probe.returncode == 0:
        return [sys.executable, "-m", "pytest"]
    which_pytest = shutil.which("pytest")
    if which_pytest:
        return [which_pytest]
    return None


def _load_module(path: Path):
    spec = importlib.util.spec_from_file_location(f"e2e_{path.stem}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_standalone(tiers: list[str], fail_fast: bool = False) -> int:
    if str(E2E_DIR) not in sys.path:
        sys.path.insert(0, str(E2E_DIR))

    total = 0
    passed = 0
    failed = 0
    failures: list[tuple[str, str]] = []
    start = time.monotonic()

    for tier_key in tiers:
        filename = TIER_FILES[tier_key]
        mod_path = E2E_DIR / filename
        mod = _load_module(mod_path)
        tests = [
            (name, obj)
            for name, obj in inspect.getmembers(mod, inspect.isfunction)
            if name.startswith("test_") and obj.__module__ == mod.__name__
        ]
        # Preserve source definition order
        tests.sort(key=lambda item: item[1].__code__.co_firstlineno)
        print(f"\n=== Tier {tier_key}: {filename} ({len(tests)} tests) ===")

        for name, fn in tests:
            total += 1
            sig = inspect.signature(fn)
            tmp_dir_obj: tempfile.TemporaryDirectory[str] | None = None
            kwargs = {}
            try:
                for param in sig.parameters:
                    if param == "project_root":
                        kwargs["project_root"] = PROJECT_ROOT
                    elif param == "tmp_path":
                        tmp_dir_obj = tempfile.TemporaryDirectory(prefix=f"e2e_{name}_")
                        kwargs["tmp_path"] = Path(tmp_dir_obj.name)
                    else:
                        raise RuntimeError(
                            f"Unsupported fixture parameter '{param}' in {filename}::{name}"
                        )
                fn(**kwargs)
                passed += 1
                print(f"  PASS  {name}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                tb = "".join(traceback.format_exception_only(type(exc), exc)).strip()
                failures.append((f"{filename}::{name}", tb))
                print(f"  FAIL  {name} -> {tb}")
                if fail_fast:
                    break
            finally:
                if tmp_dir_obj is not None:
                    tmp_dir_obj.cleanup()
        if fail_fast and failed:
            break

    elapsed = time.monotonic() - start
    print(f"\n{'=' * 60}")
    print(f"E2E Summary: {passed}/{total} passed, {failed} failed ({elapsed:.2f}s)")
    if failures:
        print("\nFailures:")
        for node_id, msg in failures[:20]:
            print(f"  - {node_id}: {msg}")
        if len(failures) > 20:
            print(f"  ... and {len(failures) - 20} more failures")
    return 0 if failed == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Run opaque-box E2E test suite")
    parser.add_argument(
        "--standalone",
        action="store_true",
        help="Force built-in Python runner instead of pytest",
    )
    parser.add_argument(
        "--tier",
        choices=["1", "2", "3", "4"],
        action="append",
        help="Run specific tier(s) only",
    )
    parser.add_argument(
        "-x", "--fail-fast",
        action="store_true",
        help="Stop on first failure (standalone mode)",
    )
    args = parser.parse_args()

    tiers = args.tier if args.tier else ["1", "2", "3", "4"]

    if not args.standalone:
        pytest_cmd = _find_pytest()
        if pytest_cmd is not None:
            cmd = [*pytest_cmd, "-c", str(E2E_DIR / "pytest.ini"), str(E2E_DIR)]
            if args.tier:
                expr = " or ".join(f"tier{t}" for t in tiers)
                cmd.extend(["-m", expr])
            if args.fail_fast:
                cmd.append("-x")
            print(f"Running via pytest: {' '.join(cmd)}")
            return subprocess.run(cmd, cwd=str(PROJECT_ROOT), check=False).returncode

    print("pytest not found (or --standalone requested); using standalone E2E runner.")
    return _run_standalone(tiers, fail_fast=args.fail_fast)


if __name__ == "__main__":
    raise SystemExit(main())
