"""Subprocess execution, parameter validation, SSE log streaming, and artifacts."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import json
import os
import re
import shutil
import signal
import subprocess  # nosec B404
import sys
import tempfile
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    PydanticUserError,
    ValidationError,
    create_model,
)
from pydantic_core import SchemaError
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.capabilities import CapabilityRecord, get_capability_record
from app.config import get_settings
from app.schemas import (
    ArtifactItemDTO,
    ErrorResponse,
    RunEntity,
    RunExitEventDTO,
    RunListResponseDTO,
    RunStdinRequest,
)

router = APIRouter(tags=["runs"])

_KILL_WAIT_SECONDS = 0.35
_SSE_POLL_INTERVAL_SECONDS = 0.05
_PARTIAL_LINE_FLUSH_TICKS = 2
_MAX_STDIN_BYTES = 65536
_UPLOAD_CHUNK_SIZE = 1024 * 1024
_SSE_KEEPALIVE_SECONDS = 15.0
_WIN_PROCESS_SET_QUOTA = 0x0100
_WIN_PROCESS_TERMINATE = 0x0001
_WIN_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_WIN_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000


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


@dataclass(slots=True)
class _ManagedRun:
    entity: RunEntity
    job_dir: Path
    log_path: Path
    done_event: asyncio.Event = field(default_factory=asyncio.Event)
    process: asyncio.subprocess.Process | None = None
    stdin: asyncio.StreamWriter | None = None
    stdin_closed: bool = False
    stdin_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    win_job_handle: int | None = None
    monitor_task: asyncio.Task[None] | None = None
    kill_requested: bool = False


_active_runs: dict[str, _ManagedRun] = {}
_queued_runs: deque[_ManagedRun] = deque()
_finished_runs: deque[_ManagedRun] = deque(maxlen=500)
_run_slot_lock = asyncio.Lock()
_shutting_down = False


def has_active_runs(capability_id: str) -> bool:
    """Return whether the given capability ID currently has running or queued jobs."""
    normalized = capability_id.lower()
    return any(run.entity.capability_id == normalized for run in _active_runs.values()) or any(
        run.entity.capability_id == normalized for run in _queued_runs
    )


def _prune_directory_contents(directory: Path) -> None:
    with contextlib.suppress(OSError):
        directory.mkdir(parents=True, exist_ok=True)
        for entry in directory.iterdir():
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)


def _prune_runtime_dirs(data_dir: Path) -> None:
    _prune_directory_contents(data_dir / "logs")
    _prune_directory_contents(data_dir / "runs")


async def startup() -> None:
    """Prune stale run artifacts/logs and reset run state on startup."""
    global _finished_runs, _run_slot_lock, _shutting_down
    settings = get_settings()
    await asyncio.to_thread(_prune_runtime_dirs, settings.data_dir)
    _active_runs.clear()
    _queued_runs.clear()
    _finished_runs = deque(maxlen=max(0, settings.max_finished_runs))
    _run_slot_lock = asyncio.Lock()
    _shutting_down = False


def _close_stdin_nonblocking(managed: _ManagedRun) -> None:
    if managed.stdin is None or managed.stdin_closed:
        return
    managed.stdin_closed = True
    with contextlib.suppress(OSError, RuntimeError):
        managed.stdin.close()


async def shutdown() -> None:
    """Cancel queued jobs and terminate active subprocesses cleanly on shutdown."""
    global _shutting_down
    _shutting_down = True
    async with _run_slot_lock:
        queued_snapshot = list(_queued_runs)
        _queued_runs.clear()
        for managed in queued_snapshot:
            await _finalize_terminal_run(managed, "killed", None)

    active_snapshot = list(_active_runs.values())
    for managed in active_snapshot:
        managed.kill_requested = True
        _close_stdin_nonblocking(managed)
        if managed.process is not None and managed.process.returncode is None:
            await _terminate_process_group(managed.process, managed.win_job_handle)

    tasks = [
        managed.monitor_task for managed in active_snapshot if managed.monitor_task is not None
    ]
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _active_runs.clear()


def _get_queued_run(job_id: str) -> _ManagedRun | None:
    for managed in _queued_runs:
        if managed.entity.job_id == job_id:
            return managed
    return None


def _pop_queued_run(job_id: str) -> _ManagedRun | None:
    for managed in _queued_runs:
        if managed.entity.job_id == job_id:
            _queued_runs.remove(managed)
            return managed
    return None


def _get_finished_run(job_id: str) -> _ManagedRun | None:
    for managed in _finished_runs:
        if managed.entity.job_id == job_id:
            return managed
    return None


def _get_run(job_id: str) -> _ManagedRun | None:
    active = _active_runs.get(job_id)
    if active is not None:
        return active
    queued = _get_queued_run(job_id)
    if queued is not None:
        return queued
    return _get_finished_run(job_id)


def _resolve_python_executable(record: CapabilityRecord) -> tuple[Path, Path | None]:
    if not record.uses_venv:
        return Path(sys.executable), None
    if record.venv_dir is None:
        return Path("__missing_venv__"), None
    if os.name == "nt":
        venv_bin = record.venv_dir / "Scripts"
        return venv_bin / "python.exe", venv_bin
    venv_bin = record.venv_dir / "bin"
    return venv_bin / "python", venv_bin


def _build_sanitized_env(
    job_dir: Path,
    params_path: Path,
    venv_bin: Path | None,
) -> dict[str, str]:
    base_path = os.environ.get("PATH", "")
    if venv_bin is not None:
        path_value = f"{venv_bin}{os.pathsep}{base_path}" if base_path else str(venv_bin)
    else:
        path_value = base_path

    temp_dir = os.environ.get("TMPDIR") or os.environ.get("TEMP") or tempfile.gettempdir()
    env: dict[str, str] = {
        "PATH": path_value,
        "HOME": os.environ.get("HOME", str(job_dir)),
        "TMPDIR": temp_dir,
        "TEMP": temp_dir,
        "TMP": temp_dir,
        "PYTHONUNBUFFERED": "1",
        "CAPABILITY_PARAMS_FILE": str(params_path),
    }
    if os.name == "nt":
        system_root = os.environ.get("SYSTEMROOT")
        if system_root:
            env["SYSTEMROOT"] = system_root
        env["USERPROFILE"] = os.environ.get("USERPROFILE", str(job_dir))
    return env


def _sanitize_filename(raw_filename: str | None) -> str:
    if not raw_filename:
        return ""
    normalized = raw_filename.replace("\\", "/")
    candidate = Path(normalized).name.strip()
    if candidate in {"", ".", ".."}:
        return ""
    return candidate


def _make_enum_validator(allowed: list[Any]) -> Callable[[Any], Any]:
    def _validate_enum(value: Any) -> Any:
        if value not in allowed:
            allowed_repr = ", ".join(repr(item) for item in allowed)
            raise ValueError(f"Value must be one of: {allowed_repr}")
        return value

    return _validate_enum


def _make_int_validator() -> Callable[[Any], int]:
    def _validate_int(value: Any) -> int:
        if isinstance(value, bool):
            raise ValueError("Input should be a valid integer, not a boolean")
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            if value.is_integer():
                return int(value)
            raise ValueError("Input should be a valid integer")
        if isinstance(value, str):
            return int(value)
        raise ValueError("Input should be a valid integer")

    return _validate_int


def _make_number_validator() -> Callable[[Any], float]:
    def _validate_number(value: Any) -> float:
        if isinstance(value, bool):
            raise ValueError("Input should be a valid number, not a boolean")
        if isinstance(value, int | float):
            return float(value)
        if isinstance(value, str):
            return float(value)
        raise ValueError("Input should be a valid number")

    return _validate_number


def _schema_base_type(prop: dict[str, Any]) -> Any:
    schema_type = prop.get("type")
    if schema_type == "string":
        return str
    if schema_type == "integer":
        return Annotated[int, BeforeValidator(_make_int_validator())]
    if schema_type == "number":
        return Annotated[float, BeforeValidator(_make_number_validator())]
    if schema_type == "boolean":
        return bool
    if schema_type == "array":
        return list[Any]
    if schema_type == "object":
        return dict[str, Any]
    return Any


def _validate_file_field_name(field_name: str) -> None:
    if (
        not field_name
        or field_name in {".", ".."}
        or "/" in field_name
        or "\\" in field_name
        or "\x00" in field_name
        or ".." in field_name
        or Path(field_name).name != field_name
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid file field name '{field_name}'.",
        )


def _validate_param_field_name(field_name: str) -> None:
    if (
        not field_name
        or field_name.startswith("_")
        or field_name.startswith("model_")
        or hasattr(BaseModel, field_name)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid or reserved parameter name '{field_name}'.",
        )


def _build_params_model(
    capability_id: str,
    non_file_props: dict[str, dict[str, Any]],
    required_fields: set[str],
) -> type[BaseModel]:
    field_definitions: dict[str, Any] = {}
    for field_name, prop in non_file_props.items():
        _validate_param_field_name(field_name)
        base_type = _schema_base_type(prop)
        enum_values = prop.get("enum")
        if isinstance(enum_values, list) and enum_values:
            base_type = Annotated[base_type, AfterValidator(_make_enum_validator(enum_values))]

        field_kwargs: dict[str, Any] = {}
        if isinstance(prop.get("minLength"), int):
            field_kwargs["min_length"] = prop["minLength"]
        if isinstance(prop.get("maxLength"), int):
            field_kwargs["max_length"] = prop["maxLength"]
        if isinstance(prop.get("pattern"), str):
            raw_pattern = prop["pattern"]
            try:
                re.compile(raw_pattern)
            except re.error as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Invalid regex pattern for parameter '{field_name}': {exc}",
                ) from exc
            field_kwargs["pattern"] = raw_pattern
        min_val = prop.get("minimum")
        if isinstance(min_val, int | float) and not isinstance(min_val, bool):
            field_kwargs["ge"] = min_val
        max_val = prop.get("maximum")
        if isinstance(max_val, int | float) and not isinstance(max_val, bool):
            field_kwargs["le"] = max_val
        excl_min = prop.get("exclusiveMinimum")
        if isinstance(excl_min, int | float) and not isinstance(excl_min, bool):
            field_kwargs["gt"] = excl_min
        excl_max = prop.get("exclusiveMaximum")
        if isinstance(excl_max, int | float) and not isinstance(excl_max, bool):
            field_kwargs["lt"] = excl_max

        if "default" in prop:
            field_definitions[field_name] = (
                base_type,
                Field(default=prop["default"], **field_kwargs),
            )
        elif field_name in required_fields:
            field_definitions[field_name] = (
                base_type,
                Field(..., **field_kwargs),
            )
        else:
            field_definitions[field_name] = (
                base_type | None,
                Field(default=None, **field_kwargs),
            )

    model_name = f"RunParams_{capability_id.replace('-', '_')}"
    try:
        return cast(type[BaseModel], create_model(model_name, **field_definitions))
    except (ValueError, TypeError, PydanticUserError, SchemaError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid parameter schema: {exc}",
        ) from exc


async def _read_upload_bounded(upload: StarletteUploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await upload.read(_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Uploaded file exceeds maximum allowed size ({max_bytes} bytes).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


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


async def _terminate_process_group(
    proc: asyncio.subprocess.Process,
    win_job_handle: int | None = None,
) -> None:
    if proc.returncode is not None:
        return

    killpg_fn: Callable[[int, int], None] | None = getattr(os, "killpg", None)
    if os.name != "nt" and killpg_fn is not None:
        try:
            killpg_fn(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except PermissionError:
            proc.terminate()

        try:
            await asyncio.wait_for(proc.wait(), timeout=_KILL_WAIT_SECONDS)
            return
        except TimeoutError:
            pass

        sigkill: int = getattr(signal, "SIGKILL", signal.SIGTERM)
        try:
            killpg_fn(proc.pid, sigkill)
        except ProcessLookupError:
            return
        except PermissionError:
            proc.kill()

        try:
            await asyncio.wait_for(proc.wait(), timeout=0.5)
        except TimeoutError:
            proc.kill()
        return

    if _terminate_win_job(win_job_handle):
        try:
            await asyncio.wait_for(proc.wait(), timeout=0.5)
            return
        except TimeoutError:
            pass

    taskkill_exe = shutil.which("taskkill")
    if taskkill_exe is not None:
        with contextlib.suppress(OSError, TimeoutError):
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

    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            return
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(proc.wait(), timeout=0.5)


def _append_exit_footer(
    log_path: Path,
    final_status: str,
    exit_code: int | None,
    finished_at: datetime,
    prefix: str | None = None,
) -> None:
    note = f"{prefix}\n" if prefix else ""
    footer = (
        f"{note}\n[run {final_status}] exit_code={exit_code} "
        f"finished_at={finished_at.isoformat()}\n"
    )
    with log_path.open("a", encoding="utf-8") as log_handle:
        log_handle.write(footer)


async def _finalize_terminal_run(
    managed: _ManagedRun,
    final_status: Literal["completed", "failed", "killed", "timed_out"],
    exit_code: int | None,
    *,
    log_prefix: str | None = None,
) -> None:
    finished_at = datetime.now(UTC)
    with contextlib.suppress(OSError):
        await asyncio.to_thread(
            _append_exit_footer,
            managed.log_path,
            final_status,
            exit_code,
            finished_at,
            log_prefix,
        )
    managed.entity = managed.entity.model_copy(
        update={
            "status": final_status,
            "exit_code": exit_code,
            "finished_at": finished_at,
        }
    )
    _finished_runs.append(managed)
    managed.done_event.set()


async def _spawn_subprocess(
    python_exe: Path,
    entrypoint_path: Path,
    job_dir: Path,
    env: dict[str, str],
    log_path: Path,
    *,
    interactive: bool = False,
) -> tuple[asyncio.subprocess.Process, int | None]:
    win_job_handle: int | None = None
    stdin_mode = asyncio.subprocess.PIPE if interactive else asyncio.subprocess.DEVNULL
    log_handle = log_path.open("ab")
    try:
        if os.name == "nt":
            creationflags: int = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            proc = await asyncio.create_subprocess_exec(
                str(python_exe),
                str(entrypoint_path),
                cwd=str(job_dir),
                env=env,
                stdin=stdin_mode,
                stdout=log_handle,
                stderr=asyncio.subprocess.STDOUT,
                creationflags=creationflags,
            )
            win_job_handle = _create_and_assign_win_job(proc.pid)
        else:
            proc = await asyncio.create_subprocess_exec(
                str(python_exe),
                str(entrypoint_path),
                cwd=str(job_dir),
                env=env,
                stdin=stdin_mode,
                stdout=log_handle,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
    finally:
        if not log_handle.closed:
            log_handle.close()
    return proc, win_job_handle


def _activate_managed_run(
    managed: _ManagedRun,
    proc: asyncio.subprocess.Process,
    win_job_handle: int | None,
    timeout_seconds: int,
    *,
    interactive: bool = False,
) -> None:
    managed.process = proc
    managed.stdin = proc.stdin if interactive else None
    managed.win_job_handle = win_job_handle
    managed.entity = managed.entity.model_copy(
        update={
            "status": "running",
            "started_at": datetime.now(UTC),
        }
    )
    _active_runs[managed.entity.job_id] = managed
    managed.monitor_task = asyncio.create_task(_monitor_run(managed, timeout_seconds))


async def _dispatch_queued_runs_locked() -> None:
    if _shutting_down:
        return
    settings = get_settings()
    while _queued_runs and len(_active_runs) < settings.max_concurrent_executions:
        managed = _queued_runs.popleft()
        record = get_capability_record(managed.entity.capability_id)
        if record is None or record.dto.build_status != "ready":
            await _finalize_terminal_run(
                managed,
                "failed",
                None,
                log_prefix=(
                    f"[queue error] Capability '{managed.entity.capability_id}' is not ready."
                ),
            )
            continue

        python_exe, venv_bin = _resolve_python_executable(record)
        if record.uses_venv and not python_exe.is_file():
            await _finalize_terminal_run(
                managed,
                "failed",
                None,
                log_prefix=(
                    f"[queue error] Capability '{record.dto.id}' virtual environment is missing."
                ),
            )
            continue

        params_path = managed.job_dir / "params.json"
        env = _build_sanitized_env(managed.job_dir, params_path, venv_bin)
        try:
            proc, win_job_handle = await _spawn_subprocess(
                python_exe,
                record.entrypoint_path,
                managed.job_dir,
                env,
                managed.log_path,
                interactive=record.dto.interactive,
            )
        except OSError as exc:
            await _finalize_terminal_run(
                managed,
                "failed",
                None,
                log_prefix=f"[queue error] Failed to start capability subprocess: {exc}",
            )
            continue

        _activate_managed_run(
            managed,
            proc,
            win_job_handle,
            settings.execution_timeout_seconds,
            interactive=record.dto.interactive,
        )


async def _monitor_run(managed: _ManagedRun, timeout_seconds: int) -> None:
    proc = managed.process
    final_status: Literal["completed", "failed", "killed", "timed_out"] = "failed"
    exit_code: int | None = None

    try:
        if proc is not None:
            try:
                rc = await asyncio.wait_for(proc.wait(), timeout=timeout_seconds)
                if managed.kill_requested:
                    final_status = "killed"
                    exit_code = None
                else:
                    final_status = "completed" if rc == 0 else "failed"
                    exit_code = rc
            except TimeoutError:
                if managed.kill_requested:
                    final_status = "killed"
                    exit_code = None
                else:
                    _close_stdin_nonblocking(managed)
                    await _terminate_process_group(proc, managed.win_job_handle)
                    final_status = "timed_out"
                    exit_code = None
    except asyncio.CancelledError:
        _close_stdin_nonblocking(managed)
        if proc is not None and proc.returncode is None:
            await _terminate_process_group(proc, managed.win_job_handle)
        final_status = "killed"
        exit_code = None
    finally:
        _close_stdin_nonblocking(managed)
        if managed.win_job_handle is not None:
            _close_win_job(managed.win_job_handle)
            managed.win_job_handle = None
        async with _run_slot_lock:
            _active_runs.pop(managed.entity.job_id, None)
            await _finalize_terminal_run(managed, final_status, exit_code)
            await _dispatch_queued_runs_locked()


def _parse_schema_fields(
    parameters_schema: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], set[str]]:
    raw_props = parameters_schema.get("properties", {})
    props = raw_props if isinstance(raw_props, dict) else {}
    raw_required = parameters_schema.get("required", [])
    required_fields = (
        {str(item) for item in raw_required} if isinstance(raw_required, list) else set()
    )

    file_fields: dict[str, dict[str, Any]] = {}
    non_file_fields: dict[str, dict[str, Any]] = {}
    for key, value in props.items():
        field_name = str(key)
        prop_dict = value if isinstance(value, dict) else {}
        if prop_dict.get("format") == "file":
            file_fields[field_name] = prop_dict
        else:
            non_file_fields[field_name] = prop_dict

    return file_fields, non_file_fields, required_fields


@router.get("/api/runs", response_model=RunListResponseDTO)
async def list_runs() -> RunListResponseDTO:
    """List active, queued, and bounded finished runs sorted newest first."""
    settings = get_settings()
    all_entities = [managed.entity for managed in _active_runs.values()]
    all_entities.extend(managed.entity for managed in _queued_runs)
    all_entities.extend(managed.entity for managed in _finished_runs)
    all_entities.sort(
        key=lambda item: item.started_at or item.queued_at or datetime.min.replace(tzinfo=UTC),
        reverse=True,
    )
    return RunListResponseDTO(
        items=all_entities,
        active_count=len(_active_runs),
        max_concurrent=settings.max_concurrent_executions,
        queued_count=len(_queued_runs),
        max_queued=settings.max_queued_runs,
    )


@router.post(
    "/api/capabilities/{capability_id}/runs",
    response_model=RunEntity,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        404: {"model": ErrorResponse, "description": "Capability not found."},
        409: {
            "model": ErrorResponse,
            "description": "Capability is not ready or its virtual environment is missing.",
        },
        413: {
            "model": ErrorResponse,
            "description": "Uploaded file exceeds MAX_UPLOAD_SIZE_MB.",
        },
        422: {
            "model": ErrorResponse,
            "description": (
                "Invalid parameters JSON, schema validation failure, or invalid file upload."
            ),
        },
        429: {
            "model": ErrorResponse,
            "description": "Maximum concurrent executions and queue capacity reached.",
        },
        500: {
            "model": ErrorResponse,
            "description": "Failed to start capability subprocess.",
        },
    },
    openapi_extra={
        "requestBody": {
            "required": False,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "params": {
                                "type": "string",
                                "default": "{}",
                                "description": (
                                    "JSON-encoded object string matching the capability's "
                                    "non-file parameters_schema properties."
                                ),
                            }
                        },
                        "additionalProperties": {
                            "type": "string",
                            "format": "binary",
                            "description": (
                                "Optional file upload parts keyed by each schema property "
                                'declaring `"format": "file"`.'
                            ),
                        },
                    }
                }
            },
        }
    },
)
async def start_run(capability_id: str, request: Request) -> RunEntity:
    """Validate inputs, stage files, and spawn or queue an isolated capability subprocess."""
    record = get_capability_record(capability_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Capability '{capability_id.lower()}' not found.",
        )

    if record.dto.build_status != "ready":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Capability '{record.dto.id}' is not ready "
                f"(build_status='{record.dto.build_status}')."
            ),
        )

    python_exe, venv_bin = _resolve_python_executable(record)
    if record.uses_venv and not python_exe.is_file():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Capability '{record.dto.id}' virtual environment is missing; "
                "re-upload to rebuild."
            ),
        )

    settings = get_settings()
    if (
        len(_active_runs) >= settings.max_concurrent_executions
        and len(_queued_runs) >= settings.max_queued_runs
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Maximum concurrent executions ({settings.max_concurrent_executions}) "
                f"and queue capacity ({settings.max_queued_runs}) reached."
            ),
        )

    form = await request.form()
    raw_params_str: str | None = None
    uploaded_files: dict[str, StarletteUploadFile] = {}
    raw_form_strings: dict[str, str] = {}

    for key, value in form.multi_items():
        if key == "params":
            if isinstance(value, StarletteUploadFile):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="'params' must be a JSON string field, not a file.",
                )
            if raw_params_str is not None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Duplicate 'params' form field.",
                )
            raw_params_str = str(value)
        elif isinstance(value, StarletteUploadFile):
            if key in uploaded_files:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Multiple files provided for field '{key}'.",
                )
            uploaded_files[key] = value
        else:
            raw_form_strings[key] = str(value)

    params_text = "{}" if raw_params_str is None else raw_params_str
    try:
        decoded_params = json.loads(params_text)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid JSON in 'params': {exc.msg}.",
        ) from exc

    if not isinstance(decoded_params, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="'params' must decode to a JSON object.",
        )

    file_fields, non_file_fields, required_fields = _parse_schema_fields(
        record.dto.parameters_schema
    )

    for field_name in file_fields:
        _validate_file_field_name(field_name)

    for key in uploaded_files:
        if key not in file_fields:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Undeclared file upload field '{key}'.",
            )

    for key in raw_form_strings:
        if key in file_fields:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Field '{key}' expects a file upload, not a text value.",
            )

    for field_name in file_fields:
        if field_name in decoded_params and decoded_params[field_name] is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"File field '{field_name}' must be uploaded as multipart file, "
                    "not in 'params'."
                ),
            )
        if field_name in required_fields and field_name not in uploaded_files:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Missing required file field '{field_name}'.",
            )

    max_upload_bytes = settings.max_upload_size_mb * 1024 * 1024
    staged_uploads: dict[str, tuple[str, bytes]] = {}
    for field_name, upload in uploaded_files.items():
        _validate_file_field_name(field_name)
        sanitized = _sanitize_filename(upload.filename)
        if not sanitized:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid or empty filename for file field '{field_name}'.",
            )
        payload = await _read_upload_bounded(upload, max_upload_bytes)
        staged_uploads[field_name] = (sanitized, payload)

    non_file_input = {k: v for k, v in decoded_params.items() if k in non_file_fields}
    params_model = _build_params_model(record.dto.id, non_file_fields, required_fields)
    try:
        validated_model = params_model.model_validate(non_file_input)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=json.loads(exc.json()),
        ) from exc

    validated_params: dict[str, Any] = validated_model.model_dump(exclude_none=True)

    async with _run_slot_lock:
        slot_available = len(_active_runs) < settings.max_concurrent_executions
        if not slot_available and len(_queued_runs) >= settings.max_queued_runs:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Maximum concurrent executions ({settings.max_concurrent_executions}) "
                    f"and queue capacity ({settings.max_queued_runs}) reached."
                ),
            )

        job_id = f"run_{uuid.uuid4().hex[:12]}"
        while job_id in _active_runs or _get_queued_run(job_id) is not None:
            job_id = f"run_{uuid.uuid4().hex[:12]}"

        job_dir = settings.data_dir / "runs" / job_id
        input_dir = job_dir / "input"
        output_dir = job_dir / "output"
        logs_dir = settings.data_dir / "logs"
        log_path = logs_dir / f"{job_id}.log"

        resolved_input_dir = input_dir.resolve()
        for field_name, (sanitized_name, _) in staged_uploads.items():
            _validate_file_field_name(field_name)
            dest_path = (input_dir / field_name / sanitized_name).resolve()
            if not dest_path.is_relative_to(resolved_input_dir):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Invalid file staging path for '{field_name}'.",
                )

        win_job_handle: int | None = None
        proc: asyncio.subprocess.Process | None = None
        try:
            input_dir.mkdir(parents=True, exist_ok=True)
            output_dir.mkdir(parents=True, exist_ok=True)
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_path.touch()

            for field_name, (sanitized_name, content_bytes) in staged_uploads.items():
                field_dir = input_dir / field_name
                dest_path = (field_dir / sanitized_name).resolve()
                if not dest_path.is_relative_to(resolved_input_dir):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"Invalid file staging path for '{field_name}'.",
                    )
                field_dir.mkdir(parents=True, exist_ok=True)
                dest_path.write_bytes(content_bytes)
                validated_params[field_name] = f"input/{field_name}/{sanitized_name}"

            params_path = job_dir / "params.json"
            params_path.write_text(json.dumps(validated_params, indent=2), encoding="utf-8")

            if slot_available:
                env = _build_sanitized_env(job_dir, params_path, venv_bin)
                try:
                    proc, win_job_handle = await _spawn_subprocess(
                        python_exe,
                        record.entrypoint_path,
                        job_dir,
                        env,
                        log_path,
                        interactive=record.dto.interactive,
                    )
                except OSError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail=f"Failed to start capability subprocess: {exc}",
                    ) from exc

                entity = RunEntity(
                    job_id=job_id,
                    capability_id=record.dto.id,
                    status="running",
                    interactive=record.dto.interactive,
                    exit_code=None,
                    queued_at=None,
                    started_at=datetime.now(UTC),
                    finished_at=None,
                )
                managed = _ManagedRun(
                    entity=entity,
                    job_dir=job_dir,
                    log_path=log_path,
                )
                _activate_managed_run(
                    managed,
                    proc,
                    win_job_handle,
                    settings.execution_timeout_seconds,
                    interactive=record.dto.interactive,
                )
            else:
                entity = RunEntity(
                    job_id=job_id,
                    capability_id=record.dto.id,
                    status="queued",
                    interactive=record.dto.interactive,
                    exit_code=None,
                    queued_at=datetime.now(UTC),
                    started_at=None,
                    finished_at=None,
                )
                managed = _ManagedRun(
                    entity=entity,
                    job_dir=job_dir,
                    log_path=log_path,
                )
                _queued_runs.append(managed)
        except BaseException:
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(BaseException):
                    await _terminate_process_group(proc, win_job_handle)
            if win_job_handle is not None:
                _close_win_job(win_job_handle)
            shutil.rmtree(job_dir, ignore_errors=True)
            log_path.unlink(missing_ok=True)
            raise

    return managed.entity


@router.get(
    "/api/runs/{job_id}",
    response_model=RunEntity,
    responses={404: {"model": ErrorResponse, "description": "Run not found."}},
)
async def get_run(job_id: str) -> RunEntity:
    """Return status, timestamps, and exit code for a run."""
    managed = _get_run(job_id)
    if managed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run '{job_id}' not found.",
        )
    return managed.entity


@router.delete(
    "/api/runs/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        404: {"model": ErrorResponse, "description": "Run not found."},
        409: {
            "model": ErrorResponse,
            "description": "Run has already finished or is already terminating.",
        },
    },
)
async def kill_run(job_id: str) -> Response:
    """Cancel a queued job or terminate a running job's process group cleanly."""
    async with _run_slot_lock:
        managed = _active_runs.get(job_id)
        if managed is None:
            queued = _pop_queued_run(job_id)
            if queued is not None:
                await _finalize_terminal_run(queued, "killed", None)
                return Response(status_code=status.HTTP_204_NO_CONTENT)
            if _get_finished_run(job_id) is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Run '{job_id}' has already finished.",
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Run '{job_id}' not found.",
            )

    if managed.kill_requested:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run '{job_id}' is already terminating.",
        )

    if managed.process is not None and managed.process.returncode is not None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(managed.done_event.wait(), timeout=1.0)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run '{job_id}' has already finished.",
        )

    managed.kill_requested = True
    _close_stdin_nonblocking(managed)
    if managed.process is not None:
        await _terminate_process_group(managed.process, managed.win_job_handle)

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(managed.done_event.wait(), timeout=2.0)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _check_stdin_ready(managed: _ManagedRun, job_id: str) -> asyncio.StreamWriter:
    if managed.entity.status == "queued":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run '{job_id}' is still queued.",
        )
    if (
        managed.done_event.is_set()
        or managed.entity.status != "running"
        or managed.kill_requested
        or (managed.process is not None and managed.process.returncode is not None)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run '{job_id}' has already finished.",
        )
    if not managed.entity.interactive:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run '{job_id}' does not have interactive stdin enabled.",
        )
    if managed.stdin_closed or managed.stdin is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Stdin for run '{job_id}' is already closed.",
        )
    return managed.stdin


