# REST API Plan

## 1. Resources

| Resource | Backing Store | Scope |
| :--- | :--- | :--- |
| **Health** | In-memory + `<DATA_DIR>` check | Liveness/readiness (`GET /api/health`). |
| **Capabilities** | In-memory dict (`id.lower()`) + `<DATA_DIR>/capabilities/<id>/` | Stored `package.zip` + extracted files (root `manifest.json`, optional `requirements.txt`, Python `entrypoint`, helpers/assets), in-memory `build_status`/`build_error`, optional `venv`. |
| **Runs** | In-memory (`dict` + `deque(maxlen=500)`) + `<DATA_DIR>/runs/<job_id>/` | Active/finished executions, concurrency cap, `input/`/`output/` staging, `params.json`. |
| **Run Stream** | `<DATA_DIR>/logs/<job_id>.log` (SSE) | One-way `StreamingResponse` (`text/event-stream`) tailing the job's `.log` file from byte 0. |
| **Run Logs** | `<DATA_DIR>/logs/*.log` | Plain-text execution log written live as output arrives (served via `FileResponse`). |
| **Run Artifacts** | `<DATA_DIR>/runs/<job_id>/output/` | Downloadable output files (served via `FileResponse`). |

---

## 2. Endpoints

All timestamps are UTC ISO-8601. No authentication is required (internal prototype). All API routes are prefixed with `/api`.

- **Error Contract:** Standard FastAPI `HTTPException` / validation responses (`ErrorResponse`: `{"detail": "<message>" | [...]}`; framework-level 422s may also emit `HTTPValidationError`).
- **UI Hosting & CORS:** FastAPI mounts the built React static bundle at `/` via `StaticFiles(..., html=True)` after `/api` routes (hash routing `#/` avoids custom SPA fallback routing), with optional `CORS_ORIGINS` for local Vite dev.
- **OpenAPI & TypeScript Types:** FastAPI exposes `/openapi.json`, `/docs` (Swagger UI), and `/redoc` from `backend/app/schemas.py` (including `ErrorResponse`, `RunExitEventDTO`, and the `multipart/form-data` `requestBody` schema on `POST /api/capabilities/{id}/runs`). Generate frontend client types via `python scripts/generate_types.py` (`openapi-typescript`). For external integration examples, see [docs/api-guide.md](../api-guide.md).

### 2.1 Health

#### `GET /api/health`
- **Purpose:** Verify API and `<DATA_DIR>` readiness.
- **Response (`200 OK`):** `{"status": "ok"}`
- **Errors:** `503 Service Unavailable` (`<DATA_DIR>` unreachable/unwritable).

---

### 2.2 Capabilities

#### `GET /api/capabilities`
- **Purpose:** Return the full in-memory catalog (`list[CapabilityDTO]`) sorted by `updated_at` descending (filtering/search runs client-side in React).
- **Response (`200 OK`):**
  ```json
  [{
    "id": "csv-cleaner", "title": "CSV Cleaner", "description": "...", "author": "data-eng",
    "entrypoint": "main.py", "interactive": false, "tags": ["etl", "csv"], "version": "1.0.0",
    "build_status": "ready", "build_error": null,
    "parameters_schema": {"type": "object", "properties": {"input_file": {"type": "string", "format": "file"}}, "required": ["input_file"]},
    "updated_at": "2026-11-28T10:00:00Z"
  }]
  ```

#### `GET /api/capabilities/{id}`
- **Purpose:** Inspect a single `CapabilityDTO` (`{id}` normalized with `.lower()`).
- **Response (`200 OK`):** Single `CapabilityDTO` object.
- **Errors:** `404` (`Capability '<id>' not found.`).

