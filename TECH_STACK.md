# Technology Stack — Capability Launcher

- **Topology & Runtime**
  - Single Linux container serving FastAPI + built React static assets (`StaticFiles` + SPA fallback)
  - Local `/data` volume (`DATA_DIR`) for uploaded `package.zip` + extracted files, per-capability `venv`s (when `requirements.txt` is non-empty), `.log` files, and job `input/` + `output/` directories
  - Zero external services, databases, brokers, container daemons, or auth; runs without `.env`

- **Backend**
  - **Runtime & Validation:** Python 3.12+, FastAPI, Pydantic v2 (`backend/app/schemas.py`, `docs/contracts/schemas.py`), dynamic `pydantic.create_model` runtime param validation, stdlib `zipfile` + `pathlib`
  - **Serving & Streaming:** Native FastAPI `FileResponse` (`.zip` export, `.log`, artifacts), `StreamingResponse` SSE (`GET /api/runs/{job_id}/stream`), and `/docs` / `/openapi.json`
  - **State:** In-memory catalog `dict` (`id.lower()`) scanned from `manifest.json` files on startup; in-memory run `dict` + `collections.deque(maxlen=MAX_FINISHED_RUNS)` (no SQL database, no `metadata.json`)
  - **Isolation & Execution:** Per-capability `venv` + `pip` when `requirements.txt` is non-empty (stdlib-only capabilities run with `sys.executable`); `asyncio.create_subprocess_exec` (`cwd=job_dir`, `start_new_session=True`, `stdin=DEVNULL` or `stdin=PIPE` when `interactive=True`, no shell interpolation, `PYTHONUNBUFFERED=1`, `CAPABILITY_PARAMS_FILE`); `asyncio.wait_for` timeout + `os.killpg` / Win32 Job Object (`< 1 s`)
  - **Concurrency:** `MAX_CONCURRENT_EXECUTIONS=5` with bounded FIFO queue (`MAX_QUEUED_RUNS=50`; `429` when both are full)

- **Frontend**
  - **Core:** React + TypeScript (`frontend/src/types.ts` from `/openapi.json`), Vite, plain CSS (no heavy UI kits)
  - **Transport & State:** Browser-native `fetch`, `FormData`, `EventSource` (SSE with native auto-reconnect), and client-side `Array.prototype.filter`
  - **UI Capabilities:** Hash routing (`#/`, `#/capabilities/:id`, `#/capabilities/:id/runs/:jobId`), native HTML5 + flat `schema.properties` form renderer, plain `<pre>` log viewer

- **Package Contract & Config**
  - **Capability `.zip`:** Root `manifest.json` (or single wrapper folder) + Python `entrypoint` + optional `requirements.txt` (`interactive: true` opts into writable `stdin`)
  - **Env Vars (optional):** `DATA_DIR` (`/data`), `MAX_CONCURRENT_EXECUTIONS` (`5`), `MAX_QUEUED_RUNS` (`50`), `EXECUTION_TIMEOUT_SECONDS` (`1800`), `BUILD_TIMEOUT_SECONDS` (`300`), `MAX_UPLOAD_SIZE_MB` (`50`), `MAX_FINISHED_RUNS` (`500`), `LOG_LEVEL` (`INFO`), `CORS_ORIGINS` (`""`), `HOST` (`0.0.0.0`), `PORT` (`8000`), `SEED_TEST_EXAMPLES` (`true`)
