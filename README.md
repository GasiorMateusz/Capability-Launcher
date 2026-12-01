# Capability Launcher

Capability Launcher is a Python (FastAPI) + React application.

See [DESIGN.md](DESIGN.md) for architecture decisions and trade-offs. Reference docs: [API Guide](docs/api-guide.md) (`/docs`, `/openapi.json`), [TECH_STACK.md](TECH_STACK.md), [CODING_STANDARDS.md](CODING_STANDARDS.md), [APPENDIX.md](APPENDIX.md), [PRD](docs/prd.md), and [API Plan](docs/System_Design/api-plan.md).

## Quick Start (Docker)

```bash
docker compose up --build -d
```

Open `http://localhost:8000` (`/api/health`). Set `HOST_PORT` to change ports, or run without Compose: `docker build -t capability-launcher . && docker run --rm --init -p 8000:8000 -v capability_data:/data capability-launcher`.

## Run Locally (Without Docker)

Requires **Python 3.12+** and **Node.js 22+**.

1. **Build frontend:** `cd frontend && npm ci && npm run build` *(dev server: `npm run dev` on `:5173`, proxying `/api` to `:8000`)*.
2. **Start API** (defaults to `DATA_DIR=/data`):
   ```bash
   cd backend && python -m venv .venv
   # Windows: .venv\Scripts\Activate.ps1  |  Linux/macOS: source .venv/bin/activate
   pip install -e ".[dev]"
   DATA_DIR=./data uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
   *(PowerShell: `$env:DATA_DIR="./data"; uvicorn app.main:app --host 127.0.0.1 --port 8000`)*
3. Open `http://127.0.0.1:8000`. Seeded examples (`hello-world`, `text-stats`) plus sample packages in `test/packages/` (`csv-cleaner`, `dep-conflict-v1`/`v2`, `interactive-greeter`, `stream-countdown`) work out of the box.

## Creating a Capability Package

Upload a `.zip` containing:
- `manifest.json` (root or single wrapper folder): `id`, `title`, `version`, optional `entrypoint` (`main.py`), `interactive` (`false`), and flat `parameters_schema`.
- Python `entrypoint`: reads `os.environ["CAPABILITY_PARAMS_FILE"]`, uploaded `"format": "file"` inputs under `./input/<field>/`, and writes outputs to `./output/`.
- Optional `requirements.txt`: installed into a per-capability `venv` (omitted/empty/comment-only uses `sys.executable`).

## Verification & Tests

For E2E suites (`all` / `test:e2e:container`), install root Playwright deps first (`npm ci && npx playwright install chromium`):

```bash
python scripts/verify.py fast          # Lint, typecheck, Bandit, Vulture, unit tests, OpenAPI->TS check, Vite build
python scripts/verify.py all           # Fast checks + venv/subprocess integration + Playwright browser E2E
npm run test:e2e:container             # Playwright sanity E2E against a fresh Linux container
```

Covers backend unit/API (`backend/app/test_*.py`), real `venv`/subprocess integration (`@pytest.mark.integration`), React/Vitest (`frontend/src/*.test.tsx`), and Playwright E2E (`e2e/`, `e2e-container/`). **Three most complex tests** (full catalog in [test/README.md](test/README.md) and [APPENDIX.md](APPENDIX.md#L42-L52)):
1. **Process-tree kill & isolation** (`test_integration_process_tree_kill_and_conflict`, `e2e-container/container-sanity.spec.ts`): forks `SIGTERM`-ignoring children, kills via `DELETE /api/runs/{job_id}` in `< 1 s` (`os.killpg`/Job Object), and verifies zero surviving PIDs + `409` guards.
2. **Conflicting `venv` builds & file staging** (`test_integration_dependency_isolation_between_versions`, `e2e/runs.spec.ts` Scenario 3): builds `tabulate==0.8.10` vs. `0.9.0` in isolated `venv`s, stages uploaded CSVs, downloads artifacts, and surfaces `pip` `stderr` on `build_failed`.
3. **Queued-to-exit SSE, live `stdin`, & saturation** (`test_sse_streams_from_queued_through_execution_to_exit`, `e2e/runs.spec.ts` Scenarios 4–5): streams `: queued` → partial-line prompt flush + `POST /api/runs/{job_id}/stdin` → `event: exit`, and enforces `409`/`429` limits while preserving form state.
