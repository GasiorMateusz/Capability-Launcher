"""Unit, API, and integration tests for backend/app/runs.py."""

from __future__ import annotations

import asyncio
import ctypes
import io
import json
import os
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import runs
from app.capabilities import CapabilityRecord
from app.main import create_app
from app.schemas import BuildStatus, CapabilityDTO

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGES_DIR = REPO_ROOT / "test" / "packages"


def _make_record(
    cap_dir: Path,
    cap_id: str = "demo-cap",
    *,
    entrypoint: str = "main.py",
    interactive: bool = False,
    build_status: BuildStatus = "ready",
    parameters_schema: dict[str, Any] | None = None,
    uses_venv: bool = False,
    venv_dir: Path | None = None,
) -> CapabilityRecord:
    dto = CapabilityDTO(
        id=cap_id,
        title=f"Title {cap_id}",
        description="Test capability",
        author="qa",
        entrypoint=entrypoint,
        interactive=interactive,
        tags=["test"],
        version="1.0.0",
        build_status=build_status,
        build_error=None,
        parameters_schema=parameters_schema or {},
        updated_at=datetime.now(UTC),
    )
    return CapabilityRecord(
        dto=dto,
        capability_dir=cap_dir,
        entrypoint_path=cap_dir / entrypoint,
        uses_venv=uses_venv,
        venv_dir=venv_dir,
    )


def _extract_fixture(zip_name: str, dest_dir: Path) -> CapabilityRecord:
    zip_path = PACKAGES_DIR / zip_name
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(dest_dir)
    manifest = json.loads((dest_dir / "manifest.json").read_text(encoding="utf-8"))
    return _make_record(
        dest_dir,
        cap_id=str(manifest["id"]).lower(),
        entrypoint=str(manifest.get("entrypoint", "main.py")),
        interactive=bool(manifest.get("interactive", False)),
        parameters_schema=manifest.get("parameters_schema", {}),
    )


class _FakeProcess:
    def __init__(self, *, pid: int = 99999, returncode: int | None = 0, delay: float = 0.0) -> None:
        self.pid = pid
        self.returncode: int | None = None if delay > 0 else returncode
        self.stdin: asyncio.StreamWriter | None = None
        self._final_rc = returncode
        self._delay = delay
        self._release = asyncio.Event()
        if delay <= 0:
            self._release.set()

    async def wait(self) -> int:
        if self._delay > 0:
            with suppress(TimeoutError):
                await asyncio.wait_for(self._release.wait(), timeout=self._delay)
        if self.returncode is None:
            self.returncode = self._final_rc if self._final_rc is not None else 0
        return self.returncode

    def terminate(self) -> None:
        self.returncode = -15
        self._release.set()

    def kill(self) -> None:
        self.returncode = -9
        self._release.set()


@asynccontextmanager
async def _async_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        yield client


def test_startup_prunes_logs_and_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    stale_log = data_dir / "logs" / "stale.log"
    stale_run_file = data_dir / "runs" / "old_run" / "output" / "a.txt"
    stale_log.parent.mkdir(parents=True, exist_ok=True)
    stale_log.write_text("old log", encoding="utf-8")
    stale_run_file.parent.mkdir(parents=True, exist_ok=True)
    stale_run_file.write_text("old output", encoding="utf-8")

    monkeypatch.setenv("DATA_DIR", str(data_dir))
    with TestClient(create_app()) as client:
        response = client.get("/api/runs")

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert list((data_dir / "logs").iterdir()) == []
    assert list((data_dir / "runs").iterdir()) == []


def test_start_run_missing_and_non_ready_capability(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))

    building_record = _make_record(tmp_path / "cap1", "building-cap", build_status="building")
    missing_venv_record = _make_record(
        tmp_path / "cap2",
        "venv-cap",
        build_status="ready",
        uses_venv=True,
        venv_dir=tmp_path / "nonexistent_venv",
    )

    records = {"building-cap": building_record, "venv-cap": missing_venv_record}
    monkeypatch.setattr("app.runs.get_capability_record", lambda cid: records.get(cid.lower()))

    with TestClient(create_app()) as client:
        resp_404 = client.post("/api/capabilities/unknown/runs", data={"params": "{}"})
        resp_building = client.post("/api/capabilities/building-cap/runs", data={"params": "{}"})
        resp_missing_venv = client.post("/api/capabilities/venv-cap/runs", data={"params": "{}"})

    assert resp_404.status_code == 404
    assert resp_building.status_code == 409
    assert resp_missing_venv.status_code == 409


