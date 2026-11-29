"""Tests for health endpoint and dynamic configuration."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app


def test_get_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "DATA_DIR",
        "MAX_CONCURRENT_EXECUTIONS",
        "MAX_QUEUED_RUNS",
        "EXECUTION_TIMEOUT_SECONDS",
        "BUILD_TIMEOUT_SECONDS",
        "MAX_UPLOAD_SIZE_MB",
        "MAX_FINISHED_RUNS",
        "LOG_LEVEL",
        "CORS_ORIGINS",
        "HOST",
        "PORT",
        "SEED_TEST_EXAMPLES",
    ):
        monkeypatch.delenv(var, raising=False)

    settings = get_settings()

    assert settings.data_dir == Path("/data")
    assert settings.max_concurrent_executions == 5
    assert settings.max_queued_runs == 50
    assert settings.execution_timeout_seconds == 1800
    assert settings.build_timeout_seconds == 300
    assert settings.max_upload_size_mb == 50
    assert settings.max_finished_runs == 500
    assert settings.log_level == "INFO"
    assert settings.cors_origins == []
    assert settings.host == "0.0.0.0"  # noqa: S104
    assert settings.port == 8000
    assert settings.seed_test_examples is True


def test_get_settings_overrides(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MAX_CONCURRENT_EXECUTIONS", "8")
    monkeypatch.setenv("MAX_QUEUED_RUNS", "12")
    monkeypatch.setenv("EXECUTION_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("BUILD_TIMEOUT_SECONDS", "120")
    monkeypatch.setenv("MAX_UPLOAD_SIZE_MB", "10")
    monkeypatch.setenv("MAX_FINISHED_RUNS", "50")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173, http://127.0.0.1:5173 ")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "9000")
    monkeypatch.setenv("SEED_TEST_EXAMPLES", "false")

    settings = get_settings()

    assert settings.data_dir == tmp_path
    assert settings.max_concurrent_executions == 8
    assert settings.max_queued_runs == 12
    assert settings.execution_timeout_seconds == 60
    assert settings.build_timeout_seconds == 120
    assert settings.max_upload_size_mb == 10
    assert settings.max_finished_runs == 50
    assert settings.log_level == "DEBUG"
    assert settings.cors_origins == ["http://localhost:5173", "http://127.0.0.1:5173"]
    assert settings.host == "127.0.0.1"
    assert settings.port == 9000
    assert settings.seed_test_examples is False


def test_health_endpoint_ok(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))

    with TestClient(create_app()) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert data_dir.is_dir()


def test_health_endpoint_unwritable_data_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    blocking_file = tmp_path / "not_a_directory"
    blocking_file.write_text("occupied", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(blocking_file))

    with TestClient(create_app()) as client:
        response = client.get("/api/health")

    assert response.status_code == 503
    assert "DATA_DIR" in response.json()["detail"]


def test_openapi_documents_error_sse_and_multipart_schemas(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    with TestClient(create_app()) as client:
        resp = client.get("/openapi.json")

    assert resp.status_code == 200
    spec = resp.json()
    schemas = spec["components"]["schemas"]
    assert "ErrorResponse" in schemas
    assert "RunExitEventDTO" in schemas

    start_run_op = spec["paths"]["/api/capabilities/{capability_id}/runs"]["post"]
    multipart_schema = start_run_op["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert "params" in multipart_schema["properties"]
    assert start_run_op["responses"]["429"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorResponse"
    }

    stream_op = spec["paths"]["/api/runs/{job_id}/stream"]["get"]
    stream_schema = stream_op["responses"]["200"]["content"]["text/event-stream"]["schema"]
    assert {"$ref": "#/components/schemas/RunExitEventDTO"} in stream_schema["oneOf"]
