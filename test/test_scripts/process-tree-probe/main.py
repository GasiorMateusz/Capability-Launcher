"""Process-group cleanup and blast-radius probe capability."""

from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def load_params() -> dict:
    """Load parameters from CAPABILITY_PARAMS_FILE or defaults."""
    params_file = os.environ.get("CAPABILITY_PARAMS_FILE")
    if params_file and Path(params_file).is_file():
        return json.loads(Path(params_file).read_text(encoding="utf-8"))
    return {"mode": "sleep", "child_count": 2, "duration_seconds": 30.0, "ignore_sigterm": False}


def main() -> int:
    params = load_params()
    mode = str(params.get("mode", "sleep"))
    child_count = int(params.get("child_count", 2))
    duration_seconds = float(params.get("duration_seconds", 30.0))
    ignore_sigterm = bool(params.get("ignore_sigterm", False))

    if ignore_sigterm and hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        print("[signal] SIGTERM ignored; expecting SIGKILL escalation", flush=True)

    children: list[subprocess.Popen[str]] = []
    child_code = (
        "import signal, time; "
        + ("signal.signal(signal.SIGTERM, signal.SIG_IGN); " if ignore_sigterm and hasattr(signal, 'SIGTERM') else "")
        + f"time.sleep({duration_seconds + 60})"
    )
    for _ in range(child_count):
        proc = subprocess.Popen([sys.executable, "-c", child_code])
        children.append(proc)

    child_pids = [p.pid for p in children]
    print(f"[pid] parent={os.getpid()} children={child_pids}", flush=True)

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "probe_state.json").write_text(
        json.dumps({"parent_pid": os.getpid(), "child_pids": child_pids, "mode": mode}, indent=2),
        encoding="utf-8",
    )

    try:
        if mode == "exception":
            raise RuntimeError("Intentional unhandled exception for blast-radius testing.")
        if mode == "nonzero_exit":
            print("[exit] Returning exit code 7", file=sys.stderr, flush=True)
            return 7
        if mode == "sigsegv":
            print("[crash] Triggering SIGSEGV", file=sys.stderr, flush=True)
            if hasattr(signal, "SIGSEGV"):
                os.kill(os.getpid(), signal.SIGSEGV)
            ctypes.string_at(0)

        time.sleep(duration_seconds)
        (output_dir / "result.json").write_text(
            json.dumps({"status": "finished", "parent_pid": os.getpid(), "child_pids": child_pids}, indent=2),
            encoding="utf-8",
        )
        return 0
    finally:
        for proc in children:
            if proc.poll() is None:
                proc.kill() if ignore_sigterm else proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
