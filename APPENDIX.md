# Appendix: Requirements, Safeguards & Delivery Workflow

Supplementary reference for [README.md](README.md) and [DESIGN.md](DESIGN.md), capturing requirements framing, built-in engineering safeguards, verification coverage, and the delivery workflow.

## 1. Core Requirements

### Functional
- **Single API & UI:** Distribute and execute capabilities through one Python API and React UI.
- **Full isolation:** Capabilities remain independent (including conflicting dependency versions); modifying or breaking one must not affect the host application or other capabilities.
- **Extensible per-capability inputs & UI:** Each capability defines its own parameters and UI representation without adding friction when onboarding new scripts.
- **Co-located knowledge:** Documentation and usage context live alongside each capability package.

### Non-Functional
- **Pre-ready execution:** Capabilities are built on upload so operators can run them immediately without manual environment setup.
- **Stability & safety:** Script failures are contained and surfaced clearly so engineers can experiment safely.
- **Low-friction configuration & I/O:** Parameters are configured declaratively via JSON Schema, paired with standardized live log streaming and output artifact handling.

### Assumed Developer Script Requirements
The tests assume scripts follow typical lightweight Python CLI conventions without needing a platform SDK:
- **Config & inputs:** Read JSON parameters from `CAPABILITY_PARAMS_FILE` (`params.json`) and uploaded files from staged relative `input/` paths.
- **Assets & outputs:** Load bundled configs/assets relative to `__file__` and write generated artifacts or `result.json` into `./output/`.
- **Dependencies:** Use stdlib directly or declare third-party pins in `requirements.txt` (including conflicting versions across scripts).
- **Process behavior:** Emit `stdout`/`stderr`, exit `0`/`non-zero`, opt into `stdin` only with `interactive: true`, and terminate cleanly on `SIGTERM`.

## 2. Implementation Safeguards & Details

### Lifecycle & Capacity
- **Clean startup & auto-seeding:** Verifies `DATA_DIR` is writable on `/api/health`, prunes stale run/log directories from prior sessions, flags missing environments, and seeds ready-to-run example capabilities on first boot.
- **Graceful shutdown:** Cancels queued jobs and pending environment builds, and cleanly terminates active capability subprocesses when the server stops.
- **Bounded capacity:** Queues excess runs behind configurable concurrency limits (`5` active / `50` queued by default) and caps retained finished-run history (`500`) to prevent resource exhaustion.

### Packaging, Isolation & Execution
- **Safe package uploads:** Enforces upload size limits, rejects corrupt archives, symlinks, zip bombs (`100 MiB` / `1000` entries), path traversal, and invalid `manifest.json` schemas before commit; strips `__MACOSX` metadata; and unwraps single top-level directories.
- **Atomic updates & `409` conflict guards:** Serializes concurrent mutations per capability, swaps staged files atomically so failed uploads cannot corrupt existing packages, and blocks updates or deletes while builds or runs are active.
- **Smart dependency & env handling:** Skips virtual environment creation when `requirements.txt` is omitted, empty, or comment-only; isolates host environment variables from child processes; and cleans up failed `venv` builds automatically.
- **Input staging & process-tree cleanup:** Validates parameters and uploaded files against `parameters_schema`, sanitizes filenames, isolates per-run `input/` and `output/` directories, and kills running scripts together with spawned child processes on cancel/timeout.

### UI Resilience & Streaming
- **Live logs & interactive input:** Streams logs over SSE from the start (supporting reconnects and line-based HTTP `stdin` for `interactive: true` capabilities), bounds the browser log viewer to a sliding window so large outputs do not freeze the UI (while keeping the full `.log` downloadable until restart), and exposes generated output artifacts for download.
- **Resilient UI & schema sync:** Wraps routes in React `ErrorBoundary` components, preserves form inputs after failed submissions, polls status only while builds or runs are active, and keeps TypeScript DTO types synchronized with the FastAPI OpenAPI schema.

## 3. Verification & Test Suite

- **Automated check pipeline (`scripts/verify.py`):** Runs Ruff (lint + format), Mypy (strict), Bandit, Vulture, OpenAPI-to-TS drift check (`scripts/generate_types.py --check`), Pytest (unit + `venv` integration), ESLint, Vitest, Vite build, and Playwright E2E (plus Docker container sanity checks).

### Tested Capability Themes
Instead of testing toy scripts in isolation, the test packages (`test/test_scripts/` and `test/invalid_packages/`) model common developer workloads across four themes:
- **Inputs & file staging:** Primitives, enums, nested `object`/`array` JSON Schema inputs, and multipart `format: "file"` uploads staged for ETL-style processing.
- **Dependency & blast-radius isolation:** Stdlib-only runs alongside pinned conflicting `requirements.txt` versions in separate `venv`s, failing `pip` builds, unhandled exceptions, non-zero exits, and child process-tree kills (`SIGTERM` → forced cleanup).
- **Packaging & archive safety:** Root or nested package layouts, custom entrypoints, bundled non-`.py` assets, in-place `v1` → `v2` updates (`409` locked while running), and rejection of corrupt zips, symlinks, zip bombs, path traversal, or invalid manifests.
- **Execution lifecycle, streaming & outputs:** Timed and high-volume (`>10 MiB`) `stdout`/`stderr` SSE streaming with reconnects, interactive `stdin` prompts, nested/binary `output/` files, malformed/oversized `result.json` fallback, and queue saturation (`429`).



## 4. Delivery Workflow

1. Define core problem, goal, stakeholders, and use-case scenarios.
2. Define functional requirements.
3. Define non-functional requirements.
4. Establish high-level architecture and trade-offs.
5. Author implementation plans (`PRD` → core entities & storage → API & DTOs → UI).
6. Set up codebase structure, tooling/linters, and AI agent instructions.
7. Implement backend, frontend, and example capabilities.
8. Run end-to-end verification and finalize [README.md](README.md), [DESIGN.md](DESIGN.md), and this appendix.