def test_parameter_validation_rules(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))

    schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "minLength": 2, "maxLength": 10},
            "count": {"type": "integer", "minimum": 1, "maximum": 5, "default": 2},
            "ratio": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 0.5},
            "tone": {"type": "string", "enum": ["fast", "slow"], "default": "fast"},
            "flag": {"type": "boolean", "default": False},
        },
        "required": ["name"],
    }
    record = _make_record(cap_dir, "param-cap", parameters_schema=schema)
    monkeypatch.setattr(
        "app.runs.get_capability_record", lambda cid: record if cid == "param-cap" else None
    )

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeProcess:
        return _FakeProcess(returncode=0)

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    with TestClient(create_app()) as client:
        # Invalid JSON
        r_bad_json = client.post("/api/capabilities/param-cap/runs", data={"params": "{bad"})
        assert r_bad_json.status_code == 422

        # Non-object JSON
        r_non_dict = client.post("/api/capabilities/param-cap/runs", data={"params": "[1, 2]"})
        assert r_non_dict.status_code == 422

        # Missing required field
        r_missing = client.post("/api/capabilities/param-cap/runs", data={"params": "{}"})
        assert r_missing.status_code == 422

        # minLength failure
        r_short = client.post(
            "/api/capabilities/param-cap/runs", data={"params": json.dumps({"name": "a"})}
        )
        assert r_short.status_code == 422

        # Range failure
        r_range = client.post(
            "/api/capabilities/param-cap/runs",
            data={"params": json.dumps({"name": "alice", "count": 9})},
        )
        assert r_range.status_code == 422

        # Boolean passed for integer must fail
        r_bool_int = client.post(
            "/api/capabilities/param-cap/runs",
            data={"params": json.dumps({"name": "alice", "count": True})},
        )
        assert r_bool_int.status_code == 422

        # Invalid enum
        r_enum = client.post(
            "/api/capabilities/param-cap/runs",
            data={"params": json.dumps({"name": "alice", "tone": "turbo"})},
        )
        assert r_enum.status_code == 422

        # Valid request with defaults
        r_ok = client.post(
            "/api/capabilities/param-cap/runs",
            data={"params": json.dumps({"name": "alice"})},
        )
        assert r_ok.status_code == 202
        job_id = r_ok.json()["job_id"]
        written_params = json.loads(
            (data_dir / "runs" / job_id / "params.json").read_text(encoding="utf-8")
        )
        assert written_params == {
            "name": "alice",
            "count": 2,
            "ratio": 0.5,
            "tone": "fast",
            "flag": False,
        }


def test_file_upload_validation_and_staging(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_UPLOAD_SIZE_MB", "1")

    schema = {
        "type": "object",
        "properties": {
            "input_file": {"type": "string", "format": "file"},
            "note": {"type": "string", "default": "ok"},
        },
        "required": ["input_file"],
    }
    record = _make_record(cap_dir, "file-cap", parameters_schema=schema)
    monkeypatch.setattr(
        "app.runs.get_capability_record", lambda cid: record if cid == "file-cap" else None
    )

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeProcess:
        return _FakeProcess(returncode=0)

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    with TestClient(create_app()) as client:
        # Missing required file
        r_missing = client.post("/api/capabilities/file-cap/runs", data={"params": "{}"})
        assert r_missing.status_code == 422

        # String value in params for file field
        r_str_in_params = client.post(
            "/api/capabilities/file-cap/runs",
            data={"params": json.dumps({"input_file": "evil.csv"})},
        )
        assert r_str_in_params.status_code == 422

        # Undeclared file upload field
        r_undeclared = client.post(
            "/api/capabilities/file-cap/runs",
            data={"params": "{}"},
            files=[
                ("input_file", ("a.csv", b"1,2\n", "text/csv")),
                ("extra_file", ("b.csv", b"3,4\n", "text/csv")),
            ],
        )
        assert r_undeclared.status_code == 422

        # Multiple files for same field
        r_multi = client.post(
            "/api/capabilities/file-cap/runs",
            data={"params": "{}"},
            files=[
                ("input_file", ("a.csv", b"1,2\n", "text/csv")),
                ("input_file", ("b.csv", b"3,4\n", "text/csv")),
            ],
        )
        assert r_multi.status_code == 422

        # Empty / dot sanitized basename
        r_dot = client.post(
            "/api/capabilities/file-cap/runs",
            data={"params": "{}"},
            files={"input_file": ("..", b"bad", "text/plain")},
        )
        assert r_dot.status_code == 422

        # Oversize file -> 413
        r_big = client.post(
            "/api/capabilities/file-cap/runs",
            data={"params": "{}"},
            files={"input_file": ("big.csv", b"x" * (1024 * 1024 + 10), "text/csv")},
        )
        assert r_big.status_code == 413

        # Traversal filename is sanitized to basename and staged safely
        r_ok = client.post(
            "/api/capabilities/file-cap/runs",
            data={"params": "{}"},
            files={"input_file": ("../../dirty.csv", b"a,b\n1,2\n", "text/csv")},
        )
        assert r_ok.status_code == 202
        job_id = r_ok.json()["job_id"]
        staged_file = data_dir / "runs" / job_id / "input" / "input_file" / "dirty.csv"
        assert staged_file.read_bytes() == b"a,b\n1,2\n"
        written_params = json.loads(
            (data_dir / "runs" / job_id / "params.json").read_text(encoding="utf-8")
        )
        assert written_params["input_file"] == "input/input_file/dirty.csv"
        assert written_params["note"] == "ok"


async def test_concurrency_limit_and_artifact_traversal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_CONCURRENT_EXECUTIONS", "1")
    monkeypatch.setenv("MAX_QUEUED_RUNS", "0")

    record = _make_record(cap_dir, "Slow-Cap")
    monkeypatch.setattr(
        "app.runs.get_capability_record", lambda cid: record if cid.lower() == "slow-cap" else None
    )

    fake_procs: list[_FakeProcess] = []

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeProcess:
        proc = _FakeProcess(pid=50000 + len(fake_procs), delay=5.0)
        fake_procs.append(proc)
        return proc

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    app = create_app()
    async with _async_client(app) as client:
        r_first = await client.post("/api/capabilities/Slow-Cap/runs", data={"params": "{}"})
        assert r_first.status_code == 202
        job_id = r_first.json()["job_id"]
        assert runs.has_active_runs("SLOW-CAP") is True

        r_second = await client.post("/api/capabilities/slow-cap/runs", data={"params": "{}"})
        assert r_second.status_code == 429

        r_list = await client.get("/api/runs")
        assert r_list.status_code == 200
        assert r_list.json()["active_count"] == 1
        assert r_list.json()["max_concurrent"] == 1
        assert r_list.json()["queued_count"] == 0
        assert r_list.json()["max_queued"] == 0

        # Artifact traversal checks
        r_trav_1 = await client.get(f"/api/runs/{job_id}/artifacts/%2e%2e/params.json")
        r_trav_2 = await client.get(f"/api/runs/{job_id}/artifacts/sub/%2e%2e/%2e%2e/params.json")
        r_missing_art = await client.get(f"/api/runs/{job_id}/artifacts/missing.txt")
        assert r_trav_1.status_code == 400
        assert r_trav_2.status_code == 400
        assert r_missing_art.status_code == 404

        # Release fake process cleanly
        fake_procs[0].terminate()


async def test_max_finished_runs_eviction_and_missing_routes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_FINISHED_RUNS", "2")

    record = _make_record(cap_dir, "evict-cap")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeProcess:
        return _FakeProcess(returncode=0)

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    app = create_app()
    async with _async_client(app) as client:
        job_ids: list[str] = []
        for _ in range(3):
            resp = await client.post("/api/capabilities/evict-cap/runs", data={"params": "{}"})
            assert resp.status_code == 202
            job_ids.append(resp.json()["job_id"])
            await asyncio.sleep(0.02)

        for _ in range(20):
            listed = await client.get("/api/runs")
            if listed.json()["active_count"] == 0:
                break
            await asyncio.sleep(0.02)

        listed_payload = (await client.get("/api/runs")).json()
        assert listed_payload["active_count"] == 0
        retained_ids = [item["job_id"] for item in listed_payload["items"]]
        assert len(retained_ids) == 2
        assert job_ids[0] not in retained_ids
        assert retained_ids == [job_ids[2], job_ids[1]]

        # Missing run 404s across endpoints
        assert (await client.get("/api/runs/does-not-exist")).status_code == 404
        assert (await client.delete("/api/runs/does-not-exist")).status_code == 404
        assert (
            await client.post("/api/runs/does-not-exist/stdin", json={"input": "hi"})
        ).status_code == 404
        assert (await client.get("/api/runs/does-not-exist/stream")).status_code == 404
        assert (await client.get("/api/runs/does-not-exist/log")).status_code == 404
        assert (await client.get("/api/runs/does-not-exist/artifacts")).status_code == 404
        assert (await client.get("/api/runs/does-not-exist/artifacts/a.txt")).status_code == 404


def test_stdin_guards_non_interactive_and_oversized_payload(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))

    non_interactive = _make_record(cap_dir, "plain-cap", interactive=False)
    interactive_cap = _make_record(cap_dir, "prompt-cap", interactive=True)
    records = {"plain-cap": non_interactive, "prompt-cap": interactive_cap}
    monkeypatch.setattr("app.runs.get_capability_record", lambda cid: records.get(cid.lower()))

    fake_procs: list[_FakeProcess] = []

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeProcess:
        proc = _FakeProcess(pid=62000 + len(fake_procs), delay=5.0)
        fake_procs.append(proc)
        return proc

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    with TestClient(create_app()) as client:
        plain_run = client.post("/api/capabilities/plain-cap/runs", data={"params": "{}"})
        assert plain_run.status_code == 202
        plain_id = plain_run.json()["job_id"]
        assert plain_run.json()["interactive"] is False

        r_non_interactive = client.post(f"/api/runs/{plain_id}/stdin", json={"input": "hello"})
        assert r_non_interactive.status_code == 409

        prompt_run = client.post("/api/capabilities/prompt-cap/runs", data={"params": "{}"})
        assert prompt_run.status_code == 202
        prompt_id = prompt_run.json()["job_id"]
        assert prompt_run.json()["interactive"] is True

        r_too_big = client.post(
            f"/api/runs/{prompt_id}/stdin",
            json={"input": "x" * 65537},
        )
        assert r_too_big.status_code == 422

        for proc in fake_procs:
            proc.terminate()


