"""Build valid and invalid capability .zip test artifacts from test/test_scripts/."""

from __future__ import annotations

import json
import stat
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = ROOT / "test_scripts"
PACKAGES_DIR = ROOT / "packages"
INVALID_DIR = ROOT / "invalid_packages"


def build_valid_packages() -> list[Path]:
    """Zip each capability subdirectory under test_scripts/ into test/packages/."""
    PACKAGES_DIR.mkdir(parents=True, exist_ok=True)
    built: list[Path] = []

    for cap_dir in sorted(p for p in SCRIPTS_DIR.iterdir() if p.is_dir()):
        if not any(cap_dir.rglob("manifest.json")):
            continue
        zip_path = PACKAGES_DIR / f"{cap_dir.name}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(cap_dir.rglob("*")):
                if item.is_file() and "__pycache__" not in item.parts and item.suffix != ".pyc":
                    zf.write(item, arcname=item.relative_to(cap_dir).as_posix())
            if cap_dir.name == "nested-assets-probe":
                zf.writestr("__MACOSX/._manifest.json", "macOS resource fork metadata\n")
        built.append(zip_path)

    snapshot_dir = SCRIPTS_DIR / "snapshot-probe"
    if snapshot_dir.is_dir():
        nocase_manifest = json.loads((snapshot_dir / "manifest.json").read_text(encoding="utf-8"))
        nocase_manifest["id"] = "Snapshot-Probe"
        nocase_manifest["title"] = "Update Lock & Rebuild Probe (NOCASE)"
        nocase_manifest["description"] = (
            "Mixed-case ID variant (Snapshot-Probe) for id.lower() normalization and uniqueness checks."
        )
        nocase_manifest["version"] = "1.1.0"
        nocase_zip = write_zip_entries(
            PACKAGES_DIR / "snapshot-probe-nocase.zip",
            {
                "manifest.json": json.dumps(nocase_manifest, indent=2),
                "main.py": (snapshot_dir / "main.py").read_text(encoding="utf-8"),
            },
        )
        built.append(nocase_zip)

    return built


def write_zip_entries(zip_path: Path, entries: dict[str, str | bytes], compresslevel: int | None = None) -> Path:
    """Create a zip archive from an arcname -> content mapping."""
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=compresslevel) as zf:
        for arcname, content in entries.items():
            zf.writestr(arcname, content)
    return zip_path


def write_symlink_zip(zip_path: Path, valid_manifest: str) -> Path:
    """Create a zip archive containing a Unix symlink entry."""
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", valid_manifest)
        zf.writestr("main.py", "print('ok')\n")
        info = zipfile.ZipInfo("link.txt")
        info.create_system = 3  # Unix
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    return zip_path