#### `POST /api/capabilities`
- **Purpose:** Upload or update `.zip` (`multipart/form-data` field `file`). Synchronously validates archive (size, no path traversal, symlinks, or zip bombs), `manifest.json` at the root (or inside a single top-level wrapper folder, which is stripped on extraction; `id` normalized to `id.lower()`), and `entrypoint` file presence. Rejects updates with `409` if runs are `running` or `queued` or `build_status == "building"`; otherwise saves `package.zip` + extracted files, wipes any previous `venv`, and either marks `ready` immediately (if no non-comment requirements) or starts an async `venv` build (letting `pip` validate `requirements.txt`).
- **Response (`201 Created` new / `200 OK` update):** `CapabilityDTO` with `build_status: "ready"` (stdlib-only) or `"building"` (async `pip` install).
- **Errors:**
  - `400 Bad Request` — Invalid `.zip`, path traversal (`../` or absolute), symlinks, zip-bomb threshold exceeded (`> 100 MiB` uncompressed or `> 1000` entries), or missing root `manifest.json`.
  - `409 Conflict` — Active `running` or `queued` jobs exist for this capability ID, or capability is currently `building`.
  - `413 Payload Too Large` — Exceeds `MAX_UPLOAD_SIZE_MB` (default `50`).
  - `422 Unprocessable Entity` — `manifest.json` JSON/schema/ID error, invalid `parameters_schema` (non-object), or missing `entrypoint` file.
  - *(All `400`/`409`/`413`/`422` failures leave zero partial files in `<DATA_DIR>` or catalog state.)*

#### `DELETE /api/capabilities/{id}`
- **Purpose:** Remove capability from catalog and delete its directory and `venv` from `<DATA_DIR>`.
- **Response:** `204 No Content`.
- **Errors:** `404`, `409 Conflict` (active `running` or `queued` jobs exist or capability is `building`).

#### `GET /api/capabilities/{id}/export`
- **Purpose:** Download the stored `package.zip` directly via FastAPI `FileResponse`.
- **Response (`200 OK`):** `FileResponse` (`application/zip`, `filename="<id>.zip"`).
- **Errors:** `404`.

---

### 2.3 Runs (Execution, Streaming & Artifacts)

#### `GET /api/runs`
- **Purpose:** List global runs (`queued`, `running`, `completed`, `failed`, `killed`, `timed_out`) sorted newest first, with active and queue capacity summary (`active_count`, `max_concurrent`, `queued_count`, `max_queued`; finished runs bounded by `deque(maxlen=MAX_FINISHED_RUNS)`).
- **Response (`200 OK`):**
  ```json
  {
    "items": [{"job_id": "run_9f8e", "capability_id": "csv-cleaner", "status": "running", "interactive": false, "exit_code": null, "queued_at": null, "started_at": "...", "finished_at": null}],
    "active_count": 2, "max_concurrent": 5, "queued_count": 0, "max_queued": 50
  }
  ```

#### `POST /api/capabilities/{id}/runs`
- **Purpose:** Validate inputs against `parameters_schema` (via Pydantic `create_model`), pre-create `<job_dir>/input/` & `output/`, stage uploaded files, write `<job_dir>/params.json`, and either spawn immediately if `active_count < MAX_CONCURRENT_EXECUTIONS` (`status: "running"`) or enqueue into the bounded FIFO queue if `queued_count < MAX_QUEUED_RUNS` (`status: "queued"`).
- **Request (`multipart/form-data`):** `params` (JSON object string, default `"{}"`), `<field_name>` (optional file uploads capped at `MAX_UPLOAD_SIZE_MB` per file).
- **Response (`202 Accepted`):** `RunEntity` (`status: "running"` or `"queued"`).
- **Errors:** `404`, `409` (`build_status != "ready"` or required `venv` missing), `413` (uploaded file exceeds `MAX_UPLOAD_SIZE_MB`), `422` (schema/file validation failed), `429 Too Many Requests` (both `MAX_CONCURRENT_EXECUTIONS` and `MAX_QUEUED_RUNS` reached), `500` (subprocess spawn failure).

#### `GET /api/runs/{job_id}`
- **Purpose:** Get `RunEntity` status, timestamps, and `exit_code`.
- **Response (`200 OK`):**
  ```json
  {"job_id": "run_1a2b", "capability_id": "csv-cleaner", "status": "completed", "interactive": false, "exit_code": 0, "queued_at": null, "started_at": "...", "finished_at": "..."}
  ```
- **Errors:** `404`.

#### `DELETE /api/runs/{job_id}`
- **Purpose:** Cancel a `queued` job (`status: "killed"`, never spawned) or kill a `running` job (`SIGTERM` → `SIGKILL` via `os.killpg` in `< 1 s`, `status: "killed"`, `exit_code: null`, zero zombies, finalizes `.log`, retains `output/`).
- **Response:** `204 No Content`.
- **Errors:** `404`, `409 Conflict` (run already finished or already terminating).

