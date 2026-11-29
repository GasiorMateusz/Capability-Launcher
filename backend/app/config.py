"""Environment-backed runtime configuration for Capability Launcher."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    """Application settings resolved dynamically from environment variables."""

    data_dir: Path
    max_concurrent_executions: int
    max_queued_runs: int
    execution_timeout_seconds: int
    build_timeout_seconds: int
    max_upload_size_mb: int
    max_finished_runs: int
    log_level: str
    cors_origins: list[str]
    host: str
    port: int
    seed_test_examples: bool


def _get_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def _get_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def get_settings() -> Settings:
    """Read current settings from ``os.environ`` with spec defaults."""
    raw_data_dir = os.environ.get("DATA_DIR", "/data").strip() or "/data"
    raw_log_level = os.environ.get("LOG_LEVEL", "INFO").strip() or "INFO"
    raw_cors = os.environ.get("CORS_ORIGINS", "")
    cors_origins = [origin.strip() for origin in raw_cors.split(",") if origin.strip()]
    default_host = "0.0.0.0"  # noqa: S104  # nosec B104
    raw_host = os.environ.get("HOST", default_host).strip() or default_host

    return Settings(
        data_dir=Path(raw_data_dir),
        max_concurrent_executions=_get_int("MAX_CONCURRENT_EXECUTIONS", 5),
        max_queued_runs=max(0, _get_int("MAX_QUEUED_RUNS", 50)),
        execution_timeout_seconds=_get_int("EXECUTION_TIMEOUT_SECONDS", 1800),
        build_timeout_seconds=_get_int("BUILD_TIMEOUT_SECONDS", 300),
        max_upload_size_mb=_get_int("MAX_UPLOAD_SIZE_MB", 50),
        max_finished_runs=_get_int("MAX_FINISHED_RUNS", 500),
        log_level=raw_log_level.upper(),
        cors_origins=cors_origins,
        host=raw_host,
        port=_get_int("PORT", 8000),
        seed_test_examples=_get_bool("SEED_TEST_EXAMPLES", True),
    )