@router.post(
    "/api/runs/{job_id}/stdin",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        404: {"model": ErrorResponse, "description": "Run not found."},
        409: {
            "model": ErrorResponse,
            "description": "Run is queued/finished, non-interactive, or stdin pipe is closed.",
        },
        422: {
            "model": ErrorResponse,
            "description": "Stdin payload invalid or exceeds 64 KiB limit.",
        },
    },
)
async def send_run_stdin(job_id: str, payload: RunStdinRequest) -> Response:
    """Write line-terminated UTF-8 input or EOF to an active interactive run's stdin."""
    managed = _get_run(job_id)
    if managed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run '{job_id}' not found.",
        )

    raw = payload.input.replace("\r\n", "\n")
    wire_text = "" if payload.eof and not raw else (raw if raw.endswith("\n") else f"{raw}\n")
    encoded = wire_text.encode("utf-8")
    if len(encoded) > _MAX_STDIN_BYTES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Stdin payload exceeds maximum size ({_MAX_STDIN_BYTES} bytes).",
        )

    async with managed.stdin_lock:
        stdin_writer = _check_stdin_ready(managed, job_id)
        try:
            if encoded:
                stdin_writer.write(encoded)
                await stdin_writer.drain()
        except (BrokenPipeError, ConnectionResetError, OSError, RuntimeError, ValueError) as exc:
            _close_stdin_nonblocking(managed)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Run '{job_id}' stdin pipe is closed.",
            ) from exc

        if payload.eof:
            _close_stdin_nonblocking(managed)

    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _stream_log_events(managed: _ManagedRun) -> AsyncIterator[str]:
    offset = 0
    buffer = b""
    idle_ticks = 0
    idle_elapsed = 0.0

    if managed.entity.status == "queued" and not managed.done_event.is_set():
        yield ": queued\n\n"

    while True:
        chunk = b""
        if managed.log_path.is_file():
            with managed.log_path.open("rb") as handle:
                handle.seek(offset)
                chunk = handle.read()
        if chunk:
            idle_elapsed = 0.0
            offset += len(chunk)
            buffer += chunk
            idle_ticks = 0
            while b"\n" in buffer:
                raw_line, buffer = buffer.split(b"\n", 1)
                text_line = raw_line.rstrip(b"\r").decode("utf-8", errors="replace")
                yield f"data: {text_line}\n\n"
        elif buffer:
            idle_ticks += 1
            if idle_ticks >= _PARTIAL_LINE_FLUSH_TICKS:
                text_line = buffer.rstrip(b"\r").decode("utf-8", errors="replace")
                buffer = b""
                idle_ticks = 0
                yield f"data: {text_line}\n\n"

        if managed.done_event.is_set():
            if managed.log_path.is_file():
                with managed.log_path.open("rb") as handle:
                    handle.seek(offset)
                    tail = handle.read()
                if tail:
                    offset += len(tail)
                    buffer += tail
                    while b"\n" in buffer:
                        raw_line, buffer = buffer.split(b"\n", 1)
                        text_line = raw_line.rstrip(b"\r").decode("utf-8", errors="replace")
                        yield f"data: {text_line}\n\n"
            if buffer:
                text_line = buffer.rstrip(b"\r").decode("utf-8", errors="replace")
                yield f"data: {text_line}\n\n"

            entity = managed.entity
            final_status: Literal["completed", "failed", "killed", "timed_out"]
            if entity.status != "queued" and entity.status != "running":
                final_status = entity.status
            else:
                final_status = "failed"
            exit_payload = RunExitEventDTO(
                status=final_status,
                exit_code=entity.exit_code,
                finished_at=entity.finished_at or datetime.now(UTC),
            )
            yield f"event: exit\ndata: {exit_payload.model_dump_json()}\n\n"
            break

        await asyncio.sleep(_SSE_POLL_INTERVAL_SECONDS)
        idle_elapsed += _SSE_POLL_INTERVAL_SECONDS
        if idle_elapsed >= _SSE_KEEPALIVE_SECONDS:
            idle_elapsed = 0.0
            yield ": keepalive\n\n"


