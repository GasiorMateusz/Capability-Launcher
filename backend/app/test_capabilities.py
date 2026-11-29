"""Unit, API, and integration tests for capability catalog, validation, and builds."""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import subprocess  # nosec B404
import time
import zipfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import IO, Literal

import httpx
import pytest
from fastapi.testclient import TestClient

from app import capabilities
from app.capabilities import get_capability_record, set_active_runs_checker
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TEST_PACKAGES_DIR = REPO_ROOT / "test" / "packages"
INVALID_PACKAGES_DIR = REPO_ROOT / "test" / "invalid_packages"


def _make_zip_bytes(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _snapshot_tree(root: Path) -> set[str]:
    if not root.exists():
        return set()
    return {path.relative_to(root).as_posix() for path in root.rglob("*")}


def _poll_until_settled(
    client: TestClient,
    capability_id: str,
    timeout_seconds: float = 90.0,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        resp = client.get(f"/api/capabilities/{capability_id}")
        assert resp.status_code == 200
        payload: dict[str, object] = resp.json()
        if payload["build_status"] != "building":
            return payload
        time.sleep(0.25)
    raise AssertionError(f"Capability '{capability_id}' did not finish building within timeout.")


@pytest.fixture
def isolated_client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[tuple[TestClient, Path]]:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_UPLOAD_SIZE_MB", "50")
    monkeypatch.setenv("BUILD_TIMEOUT_SECONDS", "120")
    with TestClient(create_app()) as client:
        yield client, data_dir


def test_startup_seeding_and_export(isolated_client: tuple[TestClient, Path]) -> None:
    client, data_dir = isolated_client

    resp = client.get("/api/capabilities")
    assert resp.status_code == 200
    items = resp.json()
    ids = {item["id"] for item in items}
    assert {"hello-world", "text-stats"}.issubset(ids)

    for cap_id in ("hello-world", "text-stats"):
        item = client.get(f"/api/capabilities/{cap_id}").json()
        assert item["build_status"] == "ready"
        assert item["build_error"] is None
        assert (data_dir / "capabilities" / cap_id / "manifest.json").is_file()
        assert (data_dir / "capabilities" / cap_id / "package.zip").is_file()

        export_resp = client.get(f"/api/capabilities/{cap_id}/export")
        assert export_resp.status_code == 200
        assert export_resp.headers["content-type"] == "application/zip"
        assert f'filename="{cap_id}.zip"' in export_resp.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(export_resp.content), "r") as zf:
            assert "manifest.json" in zf.namelist()
            assert "main.py" in zf.namelist()


def test_startup_seeding_includes_test_packages_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("SEED_TEST_EXAMPLES", "true")

    built_caps: list[str] = []

    async def fake_build_venv(
        cap_id: str,
        _venv_dir: Path,
        _req_path: Path,
        _timeout_seconds: int,
    ) -> None:
        built_caps.append(cap_id)
        capabilities._update_build_state(cap_id, "ready", None)

    monkeypatch.setattr(capabilities, "_build_venv", fake_build_venv)

    with TestClient(create_app()) as client:
        resp = client.get("/api/capabilities")
        assert resp.status_code == 200
        by_id = {item["id"]: item for item in resp.json()}

    expected_stdlib = {
        "hello-world",
        "text-stats",
        "interactive-greeter",
        "stream-countdown",
        "ring-buffer-stress",
        "process-tree-probe",
        "artifact-edge-cases",
        "nested-assets-probe",
        "snapshot-probe",
    }
    expected_venv = {"csv-cleaner", "dep-conflict-v1", "dep-conflict-v2"}
    assert set(by_id) == expected_stdlib | expected_venv
    assert by_id["snapshot-probe"]["version"] == "1.0.0"
    assert by_id["nested-assets-probe"]["entrypoint"] == "src/run.py"
    assert (data_dir / "capabilities" / "nested-assets-probe" / "assets" / "template.txt").is_file()
    assert set(built_caps) == expected_venv
    for cap_id in expected_stdlib | expected_venv:
        assert by_id[cap_id]["build_status"] == "ready"


def test_startup_catalog_scan_requirements_and_resets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    data_a = tmp_path / "data_a"
    cap_ready_dir = data_a / "capabilities" / "custom-stdlib"
    cap_ready_dir.mkdir(parents=True)
    (cap_ready_dir / "manifest.json").write_text(
        json.dumps(
            {
                "id": "Custom-Stdlib",
                "title": "Custom Stdlib",
                "version": "1.0.0",
                "entrypoint": "main.py",
                "tags": ["  alpha ", "", "beta", "alpha"],
            }
        ),
        encoding="utf-8",
    )
    (cap_ready_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (cap_ready_dir / "requirements.txt").write_text("# comment only\n\n", encoding="utf-8")

    cap_missing_venv_dir = data_a / "capabilities" / "needs-venv"
    cap_missing_venv_dir.mkdir(parents=True)
    (cap_missing_venv_dir / "manifest.json").write_text(
        json.dumps(
            {
                "id": "needs-venv",
                "title": "Needs Venv",
                "version": "1.0.0",
                "entrypoint": "main.py",
            }
        ),
        encoding="utf-8",
    )
    (cap_missing_venv_dir / "main.py").write_text("print('deps')\n", encoding="utf-8")
    (cap_missing_venv_dir / "requirements.txt").write_text("tabulate>=0.9.0\n", encoding="utf-8")

    # Set deterministic mtimes so custom-stdlib sorts newer than needs-venv
    older_ts = 1_700_000_000.0
    newer_ts = 1_700_001_000.0
    os.utime(cap_missing_venv_dir / "manifest.json", (older_ts, older_ts))
    os.utime(cap_ready_dir / "manifest.json", (newer_ts, newer_ts))

    monkeypatch.setenv("DATA_DIR", str(data_a))
    with TestClient(create_app()) as client_a:
        listed = client_a.get("/api/capabilities").json()
        assert [item["id"] for item in listed] == ["custom-stdlib", "needs-venv"]
        assert listed[0]["build_status"] == "ready"
        assert listed[0]["tags"] == ["alpha", "beta"]
        assert listed[1]["build_status"] == "build_failed"
        assert listed[1]["build_error"] is not None

        rec_ready = get_capability_record("CUSTOM-STDLIB")
        assert rec_ready is not None
        assert rec_ready.uses_venv is False

        rec_venv = get_capability_record("needs-venv")
        assert rec_venv is not None
        assert rec_venv.uses_venv is True

    # A second TestClient with a fresh DATA_DIR must clear previous catalog entries
    data_b = tmp_path / "data_b"
    monkeypatch.setenv("DATA_DIR", str(data_b))
    with TestClient(create_app()) as client_b:
        ids_b = {item["id"] for item in client_b.get("/api/capabilities").json()}
        assert "custom-stdlib" not in ids_b
        assert {"hello-world", "text-stats"}.issubset(ids_b)


def test_updated_at_descending_sorting(isolated_client: tuple[TestClient, Path]) -> None:
    client, _ = isolated_client

    pkg_first = _make_zip_bytes(
        {
            "manifest.json": json.dumps(
                {"id": "sort-one", "title": "Sort One", "version": "1.0.0"}
            ),
            "main.py": "print('1')\n",
        }
    )
    resp1 = client.post(
        "/api/capabilities",
        files={"file": ("sort-one.zip", pkg_first, "application/zip")},
    )
    assert resp1.status_code == 201

    time.sleep(0.05)

    pkg_second = _make_zip_bytes(
        {
            "manifest.json": json.dumps(
                {"id": "sort-two", "title": "Sort Two", "version": "1.0.0"}
            ),
            "main.py": "print('2')\n",
        }
    )
    resp2 = client.post(
        "/api/capabilities",
        files={"file": ("sort-two.zip", pkg_second, "application/zip")},
    )
    assert resp2.status_code == 201

    items = client.get("/api/capabilities").json()
    timestamps = [item["updated_at"] for item in items]
    assert timestamps == sorted(timestamps, reverse=True)
    assert items[0]["id"] == "sort-two"


def test_case_normalization_and_update_lifecycle(isolated_client: tuple[TestClient, Path]) -> None:
    client, data_dir = isolated_client

    nocase_bytes = (TEST_PACKAGES_DIR / "snapshot-probe-nocase.zip").read_bytes()
    create_resp = client.post(
        "/api/capabilities",
        files={"file": ("snapshot-probe-nocase.zip", nocase_bytes, "application/zip")},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["id"] == "snapshot-probe"
    assert created["version"] == "1.1.0"
    assert created["build_status"] == "ready"

    detail_resp = client.get("/api/capabilities/Snapshot-Probe")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["id"] == "snapshot-probe"

    # Update existing capability with v2
    v2_bytes = (TEST_PACKAGES_DIR / "snapshot-probe-v2.zip").read_bytes()
    update_resp = client.post(
        "/api/capabilities",
        files={"file": ("snapshot-probe-v2.zip", v2_bytes, "application/zip")},
    )
    assert update_resp.status_code == 200
    updated = update_resp.json()
    assert updated["id"] == "snapshot-probe"
    assert updated["version"] == "2.0.0"
    assert "new_param_v2" in updated["parameters_schema"]["properties"]
    assert (data_dir / "capabilities" / "snapshot-probe" / "package.zip").read_bytes() == v2_bytes


def test_nested_assets_probe_and_extra_manifest_keys(
    isolated_client: tuple[TestClient, Path],
) -> None:
    client, data_dir = isolated_client

    nested_bytes = (TEST_PACKAGES_DIR / "nested-assets-probe.zip").read_bytes()
    resp = client.post(
        "/api/capabilities",
        files={"file": ("nested-assets-probe.zip", nested_bytes, "application/zip")},
    )
    assert resp.status_code == 201
    dto = resp.json()
    assert dto["id"] == "nested-assets-probe"
    assert dto["entrypoint"] == "src/run.py"
    assert dto["build_status"] == "ready"

    cap_dir = data_dir / "capabilities" / "nested-assets-probe"
    assert (cap_dir / "manifest.json").is_file()
    assert (cap_dir / "src" / "run.py").is_file()
    assert (cap_dir / "assets" / "template.txt").is_file()
    assert not (cap_dir / "__MACOSX").exists()
    assert not (cap_dir / "bundle").exists()

    # Unknown extra keys (e.g. timeout_seconds) are ignored
    countdown_bytes = (TEST_PACKAGES_DIR / "stream-countdown.zip").read_bytes()
    countdown_resp = client.post(
        "/api/capabilities",
        files={"file": ("stream-countdown.zip", countdown_bytes, "application/zip")},
    )
    assert countdown_resp.status_code == 201
    assert countdown_resp.json()["entrypoint"] == "runner.py"


def test_delete_and_404_responses(isolated_client: tuple[TestClient, Path]) -> None:
    client, data_dir = isolated_client

    assert client.get("/api/capabilities/does-not-exist").status_code == 404
    assert client.get("/api/capabilities/does-not-exist/export").status_code == 404
    assert client.delete("/api/capabilities/does-not-exist").status_code == 404

    pkg_bytes = (TEST_PACKAGES_DIR / "snapshot-probe.zip").read_bytes()
    assert (
        client.post(
            "/api/capabilities",
            files={"file": ("snapshot-probe.zip", pkg_bytes, "application/zip")},
        ).status_code
        == 201
    )
    # Create dummy venv directory to confirm DELETE removes venv dir too
    dummy_venv = data_dir / "venvs" / "snapshot-probe"
    dummy_venv.mkdir(parents=True, exist_ok=True)
    (dummy_venv / "marker").write_text("x", encoding="utf-8")

    del_resp = client.delete("/api/capabilities/SNAPSHOT-PROBE")
    assert del_resp.status_code == 204
    assert get_capability_record("snapshot-probe") is None
    assert not (data_dir / "capabilities" / "snapshot-probe").exists()
    assert not dummy_venv.exists()


def test_conflict_guards_active_runs_and_building(
    isolated_client: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = isolated_client

    pkg_bytes = (TEST_PACKAGES_DIR / "snapshot-probe.zip").read_bytes()
    assert (
        client.post(
            "/api/capabilities",
            files={"file": ("snapshot-probe.zip", pkg_bytes, "application/zip")},
        ).status_code
        == 201
    )

    try:
        set_active_runs_checker(lambda cap_id: cap_id == "snapshot-probe")
        del_resp = client.delete("/api/capabilities/snapshot-probe")
        assert del_resp.status_code == 409

        upd_resp = client.post(
            "/api/capabilities",
            files={"file": ("snapshot-probe.zip", pkg_bytes, "application/zip")},
        )
        assert upd_resp.status_code == 409
    finally:
        set_active_runs_checker(lambda _cap_id: False)

    # Simulate an in-flight async build via monkeypatched _run_build_step
    gate = asyncio.Event()

    async def _slow_step(_cmd: list[str], _deadline: float, _label: str) -> None:
        await gate.wait()

    monkeypatch.setattr(capabilities, "_run_build_step", _slow_step)

    req_pkg = _make_zip_bytes(
        {
            "manifest.json": json.dumps(
                {"id": "slow-builder", "title": "Slow Builder", "version": "1.0.0"}
            ),
            "main.py": "print('hi')\n",
            "requirements.txt": "tabulate>=0.9.0\n",
        }
    )
    build_resp = client.post(
        "/api/capabilities",
        files={"file": ("slow-builder.zip", req_pkg, "application/zip")},
    )
    assert build_resp.status_code == 201
    assert build_resp.json()["build_status"] == "building"

    assert client.delete("/api/capabilities/slow-builder").status_code == 409
    assert (
        client.post(
            "/api/capabilities",
            files={"file": ("slow-builder.zip", req_pkg, "application/zip")},
        ).status_code
        == 409
    )


async def test_concurrent_same_cap_id_uploads_serialize_cleanly(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))

    pkg_v1 = _make_zip_bytes(
        {
            "manifest.json": json.dumps(
                {"id": "concurrent-cap", "title": "Concurrent Cap", "version": "1.0.0"}
            ),
            "main.py": "print('v1')\n",
        }
    )
    pkg_v2 = _make_zip_bytes(
        {
            "manifest.json": json.dumps(
                {"id": "concurrent-cap", "title": "Concurrent Cap", "version": "2.0.0"}
            ),
            "main.py": "print('v2')\n",
        }
    )

    orig_commit = capabilities._commit_staged_package
    overlap_detected = False
    active_commits = 0

    def _tracked_commit(
        staged: capabilities._StagedPackage,
        target_data_dir: Path,
    ) -> tuple[Path, Path | None, datetime]:
        nonlocal active_commits, overlap_detected
        active_commits += 1
        if active_commits > 1:
            overlap_detected = True
        try:
            time.sleep(0.05)
            return orig_commit(staged, target_data_dir)
        finally:
            active_commits -= 1

    monkeypatch.setattr(capabilities, "_commit_staged_package", _tracked_commit)

    app = create_app()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        r1, r2 = await asyncio.gather(
            client.post(
                "/api/capabilities",
                files={"file": ("v1.zip", pkg_v1, "application/zip")},
            ),
            client.post(
                "/api/capabilities",
                files={"file": ("v2.zip", pkg_v2, "application/zip")},
            ),
        )
        assert sorted([r1.status_code, r2.status_code]) == [200, 201]
        assert overlap_detected is False
        detail = await client.get("/api/capabilities/concurrent-cap")
        assert detail.status_code == 200
        assert detail.json()["version"] in {"1.0.0", "2.0.0"}


def test_upload_exceeding_max_size_returns_413_and_leaves_no_files(
    isolated_client: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, data_dir = isolated_client
    monkeypatch.setenv("MAX_UPLOAD_SIZE_MB", "1")
    before_caps = _snapshot_tree(data_dir / "capabilities")
    before_venvs = _snapshot_tree(data_dir / "venvs")

    oversized_payload = b"x" * (1024 * 1024 + 1024)
    resp = client.post(
        "/api/capabilities",
        files={"file": ("too-big.zip", oversized_payload, "application/zip")},
    )
    assert resp.status_code == 413
    assert "MAX_UPLOAD_SIZE_MB" in resp.json()["detail"]
    assert _snapshot_tree(data_dir / "capabilities") == before_caps
    assert _snapshot_tree(data_dir / "venvs") == before_venvs


@pytest.mark.parametrize(
    ("fixture_name", "expected_status"),
    [
        ("not-a-zip.zip", 400),
        ("missing-manifest.zip", 400),
        ("invalid-symlink.zip", 400),
        ("invalid-zipbomb-size.zip", 400),
        ("invalid-zipbomb-entries.zip", 400),
        ("invalid-traversal.zip", 400),
        ("invalid-traversal-abs.zip", 400),
        ("invalid-traversal-nested.zip", 400),
        ("invalid-outside-root.zip", 400),
        ("invalid-manifest.zip", 422),
        ("invalid-manifest-json.zip", 422),
        ("invalid-manifest-schema.zip", 422),
        ("invalid-entrypoint-mismatch.zip", 422),
    ],
)
def test_invalid_fixtures_rejected_atomically(
    isolated_client: tuple[TestClient, Path],
    fixture_name: str,
    expected_status: int,
) -> None:
    client, data_dir = isolated_client
    before_caps = _snapshot_tree(data_dir / "capabilities")
    before_venvs = _snapshot_tree(data_dir / "venvs")

    fixture_bytes = (INVALID_PACKAGES_DIR / fixture_name).read_bytes()
    resp = client.post(
        "/api/capabilities",
        files={"file": (fixture_name, fixture_bytes, "application/zip")},
    )
    assert resp.status_code == expected_status
    assert "detail" in resp.json()
    assert _snapshot_tree(data_dir / "capabilities") == before_caps
    assert _snapshot_tree(data_dir / "venvs") == before_venvs


def test_streamed_decompressed_zipbomb_limit_enforced(
    isolated_client: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, data_dir = isolated_client
    monkeypatch.setattr(capabilities, "_MAX_UNCOMPRESSED_BYTES", 100 * 1024)

    pkg = _make_zip_bytes(
        {
            "manifest.json": json.dumps({"id": "bomb-stream", "title": "Bomb", "version": "1.0.0"}),
            "main.py": "print('x')\n",
            "big.txt": "A" * (200 * 1024),
        }
    )

    # Spoof declared ZipInfo.file_size on big.txt so declared check passes while streaming hits cap.
    orig_infolist = zipfile.ZipFile.infolist
    orig_open = zipfile.ZipFile.open

    def _spoofed_infolist(self: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
        infos = orig_infolist(self)
        for info in infos:
            if info.filename == "big.txt":
                info.file_size = 1
        return infos

    def _restored_open(
        self: zipfile.ZipFile,
        name: str | zipfile.ZipInfo,
        mode: Literal["r", "w"] = "r",
        pwd: bytes | None = None,
        *,
        force_zip64: bool = False,
    ) -> IO[bytes]:
        if isinstance(name, zipfile.ZipInfo) and name.filename == "big.txt":
            name.file_size = 200 * 1024
        return orig_open(self, name, mode=mode, pwd=pwd, force_zip64=force_zip64)

    monkeypatch.setattr(zipfile.ZipFile, "infolist", _spoofed_infolist)
    monkeypatch.setattr(zipfile.ZipFile, "open", _restored_open)

    before_caps = _snapshot_tree(data_dir / "capabilities")
    resp = client.post(
        "/api/capabilities",
        files={"file": ("bomb-stream.zip", pkg, "application/zip")},
    )
    assert resp.status_code == 400
    assert "decompressed" in resp.json()["detail"].lower()
    assert _snapshot_tree(data_dir / "capabilities") == before_caps


def test_rmtree_with_retry_recovers_from_transient_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "transient-venv"
    (target / "Scripts").mkdir(parents=True)
    (target / "Scripts" / "python.exe").write_text("stub", encoding="utf-8")

    orig_rmtree = shutil.rmtree
    attempts = 0

    def _flaky_rmtree(
        path: Path,
        ignore_errors: bool = False,
    ) -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError(13, "locked by exiting child", str(path))
        orig_rmtree(path, ignore_errors=ignore_errors)

    monkeypatch.setattr(shutil, "rmtree", _flaky_rmtree)
    monkeypatch.setattr(capabilities, "_RMTREE_RETRY_DELAY_SECONDS", 0.001)

    capabilities._rmtree_with_retry(target)

    assert attempts == 3
    assert not target.exists()


@pytest.mark.integration
def test_integration_csv_cleaner_venv_build(isolated_client: tuple[TestClient, Path]) -> None:
    client, data_dir = isolated_client

    csv_bytes = (TEST_PACKAGES_DIR / "csv-cleaner.zip").read_bytes()
    resp = client.post(
        "/api/capabilities",
        files={"file": ("csv-cleaner.zip", csv_bytes, "application/zip")},
    )
    assert resp.status_code == 201
    initial = resp.json()
    assert initial["id"] == "csv-cleaner"
    assert initial["build_status"] == "building"

    settled = _poll_until_settled(client, "csv-cleaner")
    assert settled["build_status"] == "ready"
    assert settled["build_error"] is None

    rec = get_capability_record("csv-cleaner")
    assert rec is not None
    assert rec.uses_venv is True
    assert rec.venv_dir == data_dir / "venvs" / "csv-cleaner"
    venv_python = capabilities._get_venv_python(rec.venv_dir)
    assert venv_python.is_file()

    check = subprocess.run(  # noqa: S603
        [str(venv_python), "-c", "import tabulate; print(tabulate.__version__)"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0


@pytest.mark.integration
def test_integration_dependency_isolation_between_versions(
    isolated_client: tuple[TestClient, Path],
) -> None:
    client, _ = isolated_client

    for name in ("dep-conflict-v1", "dep-conflict-v2"):
        pkg_bytes = (TEST_PACKAGES_DIR / f"{name}.zip").read_bytes()
        resp = client.post(
            "/api/capabilities",
            files={"file": (f"{name}.zip", pkg_bytes, "application/zip")},
        )
        assert resp.status_code == 201
        assert resp.json()["build_status"] == "building"

    v1_dto = _poll_until_settled(client, "dep-conflict-v1")
    v2_dto = _poll_until_settled(client, "dep-conflict-v2")
    assert v1_dto["build_status"] == "ready"
    assert v2_dto["build_status"] == "ready"

    rec_v1 = get_capability_record("dep-conflict-v1")
    rec_v2 = get_capability_record("dep-conflict-v2")
    assert rec_v1 is not None
    assert rec_v1.venv_dir is not None
    assert rec_v2 is not None
    assert rec_v2.venv_dir is not None

    out_v1 = subprocess.run(  # noqa: S603
        [
            str(capabilities._get_venv_python(rec_v1.venv_dir)),
            "-c",
            "import tabulate; print(tabulate.__version__)",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    out_v2 = subprocess.run(  # noqa: S603
        [
            str(capabilities._get_venv_python(rec_v2.venv_dir)),
            "-c",
            "import tabulate; print(tabulate.__version__)",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out_v1.stdout.strip() == "0.8.10"
    assert out_v2.stdout.strip().startswith("0.9.")


@pytest.mark.integration
def test_integration_build_fail_pip_records_stderr(
    isolated_client: tuple[TestClient, Path],
) -> None:
    client, data_dir = isolated_client

    fail_bytes = (INVALID_PACKAGES_DIR / "build-fail-pip.zip").read_bytes()
    resp = client.post(
        "/api/capabilities",
        files={"file": ("build-fail-pip.zip", fail_bytes, "application/zip")},
    )
    assert resp.status_code == 201
    assert resp.json()["build_status"] == "building"

    settled = _poll_until_settled(client, "build-fail-pip")
    assert settled["build_status"] == "build_failed"
    assert isinstance(settled["build_error"], str)
    assert len(settled["build_error"]) > 0
    assert not (data_dir / "venvs" / "build-fail-pip").exists()


@pytest.mark.integration
def test_integration_build_timeout_enforced(
    isolated_client: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, data_dir = isolated_client
    monkeypatch.setenv("BUILD_TIMEOUT_SECONDS", "1")

    csv_bytes = (TEST_PACKAGES_DIR / "csv-cleaner.zip").read_bytes()
    resp = client.post(
        "/api/capabilities",
        files={"file": ("csv-cleaner.zip", csv_bytes, "application/zip")},
    )
    assert resp.status_code == 201
    assert resp.json()["build_status"] == "building"

    settled = _poll_until_settled(client, "csv-cleaner", timeout_seconds=30.0)
    assert settled["build_status"] == "build_failed"
    assert isinstance(settled["build_error"], str)
    assert "timed out" in settled["build_error"].lower()
    assert not (data_dir / "venvs" / "csv-cleaner").exists()


async def test_conflict_guards_when_capability_has_queued_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MAX_CONCURRENT_EXECUTIONS", "1")
    monkeypatch.setenv("MAX_QUEUED_RUNS", "2")

    snap_bytes = (TEST_PACKAGES_DIR / "snapshot-probe.zip").read_bytes()
    blocker_bytes = _make_zip_bytes(
        {
            "manifest.json": json.dumps(
                {"id": "slot-holder", "title": "Slot Holder", "version": "1.0.0"}
            ),
            "main.py": "print('holding')\n",
        }
    )

    class _SlowProc:
        def __init__(self, pid: int) -> None:
            self.pid = pid
            self.returncode: int | None = None
            self._event = asyncio.Event()

        async def wait(self) -> int:
            await self._event.wait()
            return 0

        def terminate(self) -> None:
            self.returncode = -15
            self._event.set()

        def kill(self) -> None:
            self.returncode = -9
            self._event.set()

    procs: list[_SlowProc] = []

    async def _fake_exec(*_args: object, **_kwargs: object) -> _SlowProc:
        proc = _SlowProc(pid=88000 + len(procs))
        procs.append(proc)
        return proc

    monkeypatch.setattr("app.runs.asyncio.create_subprocess_exec", _fake_exec)

    app = create_app()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        assert (
            await client.post(
                "/api/capabilities",
                files={"file": ("slot-holder.zip", blocker_bytes, "application/zip")},
            )
        ).status_code == 201
        assert (
            await client.post(
                "/api/capabilities",
                files={"file": ("snapshot-probe.zip", snap_bytes, "application/zip")},
            )
        ).status_code == 201

        r_active = await client.post("/api/capabilities/slot-holder/runs", data={"params": "{}"})
        assert r_active.status_code == 202
        assert r_active.json()["status"] == "running"

        r_queued = await client.post("/api/capabilities/snapshot-probe/runs", data={"params": "{}"})
        assert r_queued.status_code == 202
        assert r_queued.json()["status"] == "queued"

        del_resp = await client.delete("/api/capabilities/snapshot-probe")
        assert del_resp.status_code == 409

        upd_resp = await client.post(
            "/api/capabilities",
            files={"file": ("snapshot-probe.zip", snap_bytes, "application/zip")},
        )
        assert upd_resp.status_code == 409

        # Cancel queued run -> capability can now be updated and deleted
        assert (await client.delete(f"/api/runs/{r_queued.json()['job_id']}")).status_code == 204
        assert (
            await client.post(
                "/api/capabilities",
                files={"file": ("snapshot-probe.zip", snap_bytes, "application/zip")},
            )
        ).status_code == 200
        assert (await client.delete("/api/capabilities/snapshot-probe")).status_code == 204

        for proc in procs:
            proc.terminate()
