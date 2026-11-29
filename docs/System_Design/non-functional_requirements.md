# Non-Functional Requirements (NFR): Capability Launcher

## 1. Isolation & Fault Tolerance
- **API Availability**: Script crashes, unhandled exceptions, `sys.exit()`, or segfaults must never degrade the FastAPI host process.
- **Dependency Isolation**: Capabilities with `requirements.txt` run in dedicated `venv`s; stdlib-only capabilities run directly with `sys.executable`.
- **Process & Workspace Isolation**: Subprocesses run via `asyncio.create_subprocess_exec` (no shell interpolation, `stdin=DEVNULL` by default or `stdin=PIPE` when opt-in `interactive=True`, `start_new_session=True`, `cwd` scoped to `<job_dir>`). Killing or timing out a run terminates its process group (`os.killpg`, `SIGTERM` → `SIGKILL`) and closes `stdin` non-blockingly in **< 1 second** with zero zombies.

## 2. Minimal UI & Native Footprint
- **Dependency-Light Frontend**: Plain CSS, native `fetch`/`FormData`/`EventSource`, HTML5 validation, hash routing, `<dialog>`/`<details>`, and `window.confirm`—no router, UI kit, or state libraries.
- **Unbuffered Output**: Subprocesses run with `PYTHONUNBUFFERED=1` and append output directly to `<DATA_DIR>/logs/<job_id>.log` for SSE tailing.

## 3. Zero-Config Portability
- **Out-of-the-Box Startup**: No external databases, cloud accounts, or mandatory `.env` files. Seeded stdlib-only example capabilities ensure offline first-boot readiness.

## 4. Guardrails & Retention
- **Concurrency & Timeouts**: Enforce `MAX_CONCURRENT_EXECUTIONS` with bounded FIFO queueing (`MAX_QUEUED_RUNS`, `429` when both are full) and `EXECUTION_TIMEOUT_SECONDS` (measured from `started_at`).
- **Path & Archive Safety**: Validate resolved paths (`Path.resolve().is_relative_to(...)`), reject symlinks, and enforce zip-bomb bounds (`100 MiB` uncompressed, `1000` entries) and `MAX_UPLOAD_SIZE_MB`.
- **Input Validation**: Validate parameters natively via Pydantic `create_model` before spawning; never interpolate user inputs into shell commands.
- **Bounded Retention**: Cap finished runs in memory (`collections.deque(maxlen=MAX_FINISHED_RUNS)`) and prune prior-lifecycle `logs/` and `runs/` on startup.
