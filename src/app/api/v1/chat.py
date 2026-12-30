"""SSE streaming chat and session history endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.agent.orchestrator import AgentOrchestrator
from app.core.config import Settings, get_settings
from app.core.security import resolve_user_role, verify_api_token
from app.models.schemas import ChatHistoryItem, ChatRequest
from app.services.audit_service import get_session_history
from app.services.db import db_session

router = APIRouter(prefix="/api/v1", tags=["chat"], dependencies=[Depends(verify_api_token)])


@router.post("/chat/stream")
async def chat_stream(
    payload: ChatRequest,
    user_role: str = Depends(resolve_user_role),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    orchestrator = AgentOrchestrator(settings)
    generator = orchestrator.stream_chat(
        session_id=payload.session_id,
        message=payload.message,
        user_role=user_role,
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/sessions/{session_id}/history", response_model=list[ChatHistoryItem])
def session_history(
    session_id: str,
    limit: int = 30,
    settings: Settings = Depends(get_settings),
) -> list[ChatHistoryItem]:
    with db_session(settings) as session:
        rows = get_session_history(session, session_id=session_id, limit=min(limit, 100))
        return [ChatHistoryItem.model_validate(r) for r in rows]
