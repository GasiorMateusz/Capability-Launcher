"""Interactive Greeter capability for smoke-testing params, streaming, stdin, and artifacts."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path


def load_params() -> dict:
    """Load validated parameters from CAPABILITY_PARAMS_FILE or defaults."""
    params_file = os.environ.get("CAPABILITY_PARAMS_FILE")
    if params_file and Path(params_file).is_file():
        return json.loads(Path(params_file).read_text(encoding="utf-8"))
    return {"name": "World", "repeat": 2, "tone": "friendly", "interactive": False}


def format_greeting(name: str, tone: str) -> str:
    """Format a greeting line according to the selected tone."""
    if tone == "formal":
        return f"Good day, {name}."
    if tone == "concise":
        return f"Hi {name}"
    return f"Hello, {name}! Welcome to Capability Launcher."


def main() -> int:
    params = load_params()
    name = str(params.get("name", "World"))
    repeat = int(params.get("repeat", 2))
    tone = str(params.get("tone", "friendly"))
    interactive = bool(params.get("interactive", False))

    print(f"[start] tone={tone} repeat={repeat} interactive={interactive}", flush=True)
    print("[stderr-check] diagnostic stream is active", file=sys.stderr, flush=True)

    greetings: list[str] = []
    for idx in range(1, repeat + 1):
        line = f"[{idx}/{repeat}] {format_greeting(name, tone)}"
        greetings.append(line)
        print(line, flush=True)

    stdin_reply: str | None = None
    if interactive:
        try:
            stdin_reply = input("Enter confirmation note (stdin): ").strip()
            print(f"[stdin-received] {stdin_reply}", flush=True)
        except EOFError:
            print("[stdin-eof] No interactive stdin received.", file=sys.stderr, flush=True)

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)

    result_payload = {
        "capability": "interactive-greeter",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "params": params,
        "greetings": greetings,
        "stdin_reply": stdin_reply,
    }
    (output_dir / "result.json").write_text(
        json.dumps(result_payload, indent=2),
        encoding="utf-8",
    )
    (output_dir / "summary.txt").write_text(
        "\n".join(greetings) + (f"\nStdin: {stdin_reply}" if stdin_reply is not None else "") + "\n",
        encoding="utf-8",
    )

    print("[done] Wrote output/result.json and output/summary.txt", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
