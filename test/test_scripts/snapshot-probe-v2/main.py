"""Snapshot isolation probe v2.0.0."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path


def load_params() -> dict:
    params_file = os.environ.get("CAPABILITY_PARAMS_FILE")
    if params_file and Path(params_file).is_file():
        return json.loads(Path(params_file).read_text(encoding="utf-8"))
    return {"sleep_seconds": 0.5, "new_param_v2": "updated-value"}


def main() -> int:
    params = load_params()
    sleep_seconds = float(params.get("sleep_seconds", 0.5))
    new_param_v2 = str(params.get("new_param_v2", "updated-value"))
    print(f"[snapshot] version=2.0.0 new_param_v2={new_param_v2}", flush=True)
    if sleep_seconds > 0:
        time.sleep(sleep_seconds)

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "v2_marker.txt").write_text("snapshot-v2\n", encoding="utf-8")
    (output_dir / "result.json").write_text(
        json.dumps(
            {
                "version": "2.0.0",
                "schema_v": 2,
                "sleep_seconds": sleep_seconds,
                "new_param_v2": new_param_v2,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print("[snapshot] version=2.0.0 completed", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
