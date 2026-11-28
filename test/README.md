# Capability Launcher — Test Scripts & Artifacts

Artifacts in this directory are derived from the contracts and requirements in `docs/prd.md`, `docs/System_Design/api-plan.md`, `docs/System_Design/non-functional_requirements.md`, and `docs/contracts/schemas.py`.

## Directory Layout

- `test_scripts/` — Unpacked capability source directories (`manifest.json`, single `.py` entrypoint, optional `requirements.txt`, optional non-`.py` assets, root or nested layouts).
- `packages/` — Valid `.zip` capability packages built from `test_scripts/` ready for `POST /api/capabilities` or UI upload.
- `invalid_packages/` — Negative-test `.zip` archives for upload validation (`400`/`422`) and async `build_failed` testing.
- `sample_inputs/` — Sample input files for `format: "file"` multipart run submissions.
- `build_artifacts.py` — Rebuilds all `.zip` archives in `packages/` and `invalid_packages/`.

## Valid Capability Packages (`test_scripts/` → `packages/`)

| Archive | Capability ID | Entrypoint | Requirements | Primary Test Coverage |
| :--- | :--- | :--- | :--- | :--- |
| `interactive-greeter.zip` | `interactive-greeter` | `main.py` | None (stdlib) | JSON Schema form fields, `CAPABILITY_PARAMS_FILE`, `stdout`/`stderr`, gated `input()` stdin pipe, `output/result.json` + `summary.txt`. |
| `csv-cleaner.zip` | `csv-cleaner` | `main.py` | `tabulate>=0.9.0` | Async `venv` + `pip` build, `format: "file"` staging (`input/<field>/`), `output/cleaned.csv` artifact download, `output/result.json`. |
| `stream-countdown.zip` | `stream-countdown` | `runner.py` | None (stdlib) | Custom `entrypoint`, timed `stdout`/`stderr` streaming, reconnect ring-buffer replay, `DELETE /api/runs/{job_id}` kill, non-zero exit code, `timeout_seconds: 60`. |
| `ring-buffer-stress.zip` | `ring-buffer-stress` | `main.py` | None (stdlib) | `>10 MiB` byte-budget ring-buffer eviction, tail preservation, reconnect replay, `.log` flush. |
| `process-tree-probe.zip` | `process-tree-probe` | `main.py` | None (stdlib) | Child process spawning, `SIGTERM` ignore + `<1 s` `SIGKILL` process-group cleanup, unhandled exception, non-zero exit, and `SIGSEGV` blast-radius isolation. |
| `artifact-edge-cases.zip` | `artifact-edge-cases` | `main.py` | None (stdlib) | `object`/`array` JSON Schema fallback fields, multi-prompt `input()`, nested `output/reports/` & binary artifacts, malformed and `>1 MiB` `output/result.json` (`result_json_valid: false`). |
| `nested-assets-probe.zip` | `nested-assets-probe` | `src/run.py` | Comment-only | Nested package root (`bundle/`), `__MACOSX/` ignored, nested `entrypoint`, bundled non-`.py` asset read relative to `__file__`, export preservation, minimal manifest defaults. |
| `dep-conflict-v1.zip` | `dep-conflict-v1` | `main.py` | `tabulate==0.8.10` | Per-capability `venv` isolation pinning `tabulate==0.8.10` concurrently with `dep-conflict-v2`. |
| `dep-conflict-v2.zip` | `dep-conflict-v2` | `main.py` | `tabulate==0.9.0` | Per-capability `venv` isolation pinning `tabulate==0.9.0` concurrently with `dep-conflict-v1`. |
| `snapshot-probe.zip` | `snapshot-probe` | `main.py` | None (stdlib) | Baseline `v1.0.0` package for verifying `409 Conflict` update/delete rejection while a run is active/queued. |
| `snapshot-probe-v2.zip` | `snapshot-probe` | `main.py` | None (stdlib) | Updated `v2.0.0` package (same `id`, updated `parameters_schema`) for `POST /api/capabilities` in-place rebuilds once no runs are active or queued. |
| `snapshot-probe-nocase.zip` | `Snapshot-Probe` | `main.py` | None (stdlib) | Mixed-case `id` variant (`v1.1.0`) for `id.lower()` uniqueness and lookup checks. |

## Negative / Edge-Case Archives (`invalid_packages/`)

| Archive | Expected Behavior |
| :--- | :--- |
| `not-a-zip.zip` | Sync `400` (corrupt / non-`.zip` payload). |
| `missing-manifest.zip` | Sync `400` (missing `manifest.json`). |
| `invalid-multiple-manifests.zip` | Sync `400` (multiple `manifest.json` files). |
| `invalid-outside-root.zip` | Sync `400` (archive entry outside nested `manifest.json` package root). |
| `invalid-symlink.zip` | Sync `400` (symlink entry in archive rejected). |
| `invalid-zipbomb-size.zip` | Sync `400` (uncompressed size exceeds `100 MiB` zip-bomb limit). |
| `invalid-zipbomb-entries.zip` | Sync `400` (entry count exceeds `1000` zip-bomb limit). |
| `invalid-zero-py.zip` | Sync `400` (`!= 1` `.py` file; 0 Python files). |
| `invalid-multi-py.zip` | Sync `400` (`!= 1` `.py` file; 2 Python files). |
| `invalid-entrypoint-mismatch.zip` | Sync `422` (`manifest.json` `entrypoint: "app.py"` does not match `main.py`). |
| `invalid-syntax.zip` | Sync `422` (`ast.parse()` failure, zero side effects in `/data`). |
| `invalid-manifest.zip` | Sync `422` (`manifest.json` fails `CapabilityManifest` `id`/`title` validation). |
| `invalid-manifest-json.zip` | Sync `422` (malformed JSON syntax in `manifest.json`). |
| `invalid-manifest-schema.zip` | Sync `422` (invalid field types/bounds in `manifest.json`: non-object `parameters_schema`, `timeout_seconds: 0`). |
| `invalid-jsonschema.zip` | Sync `422` (`parameters_schema` object is an invalid JSON Schema). |
| `invalid-traversal.zip` | Sync `400` (zip entry `../evil.txt` blocked by path-traversal check). |
| `invalid-traversal-abs.zip` | Sync `400` (absolute zip entry `/etc/passwd` blocked by path-traversal check). |
| `invalid-traversal-nested.zip` | Sync `400` (nested traversal zip entry `subdir/../../evil.txt` blocked). |
| `invalid-requirements.zip` | Sync `422` (malformed `requirements.txt` syntax / `pip` flags rejected synchronously). |
| `build-fail-pip.zip` | Sync `201`/`200` upload, followed by async `build_status: "build_failed"` with `pip` `stderr`. |

## Sample Inputs (`sample_inputs/`)

- `dirty_sample.csv` — Comma-delimited CSV with whitespace and empty rows for `csv-cleaner`.
- `semicolon_sample.csv` — Semicolon-delimited CSV for testing `csv-cleaner` with non-default `delimiter: ";"` + file staging.

## Regenerating Archives

```bash
python test/build_artifacts.py
```
