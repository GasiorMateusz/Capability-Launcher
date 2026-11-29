"""Capability package registry, zip validation, seeding, and async venv builds."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import shutil
import signal
import stat
import subprocess  # nosec B404
import sys
import tempfile
import time
import uuid
import zipfile
import zlib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import ValidationError

from app.config import get_settings
from app.schemas import BuildStatus, CapabilityDTO, CapabilityManifest, ErrorResponse

router = APIRouter(tags=["capabilities"])

_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
_MAX_ZIP_ENTRIES = 1000
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_EXTRACT_CHUNK_BYTES = 64 * 1024
_KILL_GRACE_SECONDS = 0.5
_RMTREE_MAX_ATTEMPTS = 15
_RMTREE_RETRY_DELAY_SECONDS = 0.08
_WIN_PROCESS_SET_QUOTA = 0x0100
_WIN_PROCESS_TERMINATE = 0x0001
_WIN_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_WIN_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_TEST_PACKAGES_DIR = Path(__file__).resolve().parents[2] / "test" / "packages"
_SKIP_SEED_TEST_ZIPS = frozenset({"snapshot-probe-nocase.zip", "snapshot-probe-v2.zip"})


class _JobObjectBasicLimitInfo(ctypes.Structure):
    _fields_ = (
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    )


class _IoCounters(ctypes.Structure):
    _fields_ = (
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    )


class _JobObjectExtendedLimitInfo(ctypes.Structure):
    _fields_ = (
        ("BasicLimitInformation", _JobObjectBasicLimitInfo),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    )


@dataclass(frozen=True, slots=True)
class CapabilityRecord:
    """In-memory representation of a registered capability package."""

    dto: CapabilityDTO
    capability_dir: Path
    entrypoint_path: Path
    uses_venv: bool
    venv_dir: Path | None


@dataclass(frozen=True, slots=True)
class _StagedPackage:
    manifest: CapabilityManifest
    normalized_tags: list[str]
    entrypoint_rel: str
    staging_dir: Path
    extract_dir: Path
    zip_path: Path


_catalog: dict[str, CapabilityRecord] = {}
_build_tasks: dict[str, asyncio.Task[None]] = {}
_cap_locks: dict[str, asyncio.Lock] = {}
_active_runs_checker: Callable[[str], bool] | None = None


def _get_cap_lock(cap_id: str) -> asyncio.Lock:
    normalized = cap_id.lower()
    lock = _cap_locks.get(normalized)
    if lock is None:
        lock = asyncio.Lock()
        _cap_locks[normalized] = lock
    return lock


def get_capability_record(capability_id: str) -> CapabilityRecord | None:
    """Return a capability record by normalized ID, or ``None`` if absent."""
    return _catalog.get(capability_id.lower())


def set_active_runs_checker(checker: Callable[[str], bool]) -> None:
    """Register callback used to detect active runs before update/delete."""
    global _active_runs_checker
    _active_runs_checker = checker


def _has_active_runs(capability_id: str) -> bool:
    if _active_runs_checker is None:
        return False
    return _active_runs_checker(capability_id.lower())


def _get_venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _normalize_tags(tags: list[str]) -> list[str]:
    return list(dict.fromkeys(tag.strip() for tag in tags if tag.strip()))


def _has_requirements(req_path: Path) -> bool:
    if not req_path.is_file():
        return False
    content = req_path.read_text(encoding="utf-8", errors="replace")
    for line in content.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return True
    return False


def _resolve_safe_entrypoint(extract_root: Path, entrypoint: str) -> Path | None:
    raw = entrypoint.strip()
    if not raw or "\x00" in raw:
        return None
    if PureWindowsPath(raw).is_absolute() or PurePosixPath(raw).is_absolute():
        return None
    normalized = raw.replace("\\", "/")
    if normalized.startswith("/"):
        return None
    resolved_root = extract_root.resolve()
    candidate = (resolved_root / normalized).resolve()
    if candidate == resolved_root or not candidate.is_relative_to(resolved_root):
        return None
    if not candidate.is_file():
        return None
    return candidate


def _load_manifest_from_dir(cap_dir: Path) -> tuple[CapabilityManifest, list[str], Path] | None:
    manifest_path = cap_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        raw_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(raw_data, dict):
            return None
        manifest = CapabilityManifest.model_validate(raw_data)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError):
        return None

    entrypoint_path = _resolve_safe_entrypoint(cap_dir, manifest.entrypoint)
    if entrypoint_path is None:
        return None
    return manifest, _normalize_tags(manifest.tags), entrypoint_path


def _build_dto(
    manifest: CapabilityManifest,
    tags: list[str],
    entrypoint_rel: str,
    build_status: BuildStatus,
    build_error: str | None,
    updated_at: datetime,
) -> CapabilityDTO:
    return CapabilityDTO(
        id=manifest.id,
        title=manifest.title,
        description=manifest.description,
        author=manifest.author,
        entrypoint=entrypoint_rel,
        interactive=manifest.interactive,
        tags=tags,
        version=manifest.version,
        build_status=build_status,
        build_error=build_error,
        parameters_schema=manifest.parameters_schema,
        updated_at=updated_at,
    )


def _seed_examples(capabilities_dir: Path) -> None:
    examples: list[tuple[dict[str, Any], str]] = [
        (
            {
                "id": "hello-world",
                "title": "Hello World",
                "description": "Simple greeting capability using the Python standard library.",
                "author": "capability-launcher",
                "version": "1.0.0",
                "entrypoint": "main.py",
                "tags": ["example", "stdlib"],
                "parameters_schema": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "title": "Name",
                            "default": "World",
                            "minLength": 1,
                        },
                        "repeat": {
                            "type": "integer",
                            "title": "Repeat Count",
                            "default": 1,
                            "minimum": 1,
                            "maximum": 10,
                        },
                    },
                    "required": ["name"],
                },
            },
            (
                '"""Seeded Hello World stdlib capability."""\n\n'
                "import json\n"
                "import os\n"
                "from pathlib import Path\n\n"
                "def main() -> None:\n"
                '    params_path = Path(os.environ["CAPABILITY_PARAMS_FILE"])\n'
                '    params = json.loads(params_path.read_text(encoding="utf-8"))\n'
                '    name = str(params.get("name", "World"))\n'
                '    repeat = int(params.get("repeat", 1))\n'
                '    output_dir = Path("output")\n'
                "    output_dir.mkdir(parents=True, exist_ok=True)\n"
                '    lines = [f"Hello, {name}!" for _ in range(repeat)]\n'
                "    for line in lines:\n"
                "        print(line)\n"
                '    (output_dir / "greeting.txt").write_text(\n'
                '        "\\n".join(lines) + "\\n", encoding="utf-8"\n'
                "    )\n"
                '    (output_dir / "result.json").write_text(\n'
                '        json.dumps({"greetings": lines}, indent=2), encoding="utf-8"\n'
                "    )\n\n"
                'if __name__ == "__main__":\n'
                "    main()\n"
            ),
        ),
        (
            {
                "id": "text-stats",
                "title": "Text Statistics",
                "description": "Compute line, word, and character counts using stdlib Python.",
                "author": "capability-launcher",
                "version": "1.0.0",
                "entrypoint": "main.py",
                "tags": ["example", "text", "stdlib"],
                "parameters_schema": {
                    "type": "object",
                    "properties": {
                        "text": {
                            "type": "string",
                            "title": "Input Text",
                            "minLength": 1,
                            "default": "Capability Launcher ready.",
                        },
                        "strip_whitespace": {
                            "type": "boolean",
                            "title": "Strip Leading/Trailing Whitespace",
                            "default": True,
                        },
                    },
                    "required": ["text"],
                },
            },
            (
                '"""Seeded Text Statistics stdlib capability."""\n\n'
                "import json\n"
                "import os\n"
                "from pathlib import Path\n\n"
                "def main() -> None:\n"
                '    params_path = Path(os.environ["CAPABILITY_PARAMS_FILE"])\n'
                '    params = json.loads(params_path.read_text(encoding="utf-8"))\n'
                '    text = str(params.get("text", ""))\n'
                '    if params.get("strip_whitespace", True):\n'
                "        text = text.strip()\n"
                "    stats = {\n"
                '        "characters": len(text),\n'
                '        "words": len(text.split()),\n'
                '        "lines": len(text.splitlines()) if text else 0,\n'
                "    }\n"
                "    print(json.dumps(stats))\n"
                '    output_dir = Path("output")\n'
                "    output_dir.mkdir(parents=True, exist_ok=True)\n"
                '    (output_dir / "stats.json").write_text(\n'
                "        json.dumps(stats, indent=2), encoding='utf-8'\n"
                "    )\n\n"
                'if __name__ == "__main__":\n'
                "    main()\n"
            ),
        ),
    ]

    for manifest_dict, script_source in examples:
        cap_id = str(manifest_dict["id"]).lower()
        cap_dir = capabilities_dir / cap_id
        cap_dir.mkdir(parents=True, exist_ok=True)
        manifest_text = json.dumps(manifest_dict, indent=2) + "\n"
        (cap_dir / "manifest.json").write_text(manifest_text, encoding="utf-8")
        (cap_dir / "main.py").write_text(script_source, encoding="utf-8")
        with zipfile.ZipFile(cap_dir / "package.zip", "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", manifest_text)
            zf.writestr("main.py", script_source)


def _seed_test_packages(data_dir: Path) -> set[str]:
    if not _TEST_PACKAGES_DIR.is_dir():
        return set()

    seeded_venv_caps: set[str] = set()
    for zip_path in sorted(_TEST_PACKAGES_DIR.glob("*.zip")):
        if zip_path.name in _SKIP_SEED_TEST_ZIPS:
            continue
        staged = _validate_and_stage_zip(zip_path.read_bytes())
        try:
            _, target_venv_dir, _ = _commit_staged_package(staged, data_dir)
        finally:
            shutil.rmtree(staged.staging_dir, ignore_errors=True)
        if target_venv_dir is not None:
            seeded_venv_caps.add(staged.manifest.id)
    return seeded_venv_caps


def _scan_catalog_sync(
    data_dir: Path,
    *,
    seed_test_examples: bool = False,
) -> dict[str, CapabilityRecord]:
    capabilities_dir = data_dir / "capabilities"
    venvs_dir = data_dir / "venvs"
    try:
        capabilities_dir.mkdir(parents=True, exist_ok=True)
        venvs_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return {}

    seeded_venv_caps: set[str] = set()
    has_subdirs = any(entry.is_dir() for entry in capabilities_dir.iterdir())
    if not has_subdirs:
        _seed_examples(capabilities_dir)
        if seed_test_examples:
            seeded_venv_caps = _seed_test_packages(data_dir)

    records: dict[str, CapabilityRecord] = {}
    for cap_dir in sorted(capabilities_dir.iterdir()):
        if not cap_dir.is_dir():
            continue
        loaded = _load_manifest_from_dir(cap_dir)
        if loaded is None:
            continue
        manifest, tags, entrypoint_path = loaded
        cap_id = manifest.id
        manifest_path = cap_dir / "manifest.json"
        updated_at = datetime.fromtimestamp(manifest_path.stat().st_mtime, tz=UTC)
        entrypoint_rel = entrypoint_path.relative_to(cap_dir.resolve()).as_posix()

        uses_venv = _has_requirements(cap_dir / "requirements.txt")
        venv_dir: Path | None = None
        build_status: BuildStatus = "ready"
        build_error: str | None = None

        if uses_venv:
            venv_dir = venvs_dir / cap_id
            if cap_id in seeded_venv_caps:
                build_status = "building"
            elif not _get_venv_python(venv_dir).is_file():
                build_status = "build_failed"
                build_error = (
                    "Required virtual environment is missing. Re-upload package to rebuild."
                )

        dto = _build_dto(manifest, tags, entrypoint_rel, build_status, build_error, updated_at)
        records[cap_id] = CapabilityRecord(
            dto=dto,
            capability_dir=cap_dir,
            entrypoint_path=entrypoint_path,
            uses_venv=uses_venv,
            venv_dir=venv_dir,
        )
    return records


def _is_unsafe_zip_path(raw_name: str) -> bool:
    if not raw_name or "\x00" in raw_name:
        return True
    if raw_name.startswith(("/", "\\")):
        return True
    if len(raw_name) >= 2 and raw_name[1] == ":":
        return True
    if PureWindowsPath(raw_name).is_absolute() or PurePosixPath(raw_name).is_absolute():
        return True
    segments = raw_name.replace("\\", "/").split("/")
    return ".." in segments


def _is_macosx_entry(raw_name: str) -> bool:
    normalized = raw_name.replace("\\", "/").lstrip("/")
    first_part = normalized.split("/", 1)[0]
    return first_part == "__MACOSX"


def _validate_and_stage_zip(payload: bytes) -> _StagedPackage:
    staging_dir = Path(tempfile.mkdtemp(prefix="cap-stage-"))
    try:
        zip_path = staging_dir / "package.zip"
        zip_path.write_bytes(payload)

        try:
            zf = zipfile.ZipFile(zip_path, "r")
        except (zipfile.BadZipFile, OSError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file is not a valid .zip archive.",
            ) from exc

        with zf:
            infos = zf.infolist()
            valid_entries: list[zipfile.ZipInfo] = []

            for info in infos:
                raw_name = info.filename
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Symbolic links are not permitted in package: {raw_name}",
                    )
                if _is_unsafe_zip_path(raw_name):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Unsafe path detected in archive: {raw_name}",
                    )
                if _is_macosx_entry(raw_name):
                    continue
                valid_entries.append(info)

            if len(valid_entries) > _MAX_ZIP_ENTRIES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Archive exceeds maximum entry limit ({_MAX_ZIP_ENTRIES}).",
                )

            declared_size = sum(max(0, info.file_size) for info in valid_entries)
            if declared_size > _MAX_UNCOMPRESSED_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Archive exceeds maximum uncompressed size (100 MiB).",
                )

            all_paths = [
                info.filename.replace("\\", "/").strip("/")
                for info in valid_entries
                if info.filename.replace("\\", "/").strip("/")
            ]
            non_dir_paths = [
                info.filename.replace("\\", "/").strip("/")
                for info in valid_entries
                if not info.is_dir() and info.filename.replace("\\", "/").strip("/")
            ]

            if not non_dir_paths:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Archive is empty or missing manifest.json.",
                )

            strip_prefix = ""
            if "manifest.json" not in non_dir_paths:
                top_components = {path.split("/", 1)[0] for path in all_paths}
                if len(top_components) != 1:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Archive must contain manifest.json at the root.",
                    )
                top_dir = next(iter(top_components))
                candidate_prefix = f"{top_dir}/"
                if f"{candidate_prefix}manifest.json" not in non_dir_paths or not all(
                    path.startswith(candidate_prefix) for path in non_dir_paths
                ):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Archive must contain manifest.json at the root.",
                    )
                strip_prefix = candidate_prefix

            extract_dir = staging_dir / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)
            resolved_extract_root = extract_dir.resolve()
            actual_bytes = 0

            for info in valid_entries:
                rel_name = info.filename.replace("\\", "/").strip("/")
                if not rel_name:
                    continue
                if strip_prefix:
                    if rel_name == strip_prefix.rstrip("/"):
                        continue
                    if not rel_name.startswith(strip_prefix):
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Archive contains entries outside the package root.",
                        )
                    rel_name = rel_name[len(strip_prefix) :]
                if not rel_name:
                    continue
                segments = rel_name.split("/")
                if any(seg in {"", ".", ".."} for seg in segments):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Unsafe path segment in archive: {info.filename}",
                    )

                target_path = (resolved_extract_root / rel_name).resolve()
                if target_path == resolved_extract_root or not target_path.is_relative_to(
                    resolved_extract_root
                ):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Archive entry escapes package root: {info.filename}",
                    )

                if info.is_dir():
                    target_path.mkdir(parents=True, exist_ok=True)
                    continue

                target_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with zf.open(info, "r") as src, target_path.open("wb") as dst:
                        while True:
                            chunk = src.read(_EXTRACT_CHUNK_BYTES)
                            if not chunk:
                                break
                            actual_bytes += len(chunk)
                            if actual_bytes > _MAX_UNCOMPRESSED_BYTES:
                                raise HTTPException(
                                    status_code=status.HTTP_400_BAD_REQUEST,
                                    detail="Archive decompressed content exceeds 100 MiB limit.",
                                )
                            dst.write(chunk)
                except HTTPException:
                    raise
                except (zipfile.BadZipFile, zlib.error, RuntimeError, OSError) as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Failed to read archive entry '{info.filename}': {exc}",
                    ) from exc

        manifest_path = extract_dir / "manifest.json"
        if not manifest_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Archive must contain manifest.json at the root.",
            )

        try:
            raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid manifest.json JSON: {exc}",
            ) from exc

        if not isinstance(raw_manifest, dict):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="manifest.json must be a JSON object.",
            )

        try:
            manifest = CapabilityManifest.model_validate(raw_manifest)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid manifest.json schema: {exc}",
            ) from exc

        entrypoint_path = _resolve_safe_entrypoint(extract_dir, manifest.entrypoint)
        if entrypoint_path is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Entrypoint '{manifest.entrypoint}' not found in package.",
            )

        entrypoint_rel = entrypoint_path.relative_to(resolved_extract_root).as_posix()
        return _StagedPackage(
            manifest=manifest,
            normalized_tags=_normalize_tags(manifest.tags),
            entrypoint_rel=entrypoint_rel,
            staging_dir=staging_dir,
            extract_dir=extract_dir,
            zip_path=zip_path,
        )
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def _commit_staged_package(
    staged: _StagedPackage, data_dir: Path
) -> tuple[Path, Path | None, datetime]:
    cap_id = staged.manifest.id
    capabilities_dir = data_dir / "capabilities"
    venvs_dir = data_dir / "venvs"
    capabilities_dir.mkdir(parents=True, exist_ok=True)
    venvs_dir.mkdir(parents=True, exist_ok=True)

    target_cap_dir = capabilities_dir / cap_id
    target_venv_dir = venvs_dir / cap_id
    temp_dest = capabilities_dir / f".tmp-{cap_id}-{uuid.uuid4().hex[:8]}"
    backup_dir = capabilities_dir / f".bak-{cap_id}-{uuid.uuid4().hex[:8]}"

    try:
        shutil.copytree(staged.extract_dir, temp_dest)
        shutil.copy2(staged.zip_path, temp_dest / "package.zip")

        if target_cap_dir.exists():
            target_cap_dir.rename(backup_dir)
        temp_dest.rename(target_cap_dir)
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
    except Exception:
        shutil.rmtree(temp_dest, ignore_errors=True)
        if backup_dir.exists() and not target_cap_dir.exists():
            with suppress(OSError):
                backup_dir.rename(target_cap_dir)
        raise

    if target_venv_dir.exists():
        shutil.rmtree(target_venv_dir)

    uses_venv = _has_requirements(target_cap_dir / "requirements.txt")
    updated_at = datetime.fromtimestamp((target_cap_dir / "manifest.json").stat().st_mtime, tz=UTC)
    return target_cap_dir, (target_venv_dir if uses_venv else None), updated_at


def _get_win_kernel32() -> Any | None:
    if os.name != "nt":
        return None
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    kernel32 = windll.kernel32
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.SetInformationJobObject.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    kernel32.SetInformationJobObject.restype = ctypes.c_int
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.TerminateJobObject.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    return kernel32


def _create_and_assign_win_job(pid: int) -> int | None:
    kernel32 = _get_win_kernel32()
    if kernel32 is None:
        return None
    job_handle = kernel32.CreateJobObjectW(None, None)
    if not job_handle:
        return None
    info = _JobObjectExtendedLimitInfo()
    info.BasicLimitInformation.LimitFlags = _WIN_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = kernel32.SetInformationJobObject(
        job_handle,
        _WIN_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        kernel32.CloseHandle(job_handle)
        return None
    proc_handle = kernel32.OpenProcess(
        _WIN_PROCESS_SET_QUOTA | _WIN_PROCESS_TERMINATE,
        False,
        pid,
    )
    if not proc_handle:
        kernel32.CloseHandle(job_handle)
        return None
    try:
        assigned = kernel32.AssignProcessToJobObject(job_handle, proc_handle)
    finally:
        kernel32.CloseHandle(proc_handle)
    if not assigned:
        kernel32.CloseHandle(job_handle)
        return None
    return int(job_handle)


def _terminate_win_job(job_handle: int | None) -> bool:
    if job_handle is None:
        return False
    kernel32 = _get_win_kernel32()
    if kernel32 is None:
        return False
    return bool(kernel32.TerminateJobObject(job_handle, 1))


def _close_win_job(job_handle: int | None) -> None:
    if job_handle is None:
        return
    kernel32 = _get_win_kernel32()
    if kernel32 is not None:
        kernel32.CloseHandle(job_handle)


def _rmtree_with_retry(path: Path) -> None:
    if not path.exists():
        return
    for attempt in range(_RMTREE_MAX_ATTEMPTS):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if not path.exists():
                return
            if attempt + 1 < _RMTREE_MAX_ATTEMPTS:
                time.sleep(_RMTREE_RETRY_DELAY_SECONDS)
    shutil.rmtree(path, ignore_errors=True)


def _spawn_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        creation_flags: int = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        return {"creationflags": creation_flags}
    return {"start_new_session": True}


async def _terminate_process(
    proc: asyncio.subprocess.Process,
    win_job_handle: int | None = None,
) -> None:
    if proc.returncode is not None:
        return
    killpg_fn: Callable[[int, int], None] | None = getattr(os, "killpg", None)
    getpgid_fn: Callable[[int], int] | None = getattr(os, "getpgid", None)
    sigkill_num: int = getattr(signal, "SIGKILL", signal.SIGTERM)

    if os.name == "nt" or killpg_fn is None or getpgid_fn is None:
        if os.name == "nt" and _terminate_win_job(win_job_handle):
            try:
                await asyncio.wait_for(proc.wait(), timeout=_KILL_GRACE_SECONDS)
                return
            except TimeoutError:
                pass

        taskkill_exe = shutil.which("taskkill") if os.name == "nt" else None
        if taskkill_exe is not None:
            with suppress(OSError, TimeoutError):
                killer = await asyncio.create_subprocess_exec(
                    taskkill_exe,
                    "/F",
                    "/T",
                    "/PID",
                    str(proc.pid),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(killer.wait(), timeout=5.0)
            try:
                await asyncio.wait_for(proc.wait(), timeout=_KILL_GRACE_SECONDS)
                return
            except TimeoutError:
                pass
        with suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=_KILL_GRACE_SECONDS)
        except TimeoutError:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
        return

    try:
        pgid = getpgid_fn(proc.pid)
        killpg_fn(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=_KILL_GRACE_SECONDS)
    except TimeoutError:
        with suppress(ProcessLookupError):
            killpg_fn(pgid, sigkill_num)
        await proc.wait()


def _update_build_state(cap_id: str, build_status: BuildStatus, build_error: str | None) -> None:
    existing = _catalog.get(cap_id)
    if existing is None:
        return
    updated_dto = existing.dto.model_copy(
        update={"build_status": build_status, "build_error": build_error}
    )
    _catalog[cap_id] = CapabilityRecord(
        dto=updated_dto,
        capability_dir=existing.capability_dir,
        entrypoint_path=existing.entrypoint_path,
        uses_venv=existing.uses_venv,
        venv_dir=existing.venv_dir,
    )


async def _run_build_step(
    cmd: list[str],
    deadline: float,
    failure_label: str,
) -> None:
    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise TimeoutError(f"Build timed out during {failure_label}.")

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **_spawn_kwargs(),
    )
    win_job_handle = _create_and_assign_win_job(proc.pid) if os.name == "nt" else None
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=remaining)
    except TimeoutError as exc:
        await _terminate_process(proc, win_job_handle)
        raise TimeoutError(f"Build timed out during {failure_label}.") from exc
    except BaseException:
        await _terminate_process(proc, win_job_handle)
        raise
    finally:
        if win_job_handle is not None:
            _close_win_job(win_job_handle)

    if proc.returncode != 0:
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
        detail = (
            stderr_text or stdout_text or f"{failure_label} failed with exit code {proc.returncode}"
        )
        raise RuntimeError(detail)


async def _build_venv(cap_id: str, venv_dir: Path, req_path: Path, timeout_seconds: int) -> None:
    current_task = asyncio.current_task()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(timeout_seconds, 1)

    try:
        await _run_build_step(
            [sys.executable, "-m", "venv", str(venv_dir)],
            deadline,
            "venv creation",
        )
        venv_python = _get_venv_python(venv_dir)
        await _run_build_step(
            [str(venv_python), "-m", "pip", "install", "--no-input", "-r", str(req_path)],
            deadline,
            "pip install",
        )
        _update_build_state(cap_id, "ready", None)
    except asyncio.CancelledError:
        await asyncio.to_thread(_rmtree_with_retry, venv_dir)
        raise
    except (TimeoutError, RuntimeError, OSError) as exc:
        await asyncio.to_thread(_rmtree_with_retry, venv_dir)
        _update_build_state(cap_id, "build_failed", str(exc))
    finally:
        if current_task is not None and _build_tasks.get(cap_id) is current_task:
            _build_tasks.pop(cap_id, None)


def _delete_capability_dirs(cap_dir: Path, venv_dir: Path) -> None:
    if cap_dir.exists():
        shutil.rmtree(cap_dir)
    if venv_dir.exists():
        shutil.rmtree(venv_dir)


async def startup() -> None:
    """Initialize capability catalog on application startup."""
    await shutdown()
    _catalog.clear()
    _cap_locks.clear()
    settings = get_settings()
    records = await asyncio.to_thread(
        _scan_catalog_sync,
        settings.data_dir,
        seed_test_examples=settings.seed_test_examples,
    )
    _catalog.update(records)
    for cap_id, record in records.items():
        if record.dto.build_status == "building" and record.venv_dir is not None:
            req_path = record.capability_dir / "requirements.txt"
            _build_tasks[cap_id] = asyncio.create_task(
                _build_venv(cap_id, record.venv_dir, req_path, settings.build_timeout_seconds)
            )


async def shutdown() -> None:
    """Cancel any background build tasks on application shutdown."""
    tasks = list(_build_tasks.values())
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _build_tasks.clear()
    _cap_locks.clear()


@router.get("/api/capabilities", response_model=list[CapabilityDTO])
async def list_capabilities() -> list[CapabilityDTO]:
    """Return all registered capabilities sorted by ``updated_at`` descending."""
    return sorted(
        (record.dto for record in _catalog.values()), key=lambda dto: dto.updated_at, reverse=True
    )


@router.get(
    "/api/capabilities/{capability_id}",
    response_model=CapabilityDTO,
    responses={404: {"model": ErrorResponse, "description": "Capability not found."}},
)
async def get_capability(capability_id: str) -> CapabilityDTO:
    """Return a single capability DTO by normalized ID."""
    cap_id = capability_id.lower()
    record = _catalog.get(cap_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Capability '{cap_id}' not found.",
        )
    return record.dto


@router.get(
    "/api/capabilities/{capability_id}/export",
    responses={
        200: {
            "description": "Stored capability .zip archive.",
            "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
        },
        404: {"model": ErrorResponse, "description": "Capability or package archive not found."},
    },
)
async def export_capability(capability_id: str) -> FileResponse:
    """Download the stored ``package.zip`` for a capability."""
    cap_id = capability_id.lower()
    record = _catalog.get(cap_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Capability '{cap_id}' not found.",
        )
    zip_path = record.capability_dir / "package.zip"
    if not zip_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Package archive for '{cap_id}' not found.",
        )
    return FileResponse(path=zip_path, media_type="application/zip", filename=f"{cap_id}.zip")


@router.delete(
    "/api/capabilities/{capability_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        404: {"model": ErrorResponse, "description": "Capability not found."},
        409: {
            "model": ErrorResponse,
            "description": "Capability has active/queued jobs or is currently building.",
        },
    },
)
async def delete_capability(capability_id: str) -> Response:
    """Remove a capability and its stored files and virtual environment."""
    cap_id = capability_id.lower()
    async with _get_cap_lock(cap_id):
        record = _catalog.get(cap_id)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Capability '{cap_id}' not found.",
            )
        if _has_active_runs(cap_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Capability '{cap_id}' has active or queued jobs.",
            )
        if record.dto.build_status == "building":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Capability '{cap_id}' is currently building.",
            )

        _catalog.pop(cap_id, None)
        settings = get_settings()
        await asyncio.to_thread(
            _delete_capability_dirs, record.capability_dir, settings.data_dir / "venvs" / cap_id
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/api/capabilities",
    response_model=CapabilityDTO,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": CapabilityDTO, "description": "Existing capability updated."},
        400: {
            "model": ErrorResponse,
            "description": (
                "Invalid .zip archive, path traversal, symlink, zip bomb, "
                "or missing root manifest.json."
            ),
        },
        409: {
            "model": ErrorResponse,
            "description": (
                "Active/queued jobs exist for capability or capability is currently building."
            ),
        },
        413: {
            "model": ErrorResponse,
            "description": "Uploaded file exceeds MAX_UPLOAD_SIZE_MB.",
        },
        422: {
            "model": ErrorResponse,
            "description": "Invalid manifest.json JSON/schema or missing entrypoint file.",
        },
    },
)
async def upload_capability(
    response: Response,
    file: Annotated[UploadFile, File(...)],
) -> CapabilityDTO:
    """Upload or update a capability ``.zip`` package."""
    settings = get_settings()
    max_upload_bytes = settings.max_upload_size_mb * 1024 * 1024

    buffer = bytearray()
    while len(buffer) <= max_upload_bytes:
        to_read = min(_UPLOAD_CHUNK_BYTES, max_upload_bytes - len(buffer) + 1)
        chunk = await file.read(to_read)
        if not chunk:
            break
        buffer.extend(chunk)
        if len(buffer) > max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=(
                    f"Uploaded file exceeds MAX_UPLOAD_SIZE_MB ({settings.max_upload_size_mb} MiB)."
                ),
            )

    staged = await asyncio.to_thread(_validate_and_stage_zip, bytes(buffer))
    try:
        cap_id = staged.manifest.id
        async with _get_cap_lock(cap_id):
            existing = _catalog.get(cap_id)
            is_update = existing is not None

            if _has_active_runs(cap_id):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Capability '{cap_id}' has active or queued jobs.",
                )
            if existing is not None and existing.dto.build_status == "building":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Capability '{cap_id}' is currently building.",
                )

            target_cap_dir, target_venv_dir, updated_at = await asyncio.to_thread(
                _commit_staged_package,
                staged,
                settings.data_dir,
            )

            uses_venv = target_venv_dir is not None
            build_status: BuildStatus = "building" if uses_venv else "ready"
            dto = _build_dto(
                staged.manifest,
                staged.normalized_tags,
                staged.entrypoint_rel,
                build_status,
                None,
                updated_at,
            )
            _catalog[cap_id] = CapabilityRecord(
                dto=dto,
                capability_dir=target_cap_dir,
                entrypoint_path=target_cap_dir / staged.entrypoint_rel,
                uses_venv=uses_venv,
                venv_dir=target_venv_dir,
            )

            if target_venv_dir is not None:
                req_path = target_cap_dir / "requirements.txt"
                task = asyncio.create_task(
                    _build_venv(cap_id, target_venv_dir, req_path, settings.build_timeout_seconds)
                )
                _build_tasks[cap_id] = task
    finally:
        await asyncio.to_thread(shutil.rmtree, staged.staging_dir, True)

    response.status_code = status.HTTP_200_OK if is_update else status.HTTP_201_CREATED
    return dto