#### `POST /api/runs/{job_id}/stdin`
- **Purpose:** Write line-terminated UTF-8 input (`{"input": "...", "eof": false}`) and/or close `stdin` (`"eof": true`) for an active `running` capability whose manifest enables `"interactive": true`.
- **Request (`application/json`):** `RunStdinRequest` (`input: str = ""`, max 64 KiB; `eof: bool = false`).
- **Response (`204 No Content`):** Empty body on delivery/close.
- **Errors:** `404` (run not found), `409 Conflict` (run finished, non-interactive `stdin=DEVNULL`, or `stdin` already closed/broken pipe), `422` (payload exceeds size limit).

#### `GET /api/runs/{job_id}/stream`
- **Purpose:** Server-Sent Events (`StreamingResponse`, `text/event-stream`) keeping connections open while `queued` (emitting `: queued\n\n` on connect and `: keepalive\n\n` every `15 s` while idle), tailing `<DATA_DIR>/logs/<job_id>.log` from byte 0 once running (flushing partial lines without a trailing `\n` after a short idle tick so interactive prompts appear immediately), and emitting `event: exit` when the run finishes or is cancelled.
- **Events:**
  - `data: <line>` (default `message` event for each log line)
  - `event: exit` + `data: <RunExitEventDTO JSON>` (`{"status": "completed", "exit_code": 0, "finished_at": "..."}`)
- **Errors:** `404` (run not found).

#### `GET /api/runs/{job_id}/log`
- **Purpose:** Serve `<DATA_DIR>/logs/<job_id>.log` via FastAPI `FileResponse` (`text/plain; charset=utf-8`).
- **Query:** `download` (bool, default `false`; sets `filename="<job_id>.log"` when `true`).
- **Errors:** `404`.

#### `GET /api/runs/{job_id}/artifacts`
- **Purpose:** Recursively list `output/` files (`list[ArtifactItemDTO]`, `path` relative to `output/`).
- **Response (`200 OK`):**
  ```json
  [{"path": "cleaned.csv", "size_bytes": 4096}]
  ```
- **Errors:** `404`.

#### `GET /api/runs/{job_id}/artifacts/{artifact_path:path}`
- **Purpose:** Download a file from `output/` via FastAPI `FileResponse` after checking `Path.resolve().is_relative_to(output_dir)`.
- **Errors:** `400` (path traversal), `404`.

---

## 3. Validation and Business Logic

### Schema & Input Validation
- `id`: `1–64` chars, `^[a-zA-Z0-9_-]+$`, normalized to `id.lower()` across DTOs, lookups, and `<DATA_DIR>` capability/`venv` directories.
- `title`: non-empty string; `description`, `author`: strings defaulting to `''`; `version`: non-empty string; unknown extra `manifest.json` keys are ignored.
- `entrypoint`: defaults to `'main.py'`, must reference an existing file inside the archive.
- `interactive`: optional boolean defaulting to `false`; when `true`, attaches a writable `stdin` pipe (`asyncio.subprocess.PIPE`) instead of `DEVNULL`.
- `parameters_schema` / `tags`: `parameters_schema` must be a JSON object (`dict`, or `{}` for no inputs); `tags` is a string array (trimmed, non-empty, deduplicated preserving order).
- `updated_at`: derived from `stat().st_mtime` on `<DATA_DIR>/capabilities/<id.lower()>/manifest.json`.
- **Sync Upload Checks:** (1) valid `.zip` within `MAX_UPLOAD_SIZE_MB` (`50`), (2) `zipfile` entries checked for no `../`, absolute paths, symlinks, or zip-bomb overflow (`> 100 MiB` uncompressed or `> 1000` entries; ignoring `__MACOSX/`), (3) `manifest.json` at archive root (or inside a single top-level wrapper folder, unwrapped on extract), (4) `entrypoint` exists in archive. Failures return `400`/`413`/`422` (`{"detail": ...}`) with zero `<DATA_DIR>` or catalog side effects.
- **Execution Params & File Staging:** `params` must decode to a JSON object (defaults to `"{}"` if omitted). Non-file fields from flat `parameters_schema.properties` (`string`, `integer`, `number`, `boolean`, `array`, `object`, `enum`, `minLength`, `maxLength`, `pattern`, `minimum`, `maximum`, `exclusiveMinimum`, `exclusiveMaximum`, `default`, `required`; reserved names starting with `_`, `model_`, or `BaseModel` attributes rejected with `422`) are validated natively using `pydantic.create_model` (already bundled with FastAPI—no extra `jsonschema` dependency). Top-level `"format": "file"` fields (capped at `MAX_UPLOAD_SIZE_MB` per file; un-uploaded string values, multiple files per field, undeclared file fields, text form fields for file params, or empty sanitized basenames rejected with `422`) are sanitized to `Path(filename).name`, written to `<job_dir>/input/<field_name>/<filename>`, and injected into `params[field_name] = "input/<field_name>/<filename>"` before writing `<job_dir>/params.json` (`CAPABILITY_PARAMS_FILE`).

