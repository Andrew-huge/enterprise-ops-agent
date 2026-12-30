"""System health, masked runtime config, and audit trace inspection endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.core.security import verify_api_token
from app.models.schemas import AuditTraceOut, HealthResponse
from app.services.audit_service import list_audit_traces
from app.services.db import check_db_health, db_session
from app.services.rag_service import get_rag_service

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health_check(settings: Settings = Depends(get_settings)) -> HealthResponse:
    db_ok = check_db_health(settings)
    try:
        chunks = get_rag_service(settings).chunk_count()
        vec_status = "ok"
    except Exception:
        chunks = 0
        vec_status = "degraded"
    overall = "ok" if db_ok and vec_status == "ok" else "degraded"
    return HealthResponse(
        status=overall,
        database="ok" if db_ok else "error",
        vector_store=vec_status,
        indexed_chunks=chunks,
        config=settings.masked_summary(),
    )


@router.get("/api/v1/system/config", dependencies=[Depends(verify_api_token)])
def system_config(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return settings.masked_summary()


@router.get(
    "/api/v1/audit/traces",
    response_model=list[AuditTraceOut],
    dependencies=[Depends(verify_api_token)],
)
def get_audit_traces(
    limit: int = 25,
    settings: Settings = Depends(get_settings),
) -> list[AuditTraceOut]:
    with db_session(settings) as session:
        rows = list_audit_traces(session, limit=min(limit, 100))
        return [AuditTraceOut(**r) for r in rows]