@router.get(
    "/api/runs/{job_id}/stream",
    responses={
        200: {
            "description": (
                "Server-Sent Events (`text/event-stream`) tailing the run log from byte 0. "
                "Emits `data: <line>` message events, `: queued` / `: keepalive` comments, "
                "and a terminal `event: exit` whose `data` JSON matches `RunExitEventDTO`."
            ),
            "content": {
                "text/event-stream": {
                    "schema": {
                        "oneOf": [
                            {
                                "type": "string",
                                "description": (
                                    "Default SSE message event payload (`data: <line>`)."
                                ),
                            },
                            {"$ref": "#/components/schemas/RunExitEventDTO"},
                        ]
                    }
                }
            },
        },
        404: {"model": ErrorResponse, "description": "Run not found."},
    },
)
async def stream_run_log(job_id: str) -> StreamingResponse:
    """Stream live and historical log lines from byte 0 via SSE."""
    managed = _get_run(job_id)
    if managed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run '{job_id}' not found.",
        )
    return StreamingResponse(
        _stream_log_events(managed),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/api/runs/{job_id}/log",
    responses={
        200: {
            "description": "Plain-text execution log.",
            "content": {"text/plain": {"schema": {"type": "string"}}},
        },
        404: {"model": ErrorResponse, "description": "Run or log file not found."},
    },
)
async def get_run_log(job_id: str, download: bool = False) -> FileResponse:
    """Serve the plain-text log file for a run."""
    managed = _get_run(job_id)
    if managed is None or not managed.log_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Log for run '{job_id}' not found.",
        )
    if download:
        return FileResponse(
            path=managed.log_path,
            media_type="text/plain; charset=utf-8",
            filename=f"{job_id}.log",
        )
    return FileResponse(
        path=managed.log_path,
        media_type="text/plain; charset=utf-8",
    )


