"""Capabilities module contract stub (implemented in Phase 2)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter

from app.schemas import CapabilityDTO

router = APIRouter(tags=["capabilities"])


@dataclass(frozen=True, slots=True)
class CapabilityRecord:
    """In-memory representation of a registered capability package."""

    dto: CapabilityDTO
    capability_dir: Path
    entrypoint_path: Path
    uses_venv: bool
    venv_dir: Path | None


_catalog: dict[str, CapabilityRecord] = {}
_active_runs_checker: Callable[[str], bool] | None = None


def get_capability_record(capability_id: str) -> CapabilityRecord | None:
    """Return a capability record by normalized ID, or ``None`` if absent."""
    return _catalog.get(capability_id.lower())


def set_active_runs_checker(checker: Callable[[str], bool]) -> None:
    """Register callback used to detect active runs before update/delete."""
    global _active_runs_checker
    _active_runs_checker = checker


async def startup() -> None:
    """Initialize capability catalog on application startup."""


async def shutdown() -> None:
    """Cancel any background build tasks on application shutdown."""
