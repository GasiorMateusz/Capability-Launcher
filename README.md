# Capability Launcher

Capability Launcher is a Python (FastAPI) + React application.

See [TECH_STACK.md](TECH_STACK.md), [CODING_STANDARDS.md](CODING_STANDARDS.md), [docs/prd.md](docs/prd.md), and [docs/System_Design/api-plan.md](docs/System_Design/api-plan.md) for architecture, guidelines, and system specifications.

## Running in a Linux Container

Build and start with Docker Compose (persisting capability packages, virtualenvs, logs, and run workspaces in the `capability_data` volume mounted at `/data`):

```bash
docker compose up --build -d
```

Or build and run directly with Docker:

```bash
docker build -t capability-launcher:latest .
docker run --rm --init -p 8000:8000 -v capability_data:/data capability-launcher:latest
```

Then open `http://localhost:8000` (health check at `/api/health`). Set `HOST_PORT` to expose a different host port when using `docker compose`.

To run the Playwright sanity E2E test against a freshly built Linux container (or point `CONTAINER_URL` at an already-running container):

```bash
npm run test:e2e:container
```
