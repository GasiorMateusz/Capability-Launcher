"""Runs module contract stub (implemented in Phase 2)."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["runs"])

_active_run_capabilities: set[str] = set()


def has_active_runs(capability_id: str) -> bool:
    """Return whether the given capability ID currently has running jobs."""
    return capability_id.lower() in _active_run_capabilities


async def startup() -> None:
    """Prune stale run artifacts/logs and reset run state on startup."""


async def shutdown() -> None:
    """Terminate any active subprocesses cleanly on application shutdown."""
