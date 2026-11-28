"""CSV Cleaner capability for testing file staging, requirements.txt venvs, and output artifacts."""

from __future__ import annotations

import csv
import json
import os
import sys
from pathlib import Path

from tabulate import tabulate


def load_params() -> dict:
    """Load parameters from CAPABILITY_PARAMS_FILE or defaults."""
    params_file = os.environ.get("CAPABILITY_PARAMS_FILE")
    if params_file and Path(params_file).is_file():
        return json.loads(Path(params_file).read_text(encoding="utf-8"))
    return {"input_file": "", "delimiter": ",", "trim_whitespace": True, "drop_empty_rows": True}


def resolve_input_file(raw_value: str) -> Path:
    """Resolve a staged filename inside input/ or an explicit relative path."""
    candidate = Path(raw_value)
    if candidate.is_file():
        return candidate
    staged = Path("input") / candidate.name
    if staged.is_file():
        return staged
    raise FileNotFoundError(f"Staged input file not found: {raw_value}")


def main() -> int:
    params = load_params()
    delimiter = str(params.get("delimiter", ","))
    trim_whitespace = bool(params.get("trim_whitespace", True))
    drop_empty_rows = bool(params.get("drop_empty_rows", True))

    try:
        source_path = resolve_input_file(str(params["input_file"]))
    except (KeyError, FileNotFoundError) as exc:
        print(f"[error] {exc}", file=sys.stderr, flush=True)
        return 1

    print(f"[read] Processing {source_path} (delimiter={delimiter!r})", flush=True)

    with source_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        raw_rows = list(reader)

    cleaned_rows: list[list[str]] = []
    dropped_count = 0
    for row in raw_rows:
        processed = [cell.strip() if trim_whitespace else cell for cell in row]
        if drop_empty_rows and all(cell == "" for cell in processed):
            dropped_count += 1
            continue
        cleaned_rows.append(processed)

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)

    cleaned_csv_path = output_dir / "cleaned.csv"
    with cleaned_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=delimiter)
        writer.writerows(cleaned_rows)

    if cleaned_rows:
        headers = cleaned_rows[0]
        body = cleaned_rows[1:]
        print(tabulate(body, headers=headers, tablefmt="github"), flush=True)

    result_payload = {
        "source_file": source_path.name,
        "rows_in": len(raw_rows),
        "rows_out": len(cleaned_rows),
        "rows_dropped": dropped_count,
        "output_artifact": "cleaned.csv",
    }
    (output_dir / "result.json").write_text(
        json.dumps(result_payload, indent=2),
        encoding="utf-8",
    )

    print(f"[done] Cleaned {len(cleaned_rows)} rows -> output/cleaned.csv", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
