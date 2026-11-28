"""FastAPI application entrypoint, lifespan wiring, health check, and static UI mount."""

from __future__ import annotations

import asyncio
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import capabilities, runs
from app.config import get_settings
from app.schemas import HealthResponse


def _verify_data_dir_writable(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    probe_fd, probe_path = tempfile.mkstemp(prefix=".health_", dir=data_dir)
    os.close(probe_fd)
    Path(probe_path).unlink(missing_ok=True)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    capabilities.set_active_runs_checker(runs.has_active_runs)
    await runs.startup()
    await capabilities.startup()
    try:
        yield
    finally:
        await runs.shutdown()
        await capabilities.shutdown()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    fastapi_app = FastAPI(
        title="Capability Launcher",
        version="0.1.0",
        lifespan=_lifespan,
    )

    if settings.cors_origins:
        fastapi_app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @fastapi_app.get("/api/health", response_model=HealthResponse, tags=["health"])
    async def health_check() -> HealthResponse:
        data_dir = get_settings().data_dir
        try:
            await asyncio.to_thread(_verify_data_dir_writable, data_dir)
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"DATA_DIR is unreachable or unwritable: {data_dir}",
            ) from exc
        return HealthResponse(status="ok")

    fastapi_app.include_router(capabilities.router)
    fastapi_app.include_router(runs.router)

    frontend_dist_dir = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
    if frontend_dist_dir.is_dir():
        fastapi_app.mount(
            "/",
            StaticFiles(directory=frontend_dist_dir, html=True),
            name="frontend",
        )

    return fastapi_app


app = create_app()
