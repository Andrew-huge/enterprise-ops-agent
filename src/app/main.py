"""FastAPI application entry point with lifespan initialization and optional static frontend mount."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.v1 import chat, erp_tickets, knowledge, system
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.db import db_session, init_db
from app.services.erp_service import list_orders
from app.services.rag_service import get_rag_service

logger = logging.getLogger(__name__)


def _bootstrap_if_empty() -> None:
    """Auto-seed demo ERP/SOP data on first boot when database or vector store is empty."""
    settings = get_settings()
    init_db(settings)
    with db_session(settings) as session:
        has_orders = len(list_orders(session, limit=1)) > 0
    has_chunks = get_rag_service(settings).chunk_count() > 0

    if not has_orders or not has_chunks:
        try:
            # Import seed helper relative to repo root if available
            repo_root = Path(__file__).resolve().parents[2]
            seed_script = repo_root / "scripts" / "seed_data.py"
            if seed_script.exists():
                import importlib.util

                spec = importlib.util.spec_from_file_location("seed_data", seed_script)
                if spec and spec.loader:
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    summary = module.seed_all(settings)
                    logger.info("Auto-seeded initial ERP & SOP dataset: %s", summary)
        except Exception as exc:
            logger.warning("Auto-seed skipped due to error: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    _bootstrap_if_empty()
    logger.info("Application started in %s mode (%s)", settings.agent_runtime_mode, settings.app_env)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Enterprise Knowledge Base + Mock ERP & Ticketing AI Agent Web Platform",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(system.router)
    application.include_router(chat.router)
    application.include_router(knowledge.router)
    application.include_router(erp_tickets.router)

    # Serve lightweight frontend directly when running without Nginx (local dev convenience)
    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    if frontend_dir.exists():
        application.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return application


app = create_app()