@router.get(
    "/api/runs/{job_id}/artifacts",
    response_model=list[ArtifactItemDTO],
    responses={404: {"model": ErrorResponse, "description": "Run not found."}},
)
async def list_run_artifacts(job_id: str) -> list[ArtifactItemDTO]:
    """Recursively list files inside the run's output/ directory."""
    managed = _get_run(job_id)
    if managed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run '{job_id}' not found.",
        )

    output_dir = managed.job_dir / "output"
    if not output_dir.is_dir():
        return []

    resolved_output = output_dir.resolve()
    items: list[ArtifactItemDTO] = []
    for entry in output_dir.rglob("*"):
        if (
            entry.is_file()
            and not entry.is_symlink()
            and entry.resolve().is_relative_to(resolved_output)
        ):
            items.append(
                ArtifactItemDTO(
                    path=entry.relative_to(output_dir).as_posix(),
                    size_bytes=entry.stat().st_size,
                )
            )
    items.sort(key=lambda item: item.path)
    return items


@router.get(
    "/api/runs/{job_id}/artifacts/{artifact_path:path}",
    responses={
        200: {
            "description": "Downloaded artifact file.",
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        },
        400: {"model": ErrorResponse, "description": "Invalid artifact path or path traversal."},
        404: {"model": ErrorResponse, "description": "Run or artifact not found."},
    },
)
async def download_run_artifact(job_id: str, artifact_path: str) -> FileResponse:
    """Download an output artifact after validating against path traversal."""
    managed = _get_run(job_id)
    if managed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run '{job_id}' not found.",
        )

    if not artifact_path or "\x00" in artifact_path or artifact_path.startswith(("/", "\\")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid artifact path.",
        )

    posix_parts = PurePosixPath(artifact_path.replace("\\", "/")).parts
    if ".." in posix_parts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path traversal is not allowed.",
        )

    output_dir = (managed.job_dir / "output").resolve()
    candidate = (output_dir / artifact_path).resolve()
    if not candidate.is_relative_to(output_dir) or candidate == output_dir:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path traversal is not allowed.",
        )

    if not candidate.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Artifact '{artifact_path}' not found.",
        )

    return FileResponse(path=candidate, filename=candidate.name)
