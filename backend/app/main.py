"""FastAPI entrypoint for CutMind Agentic Video Editor."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.config import get_settings


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title="CutMind Agentic Video Editor API",
        version="0.1.0",
        description="Multimodal video indexing, tool-calling AI Director, Critic refinement, and FFmpeg compiler.",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_origin_regex=r"https://.*\.vercel\.app",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.mount("/media/renders", StaticFiles(directory=str(settings.renders_dir)), name="renders")
    app.mount("/media/uploads", StaticFiles(directory=str(settings.uploads_dir)), name="uploads")
    app.mount("/media/samples", StaticFiles(directory=str(settings.samples_dir)), name="samples")
    app.mount("/media/cache", StaticFiles(directory=str(settings.cache_dir)), name="cache")

    app.include_router(router, prefix="/api")
    return app


app = create_app()
