"""Probe for nested schemas, multi-step stdin, nested artifacts, and invalid result.json."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def load_params() -> dict:
    """Load parameters from CAPABILITY_PARAMS_FILE or return defaults."""
    params_file = os.environ.get("CAPABILITY_PARAMS_FILE")
    if params_file and Path(params_file).is_file():
        return json.loads(Path(params_file).read_text(encoding="utf-8"))
    return {
        "malformed_result_json": True,
        "oversized_result_json": False,
        "stdin_prompts": 0,
        "labels": ["alpha", "beta"],
        "metadata": {"env": "staging", "retries": 2},
    }


def main() -> int:
    params = load_params()
    malformed = bool(params.get("malformed_result_json", True))
    oversized = bool(params.get("oversized_result_json", False))
    stdin_prompts = int(params.get("stdin_prompts", 0))

    responses: list[str] = []
    for idx in range(1, stdin_prompts + 1):
        try:
            answer = input(f"Prompt {idx}/{stdin_prompts}: ").strip()
            responses.append(answer)
            print(f"[stdin-{idx}] {answer}", flush=True)
        except EOFError:
            print(f"[stdin-{idx}-eof] EOF received", file=sys.stderr, flush=True)
            break

    output_dir = Path("output")
    nested_dir = output_dir / "reports"
    nested_dir.mkdir(parents=True, exist_ok=True)

    (nested_dir / "nested_summary.txt").write_text(
        json.dumps({"params": params, "stdin_responses": responses}, indent=2) + "\n",
        encoding="utf-8",
    )
    (output_dir / "binary_blob.bin").write_bytes(b"\x00\x01\x02CAPABILITY_BIN\xff\xfe")

    result_path = output_dir / "result.json"
    if oversized:
        result_path.write_text(
            json.dumps({"oversized": True, "padding": "A" * (1024 * 1024 + 1024)}),
            encoding="utf-8",
        )
        print("[artifact] Wrote >1 MiB output/result.json", flush=True)
    elif malformed:
        result_path.write_text("{invalid json: [unterminated", encoding="utf-8")
        print("[artifact] Wrote intentionally malformed output/result.json", flush=True)
    else:
        result_path.write_text(
            json.dumps({"ok": True, "params": params, "stdin_responses": responses}, indent=2),
            encoding="utf-8",
        )
        print("[artifact] Wrote valid output/result.json", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
