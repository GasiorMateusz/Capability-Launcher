"""Probe for nested package root, nested entrypoint, bundled non-.py assets, and minimal manifest."""

from __future__ import annotations

import json
from pathlib import Path


def main() -> int:
    asset_path = Path(__file__).resolve().parent.parent / "assets" / "template.txt"
    asset_text = asset_path.read_text(encoding="utf-8").strip()
    print(f"[asset] {asset_path.name}: {asset_text}", flush=True)

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "result.json").write_text(
        json.dumps({"asset_loaded": True, "asset_text": asset_text}, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
