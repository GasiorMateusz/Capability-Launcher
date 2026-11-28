# Technology Stack — Capability Launcher

- **Topology & Runtime**
  - Single Linux container serving FastAPI + built React static assets (`StaticFiles` + SPA fallback)
  - Local `/data` volume (`DATA_DIR`) for uploaded `package.zip` + extracted files, per-capability `venv`s (when `requirements.txt` is non-empty), `.log` files, and job `input/` + `output/` directories
  - Zero external services, databases, brokers, container daemons, or auth; runs without `.env`

- **Backend**
  - **Runtime & Validation:** Python 3.12+, FastAPI, Pydantic v2 (`docs/contracts/schemas.py`), `jsonschema` (runtime param validation), stdlib `zipfile` + `pathlib`
  - **Serving & Streaming:** Native FastAPI `FileResponse` (`.zip` export, `.log`, artifacts) and `StreamingResponse` SSE (`GET /api/runs/{job_id}/stream`) tailing `<DATA_DIR>/logs/<job_id>.log`
  - **State:** In-memory catalog `dict` (`id.lower()`) scanned from `manifest.json` files on startup; in-memory run `dict` + `collections.deque(maxlen=MAX_FINISHED_RUNS)` (no SQL database, no `metadata.json`)
  - **Isolation & Execution:** Per-capability `venv` + `pip` when `requirements.txt` is non-empty (stdlib-only capabilities run with `sys.executable`); `asyncio.create_subprocess_exec` (`cwd=job_dir`, `start_new_session=True`, `stdin=DEVNULL`, no shell interpolation, `PYTHONUNBUFFERED=1`, `CAPABILITY_PARAMS_FILE`); `asyncio.wait_for` timeout + `os.killpg` (`SIGTERM` → `SIGKILL` in `< 1 s`)
  - **Concurrency:** `MAX_CONCURRENT_EXECUTIONS=5` (`429` immediately when full)

- **Frontend**
  - **Core:** React + TypeScript (`docs/contracts/types.ts`), Vite, plain CSS / CSS Modules (no heavy UI kits)
  - **Transport & State:** Browser-native `fetch`, `FormData`, `EventSource` (SSE with native auto-reconnect), and client-side `Array.prototype.filter`
  - **UI Capabilities:** Client-side routing (`/`, `/capabilities/:id`, `/capabilities/:id/runs/:jobId`), native HTML5 + flat `schema.properties` form renderer, plain `<pre>` log viewer

- **Package Contract & Config**
  - **Capability `.zip`:** Root `manifest.json` + Python `entrypoint` + optional `requirements.txt` (non-interactive execution via `params.json`)
  - **Env Vars (optional):** `DATA_DIR` (`/data`), `MAX_CONCURRENT_EXECUTIONS` (`5`), `EXECUTION_TIMEOUT_SECONDS` (`1800`), `BUILD_TIMEOUT_SECONDS` (`300`), `MAX_UPLOAD_SIZE_MB` (`50`), `MAX_FINISHED_RUNS` (`500`), `LOG_LEVEL` (`INFO`)
