# DESIGN.md

## Guiding Principles & Problem Framing
Whenever requirements were ambiguous, decisions were guided by:
- **Core Criteria:** A small, reliable working prototype of an internal tool.
- **Goal:** A centralized system for discovering, managing, and running team capabilities.
- **Problem:** A growing set of Python scripts is hard to share, slow to set up, reliant on tribal knowledge, and intimidating for newcomers to run from the CLI.

### Stakeholders
Core team stakeholders care about speed to resolution, clear error reporting, and programmatic/declarative configuration:
- **New team members:** Need self-service discovery, clear documentation, and safe execution without fear of breaking shared tools.
- **Experienced engineers:** Want routine tasks to run immediately with minimal setup or UI friction.
- **Tech Leads / Managers:** Want to eliminate tribal-knowledge bottlenecks and single points of failure.

## Assumptions
- **Trusted internal engineers:** Internal usage among trusted engineers as initial authors and operators; validation prioritizes usability and clear errors over adversarial security.
- **Zero real credentials:** Example capabilities are self-contained and simulated, requiring no secrets manager or external production access.
- **CLI-first scripts:** Existing capabilities are Python CLI scripts that already work without a UI; the web UI exists to remove CLI setup friction and tribal knowledge for new team members rather than because scripts inherently require custom frontends.
- **Single-node team scale:** One FastAPI instance with bounded concurrency (`5` active / `50` queued) suffices for internal prototype traffic.

## Decisions & Trade-offs
- **`.zip` bundle vs. raw `.py`:** Python entrypoint, docs, and optional `requirements.txt` as one portable unit instead of parsing fragile inline script headers, while `manifest.json` provides a concise, standardized baseline of documentation directly in the UI. *Trade-off:* requires a packaging step and explicit manifest contract rather than dropping in a single `.py` file.
- **Per-capability `venv` + subprocess vs. in-process `exec()` / Docker:** Isolates conflicting Python dependencies and process crashes without Docker-in-Docker daemon overhead. *Trade-off:* isolates packages and processes, but not filesystem, network, or CPU/RAM limits.
- **Manifest JSON Schema vs. custom React bundles:** Generates typed forms automatically so Python authors add capabilities without touching frontend builds or risking host UI stability, while naturally aligning with future AI-agent/MCP tool schemas. *Trade-off:* sacrifices bespoke per-capability UI layouts and custom visualizations for now (relying on generic streamed logs and output files instead).
- **Filesystem (`DATA_DIR`) + memory vs. SQLite/Postgres:** Scans `manifest.json` on startup and keeps bounded run metadata in memory with `.log`/artifacts on disk. *Trade-off:* sacrifices durable run history across restarts, ACID transactions, and indexed/multi-instance queries for zero DB setup or migrations.
- **File-based I/O + SSE vs. Python SDK / WebSockets:** Exchanges parameters and artifacts via `params.json` and `input/`/`output/` directories so scripts stay framework-free, streaming logs over SSE with optional line-based HTTP stdin. *Trade-off:* avoids SDK lock-in and WebSocket state, at the cost of no full PTY/terminal emulation.
- **Single FastAPI + React container & bounded queue vs. multi-service stack:** Serves static Vite assets from FastAPI, plain CSS, and native `fetch`/`EventSource` for minimal setup and single-command startup. *Trade-off:* shares CPU/memory blast radius between API serving and capability runs, couples frontend/backend releases, and limits scaling to a single node.

## Intentionally Left Out
- **Custom per-capability React UI components:** Replaced with auto-generated JSON Schema input forms and a standard log/artifact output view so script authors do not need to write or bundle frontend code, while enforcing documentation.
- **Auth, RBAC & audit attribution:** No login, role permissions, or per-user run/upload attribution (assumed trusted internal network).
- **Capability versioning & web IDE:** Re-uploading overwrites the package in place with no version history, rollback, or in-browser editor.
- **Persistent database & secrets manager:** No Postgres/SQLite metadata store or encrypted per-capability secret injection.
- **OS/resource sandboxing:** No cgroup CPU/RAM caps or network egress restrictions around capability subprocesses.

## Open Questions
1. **Primary operators & UI flexibility:** Will capabilities be run mainly by engineers or also by non-technical onboarding/QA specialists? *Options:* keep JSON Schema auto-forms vs. add sandboxed custom React/iframe views for complex workflows.
2. **Production runtime & isolation:** What isolation and secret-handling tier do real onboarding scripts require? *Options:* containers/ECS tasks with IAM roles and Secrets Manager vs. host `venv`s.
3. **Heavy usage, concurrency & demanding scripts:** How intense are real workloads (burst concurrency, long runtimes, high CPU/RAM/disk use) and how should saturation be handled? *Options:* per-capability CPU/RAM/timeout caps and distributed worker queues (e.g., SQS/Redis) vs. single-node `5`-active/`50`-queued FIFO limits.
4. **Dependency deduplication & catalog scale:** How large will the capability catalog grow (disk bloat from duplicated `venv`s and slower startup/list scans)? *Options:* shared `uv` cache or `requirements.txt`-hash `venv` reuse plus a SQLite/Postgres index vs. per-capability `venv`s and startup `DATA_DIR` scans.
5. **Agentic & MCP integration:** Should capabilities also be callable by AI agents in onboarding workflows? *Options:* expose capabilities as MCP tools/LangGraph skills sharing the same registry and schema vs. keeping REST/UI-only execution.

## What I'd Do Next
There are two paths forward depending on how usage grows:

1. **Migrate at bigger scale:** If requirements and scale grow heavily, there is little value in rebuilding an enterprise orchestration platform in-house. Assuming this remains internal engineering tooling, I would migrate to established developer stacks (e.g., Git + GitHub Actions/Jenkins + containerized runners) to get isolation, RBAC, secrets management, and scheduling out of the box.
2. **Evolve the current lightweight solution:** Assuming the single-service app continues to be developed for team-level needs, the next pragmatic improvements would be:
   - **Persistent run history & immutable versioning:** Move run metadata and versioned capability releases to e.g., SQLite for safe rollbacks and usage analytics.
   - **Auth, RBAC & secrets injection:** Add internal SSO/auth, role permissions, user attribution, and scoped secrets injection.
   - **Stronger sandboxing, validation & faster builds:** Run capabilities in containers/ECS tasks with CPU/RAM/network caps, add automated smoke/schema checks on publish, and switch `pip` builds to `uv`.
   - **Optional custom UIs & agent/MCP exposure:** Allow capabilities to provide sandboxed custom React views or rich output previews while keeping JSON Schema as the zero-effort default—and expose the same schemas as MCP tools for AI agents.
   - **Scheduling & global visibility:** Add cron/webhook triggers and a cross-capability `/runs` view for monitoring team usage and failures.

## AI Tools Used
1. **Antigravity IDE:** Code generation, refactoring, and multi-step task execution.
2. **Gemini:** Initial problem exploration, architecture trade-off brainstorming, and requirements framing.
3. **Ponytail plugin:** Minimalist prompting guidelines used to avoid over-engineering and keep scope tight.
4. **10xRules.ai Prompts & Rules Library:** Reference templates for coding standards and AI instruction rules.