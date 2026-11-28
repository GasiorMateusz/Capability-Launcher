"""Generate and drift-check frontend TypeScript types from FastAPI OpenAPI schema."""

from __future__ import annotations

import argparse
import difflib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _backend_python(repo_root: Path) -> Path:
    if sys.platform == "win32":
        return repo_root / "backend" / ".venv" / "Scripts" / "python.exe"
    return repo_root / "backend" / ".venv" / "bin" / "python"


def _resolve_npx() -> str:
    npx_path = shutil.which("npx.cmd") or shutil.which("npx")
    if npx_path is None:
        raise RuntimeError("Could not find 'npx.cmd' or 'npx' on PATH.")
    return npx_path


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n")


def _render_typescript(repo_root: Path) -> str:
    backend_dir = repo_root / "backend"
    frontend_dir = repo_root / "frontend"

    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))

    from app.main import app  # noqa: PLC0415

    openapi_schema = app.openapi()
    npx_cmd = _resolve_npx()

    with tempfile.TemporaryDirectory(prefix="openapi-ts-") as tmpdir:
        tmp_path = Path(tmpdir)
        schema_file = tmp_path / "openapi.json"
        out_file = tmp_path / "types.ts"
        schema_file.write_text(json.dumps(openapi_schema, indent=2), encoding="utf-8")

        result = subprocess.run(
            [npx_cmd, "openapi-typescript", str(schema_file), "-o", str(out_file)],
            cwd=frontend_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            sys.stderr.write(result.stdout)
            sys.stderr.write(result.stderr)
            raise RuntimeError(f"openapi-typescript failed with exit code {result.returncode}")

        return _normalize_newlines(out_file.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate or verify frontend/src/types.ts from FastAPI OpenAPI schema."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify frontend/src/types.ts matches FastAPI /openapi.json without modifying files.",
    )
    args = parser.parse_args(argv)

    repo_root = _repo_root()
    if importlib.util.find_spec("fastapi") is None:
        venv_python = _backend_python(repo_root)
        if not venv_python.is_file():
            sys.stderr.write(f"Backend virtualenv python not found: {venv_python}\n")
            return 1
        cmd = [str(venv_python), str(Path(__file__).resolve())]
        if args.check:
            cmd.append("--check")
        return subprocess.run(cmd, cwd=repo_root, check=False).returncode

    types_path = repo_root / "frontend" / "src" / "types.ts"
    generated = _render_typescript(repo_root)

    if args.check:
        if not types_path.is_file():
            sys.stderr.write(
                f"Missing {types_path}. Run `python scripts/generate_types.py` to generate it.\n"
            )
            return 1
        existing = _normalize_newlines(types_path.read_text(encoding="utf-8"))
        if existing != generated:
            diff = "".join(
                difflib.unified_diff(
                    existing.splitlines(keepends=True),
                    generated.splitlines(keepends=True),
                    fromfile="frontend/src/types.ts (committed)",
                    tofile="frontend/src/types.ts (expected from /openapi.json)",
                )
            )
            sys.stderr.write("OpenAPI TypeScript drift detected!\n")
            sys.stderr.write(diff)
            sys.stderr.write("\nRun `python scripts/generate_types.py` to regenerate.\n")
            return 1
        print("OpenAPI TypeScript types are up to date (zero drift).")
        return 0

    types_path.parent.mkdir(parents=True, exist_ok=True)
    types_path.write_text(generated, encoding="utf-8", newline="\n")
    print(f"Generated {types_path.relative_to(repo_root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
