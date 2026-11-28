"""Single-command cross-platform verification runner for Capability Launcher."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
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


def _run_step(index: int, total: int, label: str, cmd: list[str], cwd: Path) -> None:
    print(f"\n=== [{index}/{total}] {label} ===")
    print(f"cwd: {cwd}")
    print(f"cmd: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=cwd, check=False)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Capability Launcher verification checks.")
    parser.add_argument(
        "mode",
        choices=("fast", "all"),
        nargs="?",
        default="fast",
        help="Verification mode: 'fast' (static + unit + build) or 'all' (fast + integration + E2E).",
    )
    args = parser.parse_args(argv)

    repo_root = _repo_root()
    backend_dir = repo_root / "backend"
    frontend_dir = repo_root / "frontend"
    backend_python = _backend_python(repo_root)

    if not backend_python.is_file():
        sys.stderr.write(f"Backend virtualenv python not found at {backend_python}\n")
        return 1

    npx_cmd = _resolve_npx()

    fast_steps: list[tuple[str, list[str], Path]] = [
        ("Ruff lint (backend)", [str(backend_python), "-m", "ruff", "check", "."], backend_dir),
        (
            "Ruff format check (backend)",
            [str(backend_python), "-m", "ruff", "format", "--check", "."],
            backend_dir,
        ),
        ("Mypy strict check (backend)", [str(backend_python), "-m", "mypy", "app"], backend_dir),
        (
            "Bandit security scan (backend)",
            [str(backend_python), "-m", "bandit", "-r", "app", "-x", "app/test_*.py", "-ll"],
            backend_dir,
        ),
        (
            "Vulture dead-code check (backend)",
            [str(backend_python), "-m", "vulture", "app", "--min-confidence", "80"],
            backend_dir,
        ),
        (
            "Pytest unit/API tests (backend)",
            [str(backend_python), "-m", "pytest", "-m", "not integration"],
            backend_dir,
        ),
        (
            "OpenAPI-to-TS drift check",
            [str(backend_python), str(repo_root / "scripts" / "generate_types.py"), "--check"],
            repo_root,
        ),
        ("TypeScript typecheck (frontend)", [npx_cmd, "tsc", "--noEmit"], frontend_dir),
        ("ESLint strict check (frontend)", [npx_cmd, "eslint", "src/"], frontend_dir),
        ("Vitest unit tests (frontend)", [npx_cmd, "vitest", "run"], frontend_dir),
        ("Vite production build (frontend)", [npx_cmd, "vite", "build"], frontend_dir),
    ]

    steps = list(fast_steps)
    if args.mode == "all":
        steps.extend(
            [
                (
                    "Pytest integration tests (backend)",
                    [str(backend_python), "-m", "pytest", "-m", "integration"],
                    backend_dir,
                ),
                ("Playwright E2E tests", [npx_cmd, "playwright", "test"], repo_root),
            ]
        )

    total = len(steps)
    for idx, (label, cmd, cwd) in enumerate(steps, start=1):
        _run_step(idx, total, label, cmd, cwd)

    print(f"\nAll {total} verification steps passed ({args.mode}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
