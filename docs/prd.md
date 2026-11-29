# Product Requirements Document (PRD) - Capability Launcher

## 1. Product Overview

Capability Launcher is a self-hosted web platform for engineering and operations teams to manage, distribute, and execute independent Python automation, analysis, and utility scripts (**capabilities**) without local CLI setups or tribal knowledge.

- **Deployment & Storage**: Single Linux container (Python `>= 3.12`) running a Python FastAPI backend (REST + SSE under `/api`, serving the built React UI via `StaticFiles(..., html=True)` with hash routing) backed by a persistent `/data` (`DATA_DIR`) volume for capability packages, `venv`s (when dependencies are declared), `.log` files, and job `input/`/`output/` directories.
- **Package Contract**: Capabilities are `.zip` archives containing `manifest.json` at the archive root (with a flat JSON Schema object for inputs), an optional `requirements.txt`, the Python `entrypoint` script, and optional helper/asset files.
- **Isolation**: Each capability with non-empty `requirements.txt` runs in its own Python `venv` (stdlib-only capabilities run directly with `sys.executable`), and every run executes in an isolated job workspace so conflicting dependencies and script crashes never affect other capabilities or the FastAPI host.

## 2. User Problem

Teams maintaining internal Python scripts face recurring bottlenecks:
- **Onboarding & discovery**: New members struggle to find scripts, required arguments, and CLI invocations.
- **Dependency conflicts**: Incompatible package versions make shared local Python environments fragile.
- **No self-service UI**: CLI scripts lack standardized parameter forms, pre-run validation, and browser-accessible live output streaming.
- **Poor observability & artifact handling**: Terminal output vanishes on close, teammates cannot monitor or abort long runs, and output files scatter across local machines.
- **Setup overhead**: Internal tools often demand external databases, cloud accounts, or mandatory `.env` configuration.

## 3. Functional Requirements

### 3.1 Startup, Health & Configuration
- **No authentication required**: Designed as an internal prototype on a trusted network; all UI, API, and SSE endpoints are directly accessible without tokens or login.
- **Zero-config startup**: Runtime limits (`DATA_DIR=/data`, `MAX_CONCURRENT_EXECUTIONS=5`, `MAX_QUEUED_RUNS=50`, `EXECUTION_TIMEOUT_SECONDS=1800`, `BUILD_TIMEOUT_SECONDS=300`, `MAX_UPLOAD_SIZE_MB=50`, `MAX_FINISHED_RUNS=500`, `LOG_LEVEL=INFO`, `CORS_ORIGINS=""`, `HOST=0.0.0.0`, `PORT=8000`, `SEED_TEST_EXAMPLES=true`) have built-in defaults with an optional `.env` / `.env.example`.
- **Health, seed data & boot cleanup**: `GET /api/health` returns `200 OK` (`{"status": "ok"}`). On startup, prune orphaned `<DATA_DIR>/logs` and `<DATA_DIR>/runs` from prior lifecycles, and if `<DATA_DIR>/capabilities/` has no capability directories, seed 2 stdlib-only example capabilities (`hello-world`, `text-stats`) plus valid sample packages from `test/packages/` when `SEED_TEST_EXAMPLES=true`.

### 3.2 Capability Discovery, Inspection & Export
- **Catalog landing view**: Lists capabilities (sorted by `updated_at` descending) alongside active and recent finished runs, with client-side keyword/tag filtering.
- **Detail inspection**: Displays metadata, parameter schema, and build status (`Building`, `Ready`, or `Build Failed` with `pip` `stderr`). Non-`Ready` capabilities cannot be executed.
- **Export**: Download the stored `package.zip` directly via `FileResponse`.

### 3.3 Capability Upload, Validation & Lifecycle Management
- **Sync upload validation**: Uploading a `.zip` synchronously verifies archive safety (size limit, no path traversal, symlinks, or zip bombs), valid root `manifest.json` (`id` normalized to lowercase), and presence of `entrypoint`. Invalid uploads fail synchronously (`400`/`413`/`422`) with zero leftover files in `<DATA_DIR>`.
- **Async `venv` provisioning**: Post-validation, the server extracts the package and wipes any prior `venv` for that ID. Stdlib-only capabilities become `Ready` immediately (`sys.executable`); otherwise a `venv` is created and `pip install -r requirements.txt` runs asynchronously (`Building` → `Ready` or `Build Failed` with `pip` `stderr`).
- **Update & deletion safety**: Re-uploads overwrite and rebuild in place; both updates and deletions return `409 Conflict` while runs are `running` or `queued`, or while `build_status` is `building`.

### 3.4 Execution, Concurrency & Observability
- **Parameter forms & validation**: Auto-generated from flat `manifest.json` `parameters_schema` properties using HTML5 client validation and native Pydantic `create_model` server validation. Uploaded files stage into `<job_dir>/input/<field>/<filename>` and validated parameters are passed via `CAPABILITY_PARAMS_FILE` (`<job_dir>/params.json`) in a sanitized environment (`cwd=<job_dir>`, `stdin=DEVNULL` by default or `stdin=PIPE` when `manifest.json` sets `"interactive": true`, no host `.env` leaks).
- **Concurrency cap & bounded queue**: Active runs are capped by `MAX_CONCURRENT_EXECUTIONS` with a bounded FIFO background queue (`MAX_QUEUED_RUNS`, default `50`; `0` disables queueing). Requests return `202 Accepted` (`status: "running"` or `"queued"`), and `429 Too Many Requests` only when both execution slots and queue capacity are full.
- **Decoupled live streaming & interactive stdin**: Jobs survive browser disconnects, stream `stdout`/`stderr` into `<DATA_DIR>/logs/<job_id>.log`, and are tailed by the UI via native `EventSource` SSE (`GET /api/runs/{job_id}/stream`, including while `queued` and with prompt flushing for partial lines without a trailing newline). Capabilities with `"interactive": true` accept line-terminated UTF-8 input and explicit EOF via `POST /api/runs/{job_id}/stdin`.
- **Cancellation, timeout & retention**: Active or queued runs can be killed/cancelled via `DELETE /api/runs/{job_id}`, and running executions are bounded by `EXECUTION_TIMEOUT_SECONDS` (measured from `started_at`). Full logs and `output/` artifacts remain downloadable for the active server lifecycle; in-memory finished runs are bounded by `MAX_FINISHED_RUNS` and cleaned up on restart.

## 4. Scope & References

Implementation covers package management, isolated execution, interactive `stdin` for opt-in capabilities, bounded background job queueing, and dynamic UI interaction for internal teams. Authentication and authorization are out of scope. See [api-plan.md](System_Design/api-plan.md), [api-guide.md](api-guide.md), [ui-plan.md](System_Design/ui-plan.md), and [non-functional_requirements.md](System_Design/non-functional_requirements.md) for system design, external API usage, and operational constraints.
