"""Streaming countdown probe with custom entrypoint (runner.py) for run lifecycle testing."""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path


def load_params() -> dict:
    """Load parameters from CAPABILITY_PARAMS_FILE or defaults."""
    params_file = os.environ.get("CAPABILITY_PARAMS_FILE")
    if params_file and Path(params_file).is_file():
        return json.loads(Path(params_file).read_text(encoding="utf-8"))
    return {"steps": 5, "delay_seconds": 0.5, "emit_stderr": True, "exit_code": 0}


def main() -> int:
    params = load_params()
    steps = int(params.get("steps", 5))
    delay_seconds = float(params.get("delay_seconds", 0.5))
    emit_stderr = bool(params.get("emit_stderr", True))
    exit_code = int(params.get("exit_code", 0))

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)
    ticks_log = output_dir / "ticks.log"

    def handle_sigterm(_signum: int, _frame: object) -> None:
        print("[signal] Received termination signal, flushing partial output.", file=sys.stderr, flush=True)
        raise SystemExit(143)

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_sigterm)

    completed_steps: list[int] = []
    with ticks_log.open("w", encoding="utf-8") as log_file:
        for step in range(1, steps + 1):
            msg = f"tick {step}/{steps}"
            print(f"[stdout] {msg}", flush=True)
            log_file.write(msg + "\n")
            log_file.flush()
            completed_steps.append(step)

            if emit_stderr and step % 2 == 0:
                print(f"[stderr] checkpoint at step {step}", file=sys.stderr, flush=True)

            if delay_seconds > 0 and step < steps:
                time.sleep(delay_seconds)

    (output_dir / "result.json").write_text(
        json.dumps(
            {
                "steps_requested": steps,
                "steps_completed": len(completed_steps),
                "target_exit_code": exit_code,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[exit] Finishing with code {exit_code}", flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