def build_invalid_packages() -> list[Path]:
    """Generate negative-test capability archives for upload validation and build failures."""
    INVALID_DIR.mkdir(parents=True, exist_ok=True)

    valid_manifest = json.dumps(
        {
            "id": "invalid-test",
            "title": "Invalid Test Capability",
            "version": "1.0.0",
            "entrypoint": "main.py",
        },
        indent=2,
    )

    not_a_zip = INVALID_DIR / "not-a-zip.zip"
    not_a_zip.write_bytes(b"NOT A VALID ZIP ARCHIVE\x00\x01\x02\n")

    zipbomb_entries: dict[str, str | bytes] = {
        "manifest.json": valid_manifest,
        "main.py": "print('ok')\n",
    }
    for idx in range(1001):
        zipbomb_entries[f"entries/f_{idx:04d}.txt"] = ""

    artifacts = [
        not_a_zip,
        write_zip_entries(
            INVALID_DIR / "missing-manifest.zip",
            {
                "main.py": "print('missing manifest')\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-multiple-manifests.zip",
            {
                "manifest.json": valid_manifest,
                "sub/manifest.json": valid_manifest,
                "main.py": "print('ok')\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-outside-root.zip",
            {
                "pkg/manifest.json": valid_manifest,
                "pkg/main.py": "print('ok')\n",
                "outside.txt": "entry outside package root\n",
            },
        ),
        write_symlink_zip(INVALID_DIR / "invalid-symlink.zip", valid_manifest),
        write_zip_entries(
            INVALID_DIR / "invalid-zipbomb-size.zip",
            {
                "manifest.json": valid_manifest,
                "main.py": "print('ok')\n",
                "bomb.bin": b"\x00" * (101 * 1024 * 1024),
            },
            compresslevel=9,
        ),
        write_zip_entries(INVALID_DIR / "invalid-zipbomb-entries.zip", zipbomb_entries),
        write_zip_entries(
            INVALID_DIR / "invalid-zero-py.zip",
            {
                "manifest.json": valid_manifest,
                "README.txt": "No Python entrypoint present.\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-syntax.zip",
            {
                "manifest.json": valid_manifest,
                "main.py": "def broken(:\n    pass\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-multi-py.zip",
            {
                "manifest.json": valid_manifest,
                "main.py": "print('main')\n",
                "helper.py": "print('helper')\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-entrypoint-mismatch.zip",
            {
                "manifest.json": json.dumps(
                    {
                        "id": "invalid-entrypoint-mismatch",
                        "title": "Entrypoint Mismatch",
                        "version": "1.0.0",
                        "entrypoint": "app.py",
                    },
                    indent=2,
                ),
                "main.py": "print('wrong filename')\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-manifest.zip",
            {
                "manifest.json": json.dumps({"id": "bad id!", "title": ""}),
                "main.py": "print('ok')\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-manifest-json.zip",
            {
                "manifest.json": "{invalid json: [unterminated",
                "main.py": "print('ok')\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-manifest-schema.zip",
            {
                "manifest.json": json.dumps(
                    {
                        "id": "invalid-manifest-schema",
                        "title": "Invalid Schema Types",
                        "version": "1.0.0",
                        "entrypoint": "main.py",
                        "parameters_schema": ["not", "an", "object"],
                        "timeout_seconds": 0,
                    },
                    indent=2,
                ),
                "main.py": "print('ok')\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-jsonschema.zip",
            {
                "manifest.json": json.dumps(
                    {
                        "id": "invalid-jsonschema",
                        "title": "Invalid JSON Schema",
                        "version": "1.0.0",
                        "entrypoint": "main.py",
                        "parameters_schema": {"type": "not-a-valid-json-schema-type"},
                    },
                    indent=2,
                ),
                "main.py": "print('ok')\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-traversal.zip",
            {
                "manifest.json": valid_manifest,
                "main.py": "print('ok')\n",
                "../evil.txt": "path traversal payload\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-traversal-abs.zip",
            {
                "manifest.json": valid_manifest,
                "main.py": "print('ok')\n",
                "/etc/passwd": "absolute path traversal payload\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-traversal-nested.zip",
            {
                "manifest.json": valid_manifest,
                "main.py": "print('ok')\n",
                "subdir/../../evil.txt": "nested path traversal payload\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "invalid-requirements.zip",
            {
                "manifest.json": json.dumps(
                    {
                        "id": "invalid-requirements",
                        "title": "Malformed Requirements Syntax",
                        "version": "1.0.0",
                        "entrypoint": "main.py",
                    },
                    indent=2,
                ),
                "main.py": "print('ok')\n",
                "requirements.txt": "===broken-specifier\n--invalid-pip-flag\n",
            },
        ),
        write_zip_entries(
            INVALID_DIR / "build-fail-pip.zip",
            {
                "manifest.json": json.dumps(
                    {
                        "id": "build-fail-pip",
                        "title": "Broken Pip Dependency",
                        "description": "Valid upload that triggers build_failed during async pip install.",
                        "author": "qa-team",
                        "version": "1.0.0",
                        "entrypoint": "main.py",
                        "tags": ["negative-test"],
                    },
                    indent=2,
                ),
                "main.py": "print('unreachable')\n",
                "requirements.txt": "nonexistent-capability-launcher-pkg-99999==0.0.1\n",
            },
        ),
    ]
    return artifacts


def main() -> int:
    valid = build_valid_packages()
    invalid = build_invalid_packages()
    print(f"Built {len(valid)} valid package(s) in {PACKAGES_DIR}")
    for path in valid:
        print(f"  - {path.name}")
    print(f"Built {len(invalid)} invalid/negative package(s) in {INVALID_DIR}")
    for path in invalid:
        print(f"  - {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
