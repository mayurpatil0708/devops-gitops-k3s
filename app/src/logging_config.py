"""Structured single-line JSON logging to sys.stdout (Kubernetes readOnlyRootFilesystem-safe)."""

from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import sys
from typing import Any, TextIO

from src.config import load_settings

# Context variable for request_id propagation
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_EXTRA_FIELDS: tuple[str, ...] = (
    "request_id",
    "method",
    "path",
    "status_code",
    "duration_ms",
    "client_ip",
    "error_type",
    "detail",
    "event",
    "port",
    "pod",
)

_MANAGED_LOGGERS: tuple[str, ...] = (
    "uvicorn",
    "uvicorn.error",
    "fastapi",
    "app",
    "app.main",
    "app.request",
    "py.warnings",
)


class DynamicStdoutHandler(logging.StreamHandler):
    """StreamHandler that always resolves the current sys.stdout dynamically."""

    def __init__(self) -> None:
        super().__init__(sys.stdout)

    @property
    def stream(self) -> TextIO:
        return sys.stdout

    @stream.setter
    def stream(self, _value: Any) -> None:
        # Ignore static stream binding so sys.stdout redirection (e.g. pytest capsys) works.
        pass


class JsonFormatter(logging.Formatter):
    """Formats every LogRecord as a single-line JSON object."""

    def __init__(self, service: str, environment: str) -> None:
        super().__init__()
        self.service = service
        self.environment = environment

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.%fZ"
        )
        # Get request_id from contextvar if not on record
        request_id = getattr(record, "request_id", None)
        if request_id is None:
            request_id = request_id_var.get()

        payload: dict[str, Any] = {
            "timestamp": timestamp,
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "service": self.service,
            "environment": self.environment,
        }

        if request_id:
            payload["request_id"] = request_id

        for field in _EXTRA_FIELDS:
            if field == "request_id":
                continue  # Already handled
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value

        # Get pod hostname for Kubernetes identification
        if "pod" not in payload:
            import socket
            payload["pod"] = socket.gethostname()

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        if record.stack_info:
            payload["stack_info"] = self.formatStack(record.stack_info)

        return json.dumps(payload, default=str, ensure_ascii=False)


def _is_pytest_capture_handler(handler: logging.Handler) -> bool:
    """Preserve pytest caplog handlers during test runs."""
    return (
        type(handler).__name__ == "LogCaptureHandler"
        or "_pytest" in type(handler).__module__
    )


def configure_logging(
    service: str | None = None,
    environment: str | None = None,
    log_level: str | None = None,
) -> None:
    """Configure root and server/framework loggers for single-line JSON stdout."""
    if service is None or environment is None or log_level is None:
        current_settings = load_settings()
        service = current_settings.app_name if service is None else service
        environment = current_settings.app_env if environment is None else environment
        log_level = current_settings.log_level if log_level is None else log_level

    numeric_level = getattr(logging, log_level.upper(), logging.INFO)
    if not isinstance(numeric_level, int):
        numeric_level = logging.INFO

    root_logger = logging.getLogger()
    preserved_handlers = [
        h for h in root_logger.handlers if _is_pytest_capture_handler(h)
    ]
    root_logger.handlers.clear()
    for handler in preserved_handlers:
        root_logger.addHandler(handler)

    stdout_handler = DynamicStdoutHandler()
    stdout_handler.setLevel(numeric_level)
    stdout_handler.setFormatter(
        JsonFormatter(service=service, environment=environment)
    )
    root_logger.addHandler(stdout_handler)
    root_logger.setLevel(numeric_level)

    for logger_name in _MANAGED_LOGGERS:
        managed = logging.getLogger(logger_name)
        managed.handlers.clear()
        managed.propagate = True
        managed.setLevel(numeric_level)

    access_logger = logging.getLogger("uvicorn.access")
    if access_logger.handlers:
        access_logger.handlers.clear()
        access_logger.propagate = True
        access_logger.setLevel(numeric_level)

    logging.captureWarnings(True)