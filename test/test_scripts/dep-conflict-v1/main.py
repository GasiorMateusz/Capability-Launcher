"""Dependency isolation probe pinning tabulate==0.8.10."""

from __future__ import annotations

import importlib.metadata
import json
import os
import sys
import time
from pathlib import Path

from tabulate import tabulate


def load_params() -> dict:
    params_file = os.environ.get("CAPABILITY_PARAMS_FILE")
    if params_file and Path(params_file).is_file():
        return json.loads(Path(params_file).read_text(encoding="utf-8"))
    return {"delay_seconds": 0.5}


def main() -> int:
    params = load_params()
    delay = float(params.get("delay_seconds", 0.5))
    pkg_version = importlib.metadata.version("tabulate")

    print(f"[venv] sys.prefix={sys.prefix} tabulate={pkg_version}", flush=True)
    print(tabulate([["dep-conflict-v1", pkg_version]], headers=["capability", "tabulate"], tablefmt="simple"), flush=True)

    if delay > 0:
        time.sleep(delay)

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "result.json").write_text(
        json.dumps(
            {
                "capability": "dep-conflict-v1",
                "expected_version": "0.8.10",
                "installed_version": pkg_version,
                "sys_prefix": sys.prefix,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
