# Capability Launcher

Capability Launcher is a Python (FastAPI) + React application.

See [External API Consumer Guide](docs/api-guide.md) (or `/docs` / `/openapi.json` when running), [TECH_STACK.md](TECH_STACK.md), [CODING_STANDARDS.md](CODING_STANDARDS.md), [docs/prd.md](docs/prd.md), and [docs/System_Design/api-plan.md](docs/System_Design/api-plan.md) for API usage, architecture, and specifications.

## Quick Start (Docker)

```bash
docker compose up --build -d
```

Open `http://localhost:8000` (health check: `/api/health`). Set `HOST_PORT` to use a different port, or run directly with Docker:

```bash
docker build -t capability-launcher:latest .
docker run --rm --init -p 8000:8000 -v capability_data:/data capability-launcher:latest
```

## Run Locally (Without Docker)

Requires **Python 3.12+** and **Node.js 22+**.

1. **Build the React frontend** (served by FastAPI at `http://127.0.0.1:8000`):
   ```bash
   cd frontend
   npm ci
   npm run build
   ```
   *(For hot-reload UI development instead, run `npm run dev` in `frontend/` and open `http://localhost:5173`—`/api` proxies to port `8000`.)*

2. **Install and start the Python API** (set `DATA_DIR` to a writable directory; defaults to `/data`):
   ```bash
   cd backend
   python -m venv .venv
   # Windows PowerShell: .venv\Scripts\Activate.ps1  |  Linux/macOS: source .venv/bin/activate
   pip install -e ".[dev]"
   DATA_DIR=./data uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
   *(On Windows PowerShell, set the env var first: `$env:DATA_DIR="./data"; uvicorn app.main:app --host 127.0.0.1 --port 8000`.)*

3. Open `http://127.0.0.1:8000`. Seeded capabilities (plus sample `.zip` packages in `test/packages/`) work out of the box.

## Creating a Capability Package

Upload a `.zip` containing:
- `manifest.json` (root): `id`, `title`, `version`, `entrypoint` (default `main.py`), optional `interactive` (`true`/`false`), and flat `parameters_schema`.
- Python entrypoint script: reads JSON inputs from `os.environ["CAPABILITY_PARAMS_FILE"]` and writes artifacts to `./output/`.
- Optional `requirements.txt`: installed into an isolated per-capability `venv` (omitted/empty runs with `sys.executable`).

## Verification & Tests

```bash
python scripts/verify.py fast          # Lint, typecheck, unit tests, frontend build
python scripts/verify.py all           # Fast checks + venv integration + Playwright E2E
npm run test:e2e:container             # Playwright sanity E2E against a fresh Linux container
```
