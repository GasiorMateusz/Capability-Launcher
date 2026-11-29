# External API Consumer Guide

Integrate external scripts, CI jobs, or services directly with the FastAPI backend without the web GUI.

- **OpenAPI / Swagger UI:** `/docs`, `/redoc`, `/openapi.json`
- **Auth:** None (intended for localhost or trusted networks; place behind a reverse proxy if exposed)
- **Full Endpoint Spec:** [docs/System_Design/api-plan.md](System_Design/api-plan.md)

## Execution Flow

Runs are asynchronous (`202 Accepted`) and output is returned via logs and artifact files rather than embedded in `RunEntity`:

1. **Inspect schema:** `GET /api/capabilities/{id}` (ensure `build_status == "ready"` and read `parameters_schema`).
2. **Start run:** `POST /api/capabilities/{id}/runs` (`multipart/form-data`) $\rightarrow$ returns `RunEntity` (`job_id`, `status`: `"running"` or `"queued"`).
3. **Wait for completion:** Stream `GET /api/runs/{job_id}/stream` (SSE) until `event: exit`, or poll `GET /api/runs/{job_id}` until `status` is terminal (`"completed"`, `"failed"`, `"killed"`, `"timed_out"`).
4. **Fetch outputs:**
   - `GET /api/runs/{job_id}/log` (plain-text `stdout` + `stderr`)
   - `GET /api/runs/{job_id}/artifacts` $\rightarrow$ `GET /api/runs/{job_id}/artifacts/{path}` (files written to `./output/`)

## `POST /api/capabilities/{id}/runs` (`multipart/form-data`)

This endpoint **requires `multipart/form-data`**, even when no files are uploaded:

- `params` *(optional string, default `"{}"`)*: JSON-encoded object for non-file `parameters_schema.properties` (`string`, `integer`, `number`, `boolean`, `array`, `object`).
- `<field_name>` *(file upload part)*: One multipart file per property with `"format": "file"`. Do not pass file fields inside `params` or as text fields.

## SSE Streaming (`GET /api/runs/{job_id}/stream`)

Replays logs from byte `0` and streams live output:
- `: queued` / `: keepalive` — SSE comments while queued or idle (`15 s`).
- `data: <line>` — default message event for each log line (partial prompts flush after ~`0.1 s` idle).
- `event: exit` — terminal event with `RunExitEventDTO` JSON:
  ```json
  {"status": "completed", "exit_code": 0, "finished_at": "2026-11-29T18:52:00Z"}
  ```

For `"interactive": true` capabilities, send line-terminated UTF-8 input or close `stdin` via `POST /api/runs/{job_id}/stdin` (`{"input": "...", "eof": false}`). Cancel or kill via `DELETE /api/runs/{job_id}`.

## Errors & Caveats

- **Error payload (`ErrorResponse`):** `{"detail": "<message>"}` (or `detail: [...]` on schema validation `422`s).
- **`409 Conflict`:** Capability is `building`/`build_failed`, capability has active/queued runs during update/delete, or run is finished/non-interactive on `stdin`.
- **`429 Too Many Requests`:** `MAX_CONCURRENT_EXECUTIONS` (`5`) and `MAX_QUEUED_RUNS` (`50`) are both full.
- **Ephemeral state:** Run history is in-memory (`MAX_FINISHED_RUNS=500`) and `runs/` + `logs/` are wiped on server startup—download logs/artifacts before restart.

## `curl` Examples

```bash
# 1. Start a run (JSON params via multipart form field)
JOB_ID=$(curl -sS -X POST http://127.0.0.1:8000/api/capabilities/hello-world/runs \
  -F 'params={"name":"API","repeat":2}' \
  | python -c "import json,sys; print(json.load(sys.stdin)['job_id'])")

# 2. Stream logs until exit (or poll GET /api/runs/$JOB_ID)
curl -N -sS "http://127.0.0.1:8000/api/runs/$JOB_ID/stream"

# 3. Fetch log and output artifacts
curl -sS "http://127.0.0.1:8000/api/runs/$JOB_ID/log"
curl -sS "http://127.0.0.1:8000/api/runs/$JOB_ID/artifacts"
curl -sS "http://127.0.0.1:8000/api/runs/$JOB_ID/artifacts/result.json"

# File upload example (csv-cleaner)
curl -sS -X POST http://127.0.0.1:8000/api/capabilities/csv-cleaner/runs \
  -F 'params={"delimiter":";"}' \
  -F 'input_file=@test/sample_inputs/semicolon_sample.csv'
```

## Python Example (`httpx`)

```python
import json, time
import httpx

with httpx.Client(base_url="http://127.0.0.1:8000", timeout=30.0) as client:
    run = client.post(
        "/api/capabilities/hello-world/runs",
        files=[("params", (None, json.dumps({"name": "Python", "repeat": 2}), "application/json"))],
    ).json()

    job_id = run["job_id"]
    while run["status"] in {"queued", "running"}:
        time.sleep(0.25)
        run = client.get(f"/api/runs/{job_id}").json()

    log = client.get(f"/api/runs/{job_id}/log").text
    result = client.get(f"/api/runs/{job_id}/artifacts/result.json").json()
    print(run["status"], result, log)
```
