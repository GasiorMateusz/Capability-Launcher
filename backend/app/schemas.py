"""
Capability Launcher — Shared Pydantic v2 DTOs (single source of truth; TypeScript
types can be generated directly from FastAPI's `/openapi.json`).

Derived from: `docs/System_Design/api-plan.md`
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field

CapabilityId = Annotated[
    str,
    AfterValidator(str.lower),
    Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_-]+$",
        description=(
            "Slug from manifest.json (1-64 chars, [a-zA-Z0-9_-], normalized to id.lower())."
        ),
    ),
]

BuildStatus = Literal["building", "ready", "build_failed"]
RunStatus = Literal["queued", "running", "completed", "failed", "killed", "timed_out"]


class HealthResponse(BaseModel):
    """Health check response payload for `GET /api/health`."""

    status: Literal["ok"]


class ErrorResponse(BaseModel):
    """Standard API error payload (`{\"detail\": \"<message>\" | [...]}`)."""

    detail: str | list[dict[str, Any]]


class RunEntity(BaseModel):
    """In-memory execution entity (logs/workspace live under DATA_DIR during active lifecycle)."""

    job_id: str = Field(min_length=1)
    capability_id: CapabilityId
    status: RunStatus
    interactive: bool = False
    exit_code: int | None = None
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class CapabilityManifest(BaseModel):
    """Validated `manifest.json` contract inside an uploaded `.zip` package."""

    id: CapabilityId
    title: str = Field(min_length=1)
    description: str = ""
    author: str = ""
    version: str = Field(min_length=1)
    entrypoint: str = "main.py"
    interactive: bool = False
    tags: list[str] = Field(default_factory=list)
    parameters_schema: dict[str, Any] = Field(default_factory=dict)


class CapabilityDTO(BaseModel):
    """Capability item returned by list, detail, and upload endpoints."""

    id: CapabilityId
    title: str
    description: str
    author: str
    entrypoint: str
    interactive: bool = False
    tags: list[str]
    version: str
    build_status: BuildStatus
    build_error: str | None = None
    parameters_schema: dict[str, Any]
    updated_at: datetime


class RunListResponseDTO(BaseModel):
    """Capacity-annotated response for `GET /api/runs`."""

    items: list[RunEntity]
    active_count: int = Field(ge=0)
    max_concurrent: int = Field(ge=1)
    queued_count: int = Field(ge=0)
    max_queued: int = Field(ge=0)


class ArtifactItemDTO(BaseModel):
    """Single output artifact metadata entry."""

    path: str
    size_bytes: int = Field(ge=0)


class RunExitEventDTO(BaseModel):
    """JSON payload for SSE `event: exit` on `GET /api/runs/{job_id}/stream`."""

    status: Literal["completed", "failed", "killed", "timed_out"]
    exit_code: int | None = None
    finished_at: datetime


class RunStdinRequest(BaseModel):
    """Request payload for `POST /api/runs/{job_id}/stdin`."""

    input: str = Field(default="", max_length=65536)
    eof: bool = False
