# UI Architecture for Capability Launcher

## 1. UI Structure Overview

Capability Launcher is a zero-auth React + TypeScript web UI served as static files by FastAPI (`StaticFiles(..., html=True)`). It uses plain CSS, native `fetch`, `FormData`, `EventSource`, HTML5 form validation, native `<dialog>`/`<details>`, and `window.confirm`—no router library, UI kit, or state management library.

- **Routing**: Hash routing (`#/`, `#/capabilities/:id`, `#/capabilities/:id/runs/:jobId`) via `window.location.hash` + `hashchange` listener (zero router deps, zero backend fallback routing).
- **Sync & Streaming**: Catalog search/tag filtering runs client-side (`Array.prototype.filter`). Catalog view polls `GET /api/capabilities` every 2–3 s only while any item is `building`. Active executions stream output via browser-native `EventSource` (`GET /api/runs/{job_id}/stream`).
- **Safety & Errors**: Escaped plain-text rendering for untrusted outputs, native `window.confirm()` for destructive actions, and inline `detail` error banners.

---

## 2. View List

### 1. Capability Catalog View (`#/`)
- **Purpose**: Discover/filter capabilities, monitor active/recent runs, and open the `.zip` upload modal.
- **Content**:
  - Native `<details>` **Runs Panel** (`GET /api/runs`): shows capacity (`active_count/max_concurrent`, `queued_count/max_queued`), active & queued runs (`job_id`, `capability_id`, `status`, inline `"Kill"` / `"Cancel"`), and finished runs linking to `#/capabilities/:id/runs/:jobId`.
  - **Capability Card Grid** (`GET /api/capabilities`, sorted `updated_at` desc, filtered client-side by keyword and tags): `title`, `version`, `build_status`, `description`, `author`, `tags`, `updated_at`.

### 2. Capability Detail & Run Configuration View (`#/capabilities/:id`)
- **Purpose**: Inspect capability metadata/build status, configure parameters, launch runs, or update/export/delete the capability.
- **Content**:
  - **Metadata & Actions**: `id`, `title`, `description`, `version`, `author`, `entrypoint`, `tags`, `updated_at`, `build_status`, plus `"Update Package"`, `"Export .zip"` (`GET /api/capabilities/{id}/export`), and `"Delete"` (`window.confirm` → `DELETE /api/capabilities/{id}`).
  - **Build Gate / Parameter Form**: Shows spinner while `building` or copyable `build_error` on `build_failed`. When `ready`, renders a native `<form>` from flat `parameters_schema.properties` (`<input>`/`<select>` with HTML5 `required`/types, defaults, and `"format": "file"` file pickers), submitting `FormData` to `POST /api/capabilities/{id}/runs` and navigating to `#/capabilities/:id/runs/:jobId` on `202 Accepted` (preserving inputs on `4xx` errors).

### 3. Run Monitor & Results View (`#/capabilities/:id/runs/:jobId`)
- **Purpose**: Stream live execution output, kill active jobs, and download `.log` and `output/` artifacts on a single view (no tabs).
- **Content**:
  - **Run Header**: `job_id`, `status`, `exit_code`, UTC `started_at`/`finished_at`, `"Kill"` (`window.confirm` → `DELETE /api/runs/{job_id}`), `"Download .log"` (`GET /api/runs/{job_id}/log?download=true`), and `"Back to Capability"`.
  - **Live Log (`<pre>`) & Interactive `stdin`**: Fed by native `EventSource` on `GET /api/runs/{job_id}/stream` (capped to last ~2,000 lines with auto-scroll and prompt flushing for partial lines). When `run.interactive` is `true`, renders an interactive input bar beneath `<pre>` (`<input>`, `"Send"`, and `"Send EOF"` posting to `POST /api/runs/{job_id}/stdin`), disabling and clearing input once EOF is sent or the run reaches a terminal status.
  - **Artifacts Section**: `output/` file list (`GET /api/runs/{job_id}/artifacts`, loaded on mount and refreshed on `exit` event) linking to `/api/runs/{job_id}/artifacts/<path>`.

### Shared Modal
- **Package Upload / Update Modal (`<dialog>`)**: Native `<dialog>` with `.zip` file picker posting `FormData` to `POST /api/capabilities`, retaining inline `detail` errors on `4xx`.

---

## 3. Navigation & Layout

```
Catalog (#/) ──► Detail (#/capabilities/:id) ──[POST .../runs -> 202]──► Run Monitor (#/capabilities/:id/runs/:jobId)
```

- **Top Navigation Bar**: `Capability Launcher` (`#/`) and `"Upload Capability"` modal button (no global run-polling across other views).
- **Fallbacks**: `404` responses or unknown hashes render an in-view not-found message with a link back to `#/`.