@pytest.mark.integration
async def test_integration_interactive_greeter_defaults_and_stdin_devnull(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    extracted = _extract_fixture("interactive-greeter.zip", data_dir / "capabilities" / "greeter")
    record = CapabilityRecord(
        dto=extracted.dto.model_copy(update={"interactive": False}),
        capability_dir=extracted.capability_dir,
        entrypoint_path=extracted.entrypoint_path,
        uses_venv=extracted.uses_venv,
        venv_dir=extracted.venv_dir,
    )
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post(
            "/api/capabilities/interactive-greeter/runs",
            data={"params": json.dumps({"interactive": True})},
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]
        assert resp.json()["interactive"] is False

        final_run: dict[str, Any] = {}
        for _ in range(100):
            status_resp = await client.get(f"/api/runs/{job_id}")
            final_run = status_resp.json()
            if final_run["status"] != "running":
                break
            await asyncio.sleep(0.05)

        assert final_run["status"] == "completed"
        assert final_run["exit_code"] == 0
        assert runs.has_active_runs("interactive-greeter") is False

        artifacts_resp = await client.get(f"/api/runs/{job_id}/artifacts")
        assert artifacts_resp.status_code == 200
        artifact_paths = [item["path"] for item in artifacts_resp.json()]
        assert "result.json" in artifact_paths
        assert "summary.txt" in artifact_paths

        result_resp = await client.get(f"/api/runs/{job_id}/artifacts/result.json")
        assert result_resp.status_code == 200
        result_data = result_resp.json()
        assert result_data["params"]["name"] == "World"
        assert result_data["stdin_reply"] is None


@pytest.mark.integration
async def test_integration_interactive_greeter_stdin_and_prompt_flush(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    record = _extract_fixture("interactive-greeter.zip", data_dir / "capabilities" / "greeter")
    assert record.dto.interactive is True
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post(
            "/api/capabilities/interactive-greeter/runs",
            data={"params": json.dumps({"name": "Alice", "interactive": True})},
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]
        assert resp.json()["interactive"] is True

        managed = runs._active_runs[job_id]
        data_lines: list[str] = []
        exit_events: list[dict[str, Any]] = []
        stdin_sent = False

        async for raw_event in runs._stream_log_events(managed):
            current_event = "message"
            for line in raw_event.splitlines():
                if line.startswith("event: "):
                    current_event = line.removeprefix("event: ").strip()
                elif line.startswith("data: "):
                    payload = line.removeprefix("data: ")
                    if current_event == "exit":
                        exit_events.append(json.loads(payload))
                    else:
                        data_lines.append(payload)
                        if not stdin_sent and "Enter confirmation note (stdin):" in payload:
                            stdin_resp = await client.post(
                                f"/api/runs/{job_id}/stdin",
                                json={"input": "confirmed from test", "eof": False},
                            )
                            assert stdin_resp.status_code == 204
                            stdin_sent = True

        assert stdin_sent is True
        joined = "\n".join(data_lines)
        assert "[stdin-received] confirmed from test" in joined
        assert len(exit_events) == 1
        assert exit_events[0]["status"] == "completed"

        result_resp = await client.get(f"/api/runs/{job_id}/artifacts/result.json")
        assert result_resp.status_code == 200
        assert result_resp.json()["stdin_reply"] == "confirmed from test"

        after_finish = await client.post(f"/api/runs/{job_id}/stdin", json={"input": "late"})
        assert after_finish.status_code == 409


@pytest.mark.integration
async def test_integration_interactive_greeter_explicit_eof_and_kill_blocked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    record = _extract_fixture("interactive-greeter.zip", data_dir / "capabilities" / "greeter")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post(
            "/api/capabilities/interactive-greeter/runs",
            data={"params": json.dumps({"interactive": True})},
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        # Wait for subprocess to write prompt and block on input()
        log_file = data_dir / "logs" / f"{job_id}.log"
        for _ in range(60):
            if log_file.is_file() and "Enter confirmation note (stdin):" in log_file.read_text(
                encoding="utf-8", errors="replace"
            ):
                break
            await asyncio.sleep(0.05)

        eof_resp = await client.post(
            f"/api/runs/{job_id}/stdin",
            json={"input": "", "eof": True},
        )
        assert eof_resp.status_code == 204

        for _ in range(80):
            run_data = (await client.get(f"/api/runs/{job_id}")).json()
            if run_data["status"] != "running":
                break
            await asyncio.sleep(0.05)

        assert run_data["status"] == "completed"
        result_data = (await client.get(f"/api/runs/{job_id}/artifacts/result.json")).json()
        assert result_data["stdin_reply"] is None
        assert "[stdin-eof]" in (await client.get(f"/api/runs/{job_id}/log")).text

        # Now start another interactive run blocked on input() and kill it in < 1s
        resp2 = await client.post(
            "/api/capabilities/interactive-greeter/runs",
            data={"params": json.dumps({"interactive": True})},
        )
        assert resp2.status_code == 202
        job_id2 = resp2.json()["job_id"]
        log_file2 = data_dir / "logs" / f"{job_id2}.log"
        for _ in range(60):
            if log_file2.is_file() and "Enter confirmation note (stdin):" in log_file2.read_text(
                encoding="utf-8", errors="replace"
            ):
                break
            await asyncio.sleep(0.05)

        loop = asyncio.get_running_loop()
        started_kill = loop.time()
        kill_resp = await client.delete(f"/api/runs/{job_id2}")
        kill_elapsed = loop.time() - started_kill
        assert kill_resp.status_code == 204
        assert kill_elapsed < 1.0
        assert (await client.get(f"/api/runs/{job_id2}")).json()["status"] == "killed"
        killed_stdin = await client.post(f"/api/runs/{job_id2}/stdin", json={"input": "x"})
        assert killed_stdin.status_code == 409


@pytest.mark.integration
async def test_integration_artifact_edge_cases_multi_stdin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    record = _extract_fixture("artifact-edge-cases.zip", data_dir / "capabilities" / "artifacts")
    assert record.dto.interactive is True
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post(
            "/api/capabilities/artifact-edge-cases/runs",
            data={"params": json.dumps({"malformed_result_json": False, "stdin_prompts": 2})},
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        managed = runs._active_runs[job_id]
        prompts_answered = 0
        exit_events: list[dict[str, Any]] = []
        async for raw_event in runs._stream_log_events(managed):
            current_event = "message"
            for line in raw_event.splitlines():
                if line.startswith("event: "):
                    current_event = line.removeprefix("event: ").strip()
                elif line.startswith("data: "):
                    payload = line.removeprefix("data: ")
                    if current_event == "exit":
                        exit_events.append(json.loads(payload))
                    elif prompts_answered == 0 and "Prompt 1/2:" in payload:
                        r1 = await client.post(
                            f"/api/runs/{job_id}/stdin",
                            json={"input": "first-line", "eof": False},
                        )
                        assert r1.status_code == 204
                        prompts_answered = 1
                    elif prompts_answered == 1 and "Prompt 2/2:" in payload:
                        r2 = await client.post(
                            f"/api/runs/{job_id}/stdin",
                            json={"input": "second-line", "eof": False},
                        )
                        assert r2.status_code == 204
                        prompts_answered = 2

        assert prompts_answered == 2
        assert len(exit_events) == 1
        assert exit_events[0]["status"] == "completed"

        result_data = (await client.get(f"/api/runs/{job_id}/artifacts/result.json")).json()
        assert result_data["stdin_responses"] == ["first-line", "second-line"]


@pytest.mark.integration
async def test_integration_artifact_edge_cases_nested_and_binary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    record = _extract_fixture("artifact-edge-cases.zip", data_dir / "capabilities" / "artifacts")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post(
            "/api/capabilities/artifact-edge-cases/runs",
            data={"params": json.dumps({"malformed_result_json": False})},
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        for _ in range(100):
            run_data = (await client.get(f"/api/runs/{job_id}")).json()
            if run_data["status"] != "running":
                break
            await asyncio.sleep(0.05)

        assert run_data["status"] == "completed"

        artifacts = (await client.get(f"/api/runs/{job_id}/artifacts")).json()
        assert [item["path"] for item in artifacts] == [
            "binary_blob.bin",
            "reports/nested_summary.txt",
            "result.json",
        ]

        bin_resp = await client.get(f"/api/runs/{job_id}/artifacts/binary_blob.bin")
        assert bin_resp.status_code == 200
        assert bin_resp.content == b"\x00\x01\x02CAPABILITY_BIN\xff\xfe"

        nested_resp = await client.get(f"/api/runs/{job_id}/artifacts/reports/nested_summary.txt")
        assert nested_resp.status_code == 200
        nested_json = json.loads(nested_resp.text)
        assert nested_json["params"]["labels"] == ["alpha", "beta"]


@pytest.mark.integration
async def test_integration_stream_countdown_sse_and_log_download(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    record = _extract_fixture("stream-countdown.zip", data_dir / "capabilities" / "countdown")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post(
            "/api/capabilities/stream-countdown/runs",
            data={
                "params": json.dumps(
                    {
                        "steps": 3,
                        "delay_seconds": 0.05,
                        "emit_stderr": True,
                        "exit_code": 0,
                    }
                )
            },
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        data_lines: list[str] = []
        exit_events: list[dict[str, Any]] = []
        async with client.stream("GET", f"/api/runs/{job_id}/stream") as stream_resp:
            assert stream_resp.status_code == 200
            assert stream_resp.headers["content-type"].startswith("text/event-stream")
            assert stream_resp.headers["cache-control"] == "no-cache"

            current_event = "message"
            async for line in stream_resp.aiter_lines():
                if line.startswith("event: "):
                    current_event = line.removeprefix("event: ").strip()
                elif line.startswith("data: "):
                    payload = line.removeprefix("data: ")
                    if current_event == "exit":
                        exit_events.append(json.loads(payload))
                    else:
                        data_lines.append(payload)
                elif line == "":
                    current_event = "message"

        joined = "\n".join(data_lines)
        assert "[stdout] tick 1/3" in joined
        assert "[stderr] checkpoint at step 2" in joined
        assert "[exit] Finishing with code 0" in joined
        assert len(exit_events) == 1
        assert exit_events[0]["status"] == "completed"
        assert exit_events[0]["exit_code"] == 0

        log_inline = await client.get(f"/api/runs/{job_id}/log")
        assert log_inline.status_code == 200
        assert "[stdout] tick 3/3" in log_inline.text

        log_dl = await client.get(f"/api/runs/{job_id}/log?download=true")
        assert log_dl.status_code == 200
        assert f'filename="{job_id}.log"' in log_dl.headers.get("content-disposition", "")


def _is_pid_alive(pid: int) -> bool:
    if os.name == "nt":
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return False
        kernel32 = windll.kernel32
        process_query_limited = 0x1000
        synchronize = 0x00100000
        wait_timeout = 0x00000102
        handle = kernel32.OpenProcess(process_query_limited | synchronize, False, pid)
        if not handle:
            return False
        try:
            return int(kernel32.WaitForSingleObject(handle, 0)) == wait_timeout
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_file_field_traversal_rejected_without_leaking_dirs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))

    schema = {
        "type": "object",
        "properties": {
            "../../../escaped_outside_runs": {"type": "string", "format": "file"},
        },
        "required": ["../../../escaped_outside_runs"],
    }
    record = _make_record(cap_dir, "evil-escape", parameters_schema=schema)
    monkeypatch.setattr(
        "app.runs.get_capability_record", lambda cid: record if cid == "evil-escape" else None
    )

    with TestClient(create_app()) as client:
        resp = client.post(
            "/api/capabilities/evil-escape/runs",
            data={"params": "{}"},
            files={"../../../escaped_outside_runs": ("payload.txt", b"hello", "text/plain")},
        )

    assert resp.status_code == 422
    assert not (data_dir / "escaped_outside_runs").exists()
    assert list((data_dir / "runs").iterdir()) == []
    assert list((data_dir / "logs").iterdir()) == []


def test_reserved_param_names_and_invalid_regex_pattern_return_422(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))

    bad_records = {
        "underscore-cap": _make_record(
            cap_dir,
            "underscore-cap",
            parameters_schema={
                "type": "object",
                "properties": {"_secret": {"type": "string"}},
            },
        ),
        "model-prefix-cap": _make_record(
            cap_dir,
            "model-prefix-cap",
            parameters_schema={
                "type": "object",
                "properties": {"model_dump": {"type": "string"}},
            },
        ),
        "bad-regex-cap": _make_record(
            cap_dir,
            "bad-regex-cap",
            parameters_schema={
                "type": "object",
                "properties": {"code": {"type": "string", "pattern": "[unclosed"}},
            },
        ),
    }
    monkeypatch.setattr("app.runs.get_capability_record", lambda cid: bad_records.get(cid.lower()))

    with TestClient(create_app()) as client:
        for cap_id in bad_records:
            resp = client.post(f"/api/capabilities/{cap_id}/runs", data={"params": "{}"})
            assert resp.status_code == 422

    assert list((data_dir / "runs").iterdir()) == []
    assert list((data_dir / "logs").iterdir()) == []


async def test_concurrent_start_run_respects_max_concurrent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_CONCURRENT_EXECUTIONS", "1")
    monkeypatch.setenv("MAX_QUEUED_RUNS", "0")

    record = _make_record(cap_dir, "race-cap")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    fake_procs: list[_FakeProcess] = []

    async def _slow_spawn(*_args: object, **_kwargs: object) -> _FakeProcess:
        await asyncio.sleep(0.05)
        proc = _FakeProcess(pid=61000 + len(fake_procs), delay=5.0)
        fake_procs.append(proc)
        return proc

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _slow_spawn)

    app = create_app()
    async with _async_client(app) as client:
        r1, r2 = await asyncio.gather(
            client.post("/api/capabilities/race-cap/runs", data={"params": "{}"}),
            client.post("/api/capabilities/race-cap/runs", data={"params": "{}"}),
        )
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [202, 429]
        assert len(list((data_dir / "runs").iterdir())) == 1
        assert len(list((data_dir / "logs").iterdir())) == 1
        for proc in fake_procs:
            proc.terminate()


@pytest.mark.integration
async def test_integration_process_tree_kill_and_conflict(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    record = _extract_fixture("process-tree-probe.zip", data_dir / "capabilities" / "probe")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post(
            "/api/capabilities/process-tree-probe/runs",
            data={
                "params": json.dumps(
                    {
                        "mode": "sleep",
                        "child_count": 2,
                        "duration_seconds": 30.0,
                        "ignore_sigterm": True,
                    }
                )
            },
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]
        assert runs.has_active_runs("process-tree-probe") is True

        probe_state_file = data_dir / "runs" / job_id / "output" / "probe_state.json"
        probe_state: dict[str, Any] = {}
        for _ in range(60):
            if probe_state_file.is_file() and probe_state_file.stat().st_size > 0:
                try:
                    probe_state = json.loads(probe_state_file.read_text(encoding="utf-8"))
                    if "parent_pid" in probe_state and "child_pids" in probe_state:
                        break
                except json.JSONDecodeError:
                    pass
            await asyncio.sleep(0.05)
        assert probe_state_file.is_file()
        assert len(probe_state["child_pids"]) == 2

        loop = asyncio.get_running_loop()
        started_kill = loop.time()
        del_resp = await client.delete(f"/api/runs/{job_id}")
        kill_elapsed = loop.time() - started_kill

        assert del_resp.status_code == 204
        assert kill_elapsed < 1.0

        run_info = (await client.get(f"/api/runs/{job_id}")).json()
        assert run_info["status"] == "killed"
        assert run_info["exit_code"] is None
        assert run_info["finished_at"] is not None
        assert runs.has_active_runs("process-tree-probe") is False

        second_del = await client.delete(f"/api/runs/{job_id}")
        assert second_del.status_code == 409

        # Give OS a tiny moment on POSIX to reap reparented children if needed
        for pid in [int(probe_state["parent_pid"]), *(int(p) for p in probe_state["child_pids"])]:
            for _ in range(10):
                if not _is_pid_alive(pid):
                    break
                await asyncio.sleep(0.05)
            assert _is_pid_alive(pid) is False


@pytest.mark.integration
async def test_integration_process_tree_timeout_kills_children(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("EXECUTION_TIMEOUT_SECONDS", "1")
    record = _extract_fixture("process-tree-probe.zip", data_dir / "capabilities" / "probe")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post(
            "/api/capabilities/process-tree-probe/runs",
            data={
                "params": json.dumps(
                    {
                        "mode": "sleep",
                        "child_count": 2,
                        "duration_seconds": 15.0,
                        "ignore_sigterm": True,
                    }
                )
            },
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        run_info: dict[str, Any] = {}
        for _ in range(80):
            run_info = (await client.get(f"/api/runs/{job_id}")).json()
            if run_info["status"] != "running":
                break
            await asyncio.sleep(0.1)

        assert run_info["status"] == "timed_out"
        assert run_info["exit_code"] is None

        probe_state_file = data_dir / "runs" / job_id / "output" / "probe_state.json"
        if probe_state_file.is_file():
            probe_state = json.loads(probe_state_file.read_text(encoding="utf-8"))
            all_pids = [
                int(probe_state["parent_pid"]),
                *(int(p) for p in probe_state["child_pids"]),
            ]
            for pid in all_pids:
                for _ in range(10):
                    if not _is_pid_alive(pid):
                        break
                    await asyncio.sleep(0.05)
                assert _is_pid_alive(pid) is False


@pytest.mark.integration
async def test_integration_execution_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("EXECUTION_TIMEOUT_SECONDS", "1")
    record = _extract_fixture("stream-countdown.zip", data_dir / "capabilities" / "countdown")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post(
            "/api/capabilities/stream-countdown/runs",
            data={"params": json.dumps({"steps": 20, "delay_seconds": 0.5})},
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        run_info: dict[str, Any] = {}
        for _ in range(80):
            run_info = (await client.get(f"/api/runs/{job_id}")).json()
            if run_info["status"] != "running":
                break
            await asyncio.sleep(0.1)

        assert run_info["status"] == "timed_out"
        assert run_info["exit_code"] is None
        log_resp = await client.get(f"/api/runs/{job_id}/log")
        assert "[run timed_out]" in log_resp.text


@pytest.mark.integration
async def test_integration_sanitized_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "env-probe"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text(
        "\n".join(
            [
                "import json, os",
                "from pathlib import Path",
                "Path('output').mkdir(exist_ok=True)",
                (
                    "Path('output/env.json').write_text("
                    "json.dumps(dict(os.environ)), encoding='utf-8')"
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("SUPER_SECRET_API_TOKEN", "top-secret-value-12345")
    record = _make_record(cap_dir, "env-probe")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    app = create_app()
    async with _async_client(app) as client:
        resp = await client.post("/api/capabilities/env-probe/runs", data={"params": "{}"})
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        for _ in range(60):
            run_info = (await client.get(f"/api/runs/{job_id}")).json()
            if run_info["status"] != "running":
                break
            await asyncio.sleep(0.05)

        assert run_info["status"] == "completed"
        env_resp = await client.get(f"/api/runs/{job_id}/artifacts/env.json")
        assert env_resp.status_code == 200
        child_env = env_resp.json()
        assert "SUPER_SECRET_API_TOKEN" not in child_env
        assert child_env["PYTHONUNBUFFERED"] == "1"
        assert Path(child_env["CAPABILITY_PARAMS_FILE"]).name == "params.json"


async def test_background_queue_fifo_and_capacity_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_CONCURRENT_EXECUTIONS", "1")
    monkeypatch.setenv("MAX_QUEUED_RUNS", "2")

    schema = {
        "type": "object",
        "properties": {"seq": {"type": "integer"}},
        "required": ["seq"],
    }
    record = _make_record(cap_dir, "queue-cap", parameters_schema=schema)
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    spawned_order: list[int] = []
    fake_procs: list[_FakeProcess] = []

    async def _fake_exec(*_args: object, **kwargs: object) -> _FakeProcess:
        cwd = Path(str(kwargs["cwd"]))
        params = json.loads((cwd / "params.json").read_text(encoding="utf-8"))
        spawned_order.append(int(params["seq"]))
        proc = _FakeProcess(pid=71000 + len(fake_procs), delay=5.0)
        fake_procs.append(proc)
        return proc

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    app = create_app()
    async with _async_client(app) as client:
        r1 = await client.post("/api/capabilities/queue-cap/runs", data={"params": '{"seq": 1}'})
        r2 = await client.post("/api/capabilities/queue-cap/runs", data={"params": '{"seq": 2}'})
        r3 = await client.post("/api/capabilities/queue-cap/runs", data={"params": '{"seq": 3}'})
        r4 = await client.post("/api/capabilities/queue-cap/runs", data={"params": '{"seq": 4}'})

        assert r1.status_code == 202
        assert r1.json()["status"] == "running"
        assert r1.json()["started_at"] is not None

        assert r2.status_code == 202
        assert r2.json()["status"] == "queued"
        assert r2.json()["queued_at"] is not None
        assert r2.json()["started_at"] is None

        assert r3.status_code == 202
        assert r3.json()["status"] == "queued"
        assert r3.json()["queued_at"] is not None
        assert r3.json()["started_at"] is None

        assert r4.status_code == 429
        assert spawned_order == [1]

        listed = (await client.get("/api/runs")).json()
        assert listed["active_count"] == 1
        assert listed["max_concurrent"] == 1
        assert listed["queued_count"] == 2
        assert listed["max_queued"] == 2

        # Finish run 1 -> run 2 starts automatically
        fake_procs[0].terminate()
        for _ in range(40):
            if len(spawned_order) == 2:
                break
            await asyncio.sleep(0.02)
        assert spawned_order == [1, 2]

        run2_state = (await client.get(f"/api/runs/{r2.json()['job_id']}")).json()
        assert run2_state["status"] == "running"
        assert run2_state["started_at"] is not None

        # Finish run 2 -> run 3 starts automatically
        fake_procs[1].terminate()
        for _ in range(40):
            if len(spawned_order) == 3:
                break
            await asyncio.sleep(0.02)
        assert spawned_order == [1, 2, 3]

        fake_procs[2].terminate()
        for _ in range(40):
            run3_state = (await client.get(f"/api/runs/{r3.json()['job_id']}")).json()
            if run3_state["status"] != "running":
                break
            await asyncio.sleep(0.02)

        final_list = (await client.get("/api/runs")).json()
        assert final_list["active_count"] == 0
        assert final_list["queued_count"] == 0


async def test_cancel_queued_run_and_sse_exit_event(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_CONCURRENT_EXECUTIONS", "1")
    monkeypatch.setenv("MAX_QUEUED_RUNS", "2")

    record = _make_record(cap_dir, "cancel-queue-cap")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    fake_procs: list[_FakeProcess] = []

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeProcess:
        proc = _FakeProcess(pid=72000 + len(fake_procs), delay=5.0)
        fake_procs.append(proc)
        return proc

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    app = create_app()
    async with _async_client(app) as client:
        r1 = await client.post("/api/capabilities/cancel-queue-cap/runs", data={"params": "{}"})
        r2 = await client.post("/api/capabilities/cancel-queue-cap/runs", data={"params": "{}"})
        assert r1.status_code == 202
        assert r2.status_code == 202
        queued_job_id = r2.json()["job_id"]
        assert r2.json()["status"] == "queued"
        assert len(fake_procs) == 1

        received_chunks: list[str] = []

        async def _consume_sse() -> None:
            async with client.stream("GET", f"/api/runs/{queued_job_id}/stream") as sse_resp:
                assert sse_resp.status_code == 200
                async for line in sse_resp.aiter_lines():
                    received_chunks.append(line)

        sse_task = asyncio.create_task(_consume_sse())
        await asyncio.sleep(0.1)

        del_resp = await client.delete(f"/api/runs/{queued_job_id}")
        assert del_resp.status_code == 204
        assert len(fake_procs) == 1

        await asyncio.wait_for(sse_task, timeout=2.0)
        joined = "\n".join(received_chunks)
        assert "event: exit" in joined
        assert '"status":"killed"' in joined

        run2_after = (await client.get(f"/api/runs/{queued_job_id}")).json()
        assert run2_after["status"] == "killed"
        assert run2_after["started_at"] is None
        assert run2_after["finished_at"] is not None
        assert runs.has_active_runs("cancel-queue-cap") is True

        # Clean up active run 1 -> cancelled run 2 must not be spawned
        fake_procs[0].terminate()
        await asyncio.sleep(0.05)
        assert len(fake_procs) == 1
        assert runs.has_active_runs("cancel-queue-cap") is False


async def test_sse_streams_from_queued_through_execution_to_exit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_CONCURRENT_EXECUTIONS", "1")
    monkeypatch.setenv("MAX_QUEUED_RUNS", "2")

    record = _make_record(cap_dir, "sse-queue-cap")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    fake_procs: list[_FakeProcess] = []

    async def _fake_exec(*_args: object, **kwargs: object) -> _FakeProcess:
        stdout_handle = kwargs.get("stdout")
        if len(fake_procs) == 1 and isinstance(stdout_handle, io.BufferedIOBase):
            stdout_handle.write(b"queued-run-output\n")
            stdout_handle.flush()
            proc = _FakeProcess(pid=73001, returncode=0, delay=0.05)
        else:
            proc = _FakeProcess(pid=73000, delay=5.0)
        fake_procs.append(proc)
        return proc

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    app = create_app()
    async with _async_client(app) as client:
        r1 = await client.post("/api/capabilities/sse-queue-cap/runs", data={"params": "{}"})
        r2 = await client.post("/api/capabilities/sse-queue-cap/runs", data={"params": "{}"})
        assert r1.status_code == 202
        assert r2.status_code == 202
        queued_job_id = r2.json()["job_id"]

        received_lines: list[str] = []

        async def _consume_sse() -> None:
            async with client.stream("GET", f"/api/runs/{queued_job_id}/stream") as sse_resp:
                assert sse_resp.status_code == 200
                async for line in sse_resp.aiter_lines():
                    received_lines.append(line)

        sse_task = asyncio.create_task(_consume_sse())
        await asyncio.sleep(0.1)

        # Finish active run 1 -> queued run 2 starts, writes output, and completes
        fake_procs[0].terminate()
        await asyncio.wait_for(sse_task, timeout=2.0)

        joined = "\n".join(received_lines)
        assert ": queued" in joined
        assert "data: queued-run-output" in joined
        assert "event: exit" in joined
        assert '"status":"completed"' in joined


async def test_execution_timeout_measured_from_started_at_not_queued_at(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_CONCURRENT_EXECUTIONS", "1")
    monkeypatch.setenv("MAX_QUEUED_RUNS", "2")
    monkeypatch.setenv("EXECUTION_TIMEOUT_SECONDS", "1")

    record = _make_record(cap_dir, "timeout-scope-cap")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    fake_procs: list[_FakeProcess] = []

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeProcess:
        delay = 5.0 if len(fake_procs) == 0 else 0.25
        proc = _FakeProcess(pid=74000 + len(fake_procs), returncode=0, delay=delay)
        fake_procs.append(proc)
        return proc

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    app = create_app()
    async with _async_client(app) as client:
        r1 = await client.post("/api/capabilities/timeout-scope-cap/runs", data={"params": "{}"})
        r2 = await client.post("/api/capabilities/timeout-scope-cap/runs", data={"params": "{}"})
        assert r1.status_code == 202
        assert r2.status_code == 202
        job2_id = r2.json()["job_id"]

        # Wait for run 1 to time out after ~1s; run 2 then starts (>1s after its queued_at)
        # and runs for 0.25s, completing cleanly instead of timing out from queued_at.
        run2_info: dict[str, Any] = {}
        for _ in range(60):
            run2_info = (await client.get(f"/api/runs/{job2_id}")).json()
            if run2_info["status"] not in {"queued", "running"}:
                break
            await asyncio.sleep(0.05)

        assert run2_info["status"] == "completed"
        queued_dt = datetime.fromisoformat(run2_info["queued_at"])
        started_dt = datetime.fromisoformat(run2_info["started_at"])
        assert (started_dt - queued_dt).total_seconds() >= 0.8


async def test_shutdown_cancels_queued_runs_without_spawning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    cap_dir = tmp_path / "cap"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (cap_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_CONCURRENT_EXECUTIONS", "1")
    monkeypatch.setenv("MAX_QUEUED_RUNS", "2")

    record = _make_record(cap_dir, "shutdown-queue-cap")
    monkeypatch.setattr("app.runs.get_capability_record", lambda _cid: record)

    spawned_caps: list[_FakeProcess] = []

    async def _fake_exec(*args: object, **_kwargs: object) -> _FakeProcess:
        if args and Path(str(args[0])).stem.lower() == "taskkill":
            return _FakeProcess(pid=79999, returncode=0)
        proc = _FakeProcess(pid=75000 + len(spawned_caps), delay=5.0)
        spawned_caps.append(proc)
        return proc

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    app = create_app()
    async with _async_client(app) as client:
        r1 = await client.post("/api/capabilities/shutdown-queue-cap/runs", data={"params": "{}"})
        r2 = await client.post("/api/capabilities/shutdown-queue-cap/runs", data={"params": "{}"})
        assert r1.status_code == 202
        assert r2.status_code == 202
        assert r2.json()["status"] == "queued"
        queued_job_id = r2.json()["job_id"]

    # Lifespan exited -> shutdown ran -> queued job never spawned and marked killed
    assert len(spawned_caps) == 1
    queued_managed = runs._get_finished_run(queued_job_id)
    assert queued_managed is not None
    assert queued_managed.entity.status == "killed"
    assert queued_managed.entity.started_at is None
    assert queued_managed.entity.finished_at is not None
