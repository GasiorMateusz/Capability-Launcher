"""Ring-buffer overflow probe emitting >10 MB of indexed lines."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def load_params() -> dict:
    """Load parameters from CAPABILITY_PARAMS_FILE or defaults."""
    params_file = os.environ.get("CAPABILITY_PARAMS_FILE")
    if params_file and Path(params_file).is_file():
        return json.loads(Path(params_file).read_text(encoding="utf-8"))
    return {"target_mb": 11.0, "line_bytes": 1024, "include_stderr": True, "delay_ms": 0}


def main() -> int:
    params = load_params()
    target_bytes = int(float(params.get("target_mb", 11.0)) * 1024 * 1024)
    line_bytes = max(64, int(params.get("line_bytes", 1024)))
    include_stderr = bool(params.get("include_stderr", True))
    delay_ms = int(params.get("delay_ms", 0))

    emitted_bytes = 0
    line_index = 0
    pad_len = max(1, line_bytes - 32)
    filler = "X" * pad_len

    while emitted_bytes < target_bytes:
        line_index += 1
        line = f"[{line_index:07d}] {filler}"
        if include_stderr and line_index % 100 == 0:
            print(line, file=sys.stderr, flush=True)
        else:
            print(line, flush=True)
        emitted_bytes += len(line.encode("utf-8")) + 1

        if delay_ms > 0 and line_index % 500 == 0:
            time.sleep(delay_ms / 1000.0)

    tail_marker = f"[tail-marker] last_line_index={line_index} total_bytes={emitted_bytes}"
    print(tail_marker, flush=True)

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "result.json").write_text(
        json.dumps(
            {
                "lines_emitted": line_index + 1,
                "bytes_emitted": emitted_bytes + len(tail_marker.encode("utf-8")) + 1,
                "target_bytes": target_bytes,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