### Business Logic
- **Catalog, Seeding & Boot Cleanup:** Prune `<DATA_DIR>/logs/*` and `<DATA_DIR>/runs/*` on startup. If `<DATA_DIR>/capabilities/` has no capability subdirectories, seed two stdlib-only example capabilities (`hello-world`, `text-stats`) plus valid packages from `test/packages/*.zip` (excluding `snapshot-probe-nocase.zip` and `snapshot-probe-v2.zip`) when `SEED_TEST_EXAMPLES=true`. Scan `<DATA_DIR>/capabilities/*/manifest.json` into an in-memory `dict` keyed by `id.lower()` (`build_status` is `"ready"` unless `requirements.txt` has non-comment entries and `<DATA_DIR>/venvs/<id.lower()>` is missing, in which case `"build_failed"`).
- **Async `venv`:** Post-upload, wipe any existing `<DATA_DIR>/venvs/<id.lower()>`. If `requirements.txt` has no non-comment dependencies, set `build_status: "ready"` immediately (runs use `sys.executable`). Otherwise, create a fresh Python `venv` and run `pip install --no-input -r requirements.txt` asynchronously bounded by `BUILD_TIMEOUT_SECONDS` (`300 s`), tracking `build_status` (`building` → `ready` | `build_failed`) and `build_error` (`pip` `stderr`) in memory. Missing required `venv`s at runtime return `409` (re-upload to rebuild).
- **Update Safety:** Re-uploads reject with `409 Conflict` if `running` or `queued` jobs exist or `build_status == "building"` (matching `DELETE`).
- **Concurrency, Queueing & Sandboxing:** Enforces `MAX_CONCURRENT_EXECUTIONS` (`5`) and a bounded FIFO queue `MAX_QUEUED_RUNS` (`50`; `0` disables queueing), returning `429` only when both are full. Pre-creates `<job_dir>/input/` and `<job_dir>/output/` and spawns via `asyncio.create_subprocess_exec` (`cwd=<job_dir>`, `stdin=PIPE` when `interactive=True` else `stdin=DEVNULL`, no shell interpolation, no OS namespaces/`bubblewrap`) with a sanitized environment (`PATH` prepended with `<venv>/bin` or `Scripts` when a `venv` is used, `HOME`/`TMPDIR`/`TEMP`/`TMP`, `PYTHONUNBUFFERED=1`, `CAPABILITY_PARAMS_FILE=<job_dir>/params.json`, no host `.env` secrets leaked) and `start_new_session=True` on POSIX (Win32 Job Objects on Windows).
- **Timeouts & Persistence:** Every running execution is bounded by `EXECUTION_TIMEOUT_SECONDS` (`1800 s`, measured from `started_at`) via `asyncio.wait_for`. Timeout or `DELETE /api/runs/{job_id}` kills the process group (`os.killpg` `SIGTERM` → `SIGKILL` on POSIX / `TerminateJobObject` on Windows in `< 1 s`, `exit_code: null`, zero zombies), appends exit metadata to `<DATA_DIR>/logs/<job_id>.log`, and retains `output/` artifacts. Finished runs in memory are bounded by `collections.deque(maxlen=MAX_FINISHED_RUNS)` (`500`); remaining artifacts are pruned on restart.
