from __future__ import annotations

import logging
import os
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Ensure `app/` is on sys.path regardless of CWD or pytest invocation mode.
APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import src.main as main_module  # noqa: E402
from src.logging_config import configure_logging  # noqa: E402


def _rebind_stdout_handlers() -> None:
    """Point standard StreamHandlers to the active sys.stdout (supports pytest capsys).

    Skips subclasses such as pytest's LogCaptureHandler so caplog remains intact.
    """
    logger_names = ("", "app", "app.main", "app.request", "uvicorn", "uvicorn.error")
    seen_ids: set[int] = set()
    for name in logger_names:
        logger_obj = logging.getLogger(name)
        for handler in logger_obj.handlers:
            if id(handler) in seen_ids:
                continue
            seen_ids.add(id(handler))
            if type(handler) is logging.StreamHandler:
                handler.setStream(sys.stdout)


@pytest.fixture()
def stdout_capture(capsys: pytest.CaptureFixture[str]) -> pytest.CaptureFixture[str]:
    """Configure JSON logging and capture serialized stdout output per test."""
    configure_logging()
    _rebind_stdout_handlers()
    capsys.readouterr()  # Clear any prior buffered output before the test body runs
    return capsys


@pytest.fixture()
def test_db_path(tmp_path: Path) -> str:
    """Create a unique test database path for each test."""
    return str(tmp_path / f"test_novashop_{uuid.uuid4().hex}.db")


def _reset_rate_limiters(app_obj: object) -> None:
    """Clear in-memory RateLimiter buckets on the ASGI middleware stack."""
    node = getattr(app_obj, "middleware_stack", None)
    while node is not None:
        if isinstance(node, main_module.RateLimitMiddleware):
            for limiter in (node.default_limiter, node.orders_limiter, node.reviews_limiter):
                with limiter._lock:
                    limiter._requests.clear()
        node = getattr(node, "app", None)


@pytest.fixture()
def client(
    stdout_capture: pytest.CaptureFixture[str],
    test_db_path: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    """Provide a FastAPI TestClient with active ASGI lifespan and bound stdout logs."""
    # Point to test database
    monkeypatch.setenv("DB_PATH", test_db_path)
    
    # Reimport to pick up new DB path
    import importlib
    import src.config as config_module
    importlib.reload(config_module)
    
    with TestClient(main_module.app) as test_client:
        _reset_rate_limiters(main_module.app)
        yield test_client


@pytest.fixture(scope="module")
def module_client() -> Iterator[TestClient]:
    """Provides a TestClient for module-level tests that reuse the same DB."""
    test_db = f"/tmp/novashop_test_module_{uuid.uuid4().hex}.db"
    os.environ["DB_PATH"] = test_db
    
    import importlib
    import src.config as config_module
    importlib.reload(config_module)
    
    configure_logging()
    _rebind_stdout_handlers()
    
    with TestClient(main_module.app) as test_client:
        yield test_client
    
    # Cleanup
    try:
        os.remove(test_db)
    except FileNotFoundError:
        pass
    finally:
        del os.environ["DB_PATH"]