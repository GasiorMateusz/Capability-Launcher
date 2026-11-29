# Capability Launcher — Architectural Standards

> Source of truth: [prd.md](docs/prd.md), [api-plan.md](docs/System_Design/api-plan.md), [ui-plan.md](docs/System_Design/ui-plan.md), [schemas.py](docs/contracts/schemas.py), and `/openapi.json` ([frontend/src/types.ts](frontend/src/types.ts)).

---

## 1. Code Organization

Keep the structure flat and proportional to a small prototype:

```text
backend/app/
├── main.py          # FastAPI app, startup/cleanup, StaticFiles SPA fallback
├── config.py        # Env-backed settings with defaults
├── schemas.py       # Synced from docs/contracts/schemas.py
├── capabilities.py  # Capability routes, zip validation, venv builds
├── runs.py          # Subprocess execution, SSE log streaming, artifacts
└── test_*.py        # Pytest suites colocated with backend modules

frontend/src/
├── api.ts           # Native fetch + EventSource helpers
├── types.ts         # Auto-generated from /openapi.json (scripts/generate_types.py)
├── pages/           # CatalogPage, CapabilityDetailPage, RunMonitorPage
└── components/      # Shared UI primitives (badges, upload modal, confirm dialog, schema form)
```

### Key rules
- **Prefer native platform/framework primitives:** Use FastAPI `FileResponse`, `StreamingResponse` (SSE), `StaticFiles`, `HTTPException({"detail": ...})`, Python stdlib (`zipfile`, `pathlib.Path.is_relative_to`, `asyncio.create_subprocess_exec`, `asyncio.wait_for`, `os.killpg`, `collections.deque`), browser `fetch`/`FormData`/`EventSource`, and native HTML5 form validation.
- **No hardcoded config:** Read runtime limits and `DATA_DIR` from `config.py`.
- **No `any` in TypeScript:** Derive all API/SSE types from `types.ts`.
- **Safe output rendering:** Escape all untrusted script output as plain text; use `aria-live="polite"` for status transitions only.

---

## 2. Testing & Verification

| Layer | Command | Location |
|---|---|---|
| Backend tests | `pytest -m "not integration"` | `backend/app/test_*.py` |
| Backend lint & types | `ruff check . && mypy .` | `backend/` |
| Frontend tests | `npm test run` | `frontend/src/**/*.test.ts(x)` |
| Frontend lint & types | `npx tsc --noEmit && npx eslint src/` | `frontend/` |
