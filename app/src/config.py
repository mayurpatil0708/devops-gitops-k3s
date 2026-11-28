"""Environment-driven application configuration (no local disk I/O)."""

from dataclasses import dataclass
import os

VALID_LOG_LEVELS: frozenset[str] = frozenset(
    {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
)


def _parse_port(raw_port: str | None, default: int = 8000) -> int:
    """Parse and validate TCP port number from environment."""
    if raw_port is None or not raw_port.strip():
        return default
    port = int(raw_port.strip())
    if not 1 <= port <= 65535:
        raise ValueError(f"PORT must be between 1 and 65535, got {port}")
    return port


def _parse_log_level(raw_level: str | None, default: str = "INFO") -> str:
    """Normalize log level string, falling back to default if unrecognized."""
    if raw_level is None or not raw_level.strip():
        return default
    normalized = raw_level.strip().upper()
    return normalized if normalized in VALID_LOG_LEVELS else default


@dataclass(frozen=True)
class Settings:
    """Immutable service configuration loaded from environment variables."""

    app_name: str = "NovaShop"
    app_version: str = "2.0.0"
    app_env: str = "development"
    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000
    db_path: str = "/tmp/novashop.db"
    database_url: str = "/tmp/novashop.db"
    tax_rate: float = 0.08
    rate_limit_orders_per_minute: int = 10
    rate_limit_reviews_per_hour: int = 3
    disable_rate_limit: bool = False
    cors_origins: list[str] = None
    enable_metrics: bool = True
    static_dir: str = "src/static"
    images_dir: str = "src/static/images/products"

    def __post_init__(self):
        # Handle default for mutable list
        if self.cors_origins is None:
            object.__setattr__(self, "cors_origins", ["*"])


def load_settings() -> Settings:
    """Load fresh Settings from current process environment variables."""
    # Parse CORS origins
    cors_origins_env = os.getenv("CORS_ORIGINS")
    if cors_origins_env:
        cors_origins = [o.strip() for o in cors_origins_env.split(",") if o.strip()]
    else:
        cors_origins = ["*"]
    
    return Settings(
        app_name=(os.getenv("APP_NAME") or "NovaShop").strip() or "NovaShop",
        app_version=(os.getenv("APP_VERSION") or "2.0.0").strip() or "2.0.0",
        app_env=(os.getenv("APP_ENV") or "development").strip() or "development",
        log_level=_parse_log_level(os.getenv("LOG_LEVEL"), default="INFO"),
        host=(os.getenv("HOST") or "0.0.0.0").strip() or "0.0.0.0",
        port=_parse_port(os.getenv("PORT"), default=8000),
        db_path=(os.getenv("DB_PATH") or "/tmp/novashop.db").strip() or "/tmp/novashop.db",
        database_url=(os.getenv("DATABASE_URL") or os.getenv("DB_PATH") or "/tmp/novashop.db").strip() or "/tmp/novashop.db",
        tax_rate=float(os.getenv("TAX_RATE", "0.08")),
        rate_limit_orders_per_minute=int(os.getenv("RATE_LIMIT_ORDERS_PER_MIN", "10")),
        rate_limit_reviews_per_hour=int(os.getenv("RATE_LIMIT_REVIEWS_PER_HOUR", "3")),
        disable_rate_limit=os.getenv("DISABLE_RATE_LIMIT", "false").lower() in ("true", "1", "yes"),
        cors_origins=cors_origins,
        enable_metrics=os.getenv("ENABLE_METRICS", "true").lower() in ("true", "1", "yes"),
        static_dir=(os.getenv("STATIC_DIR") or "src/static").strip() or "src/static",
        images_dir=(os.getenv("IMAGES_DIR") or "src/static/images/products").strip() or "src/static/images/products",
    )


get_settings = load_settings
settings: Settings = load_settings()