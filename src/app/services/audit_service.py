"""Audit trace logging and conversation history persistence."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db_models import AuditTrace, ChatMessage


def save_chat_message(
    session: Session,
    *,
    session_id: str,
    role: str,
    content: str,
    trace_id: str = "",
) -> ChatMessage:
    msg = ChatMessage(
        session_id=session_id,
        role=role,
        content=content,
        trace_id=trace_id,
    )
    session.add(msg)
    session.flush()
    return msg


def get_session_history(
    session: Session,
    session_id: str,
    limit: int = 20,
) -> list[ChatMessage]:
    stmt = (
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    rows = list(session.scalars(stmt).all())
    rows.reverse()
    return rows


def record_audit_trace(
    session: Session,
    *,
    trace_id: str,
    session_id: str,
    user_role: str,
    runtime_mode: str,
    user_query: str,
    tools_used: list[str],
    citations: list[dict[str, Any]],
    status: str,
    latency_ms: int,
) -> AuditTrace:
    trace = AuditTrace(
        trace_id=trace_id,
        session_id=session_id,
        user_role=user_role,
        runtime_mode=runtime_mode,
        user_query=user_query,
        tools_used_json=json.dumps(tools_used, ensure_ascii=False),
        citations_json=json.dumps(citations, ensure_ascii=False),
        status=status,
        latency_ms=latency_ms,
    )
    session.add(trace)
    session.flush()
    return trace


def list_audit_traces(session: Session, limit: int = 30) -> list[dict[str, Any]]:
    stmt = select(AuditTrace).order_by(AuditTrace.created_at.desc()).limit(limit)
    rows = list(session.scalars(stmt).all())
    return [
        {
            "trace_id": r.trace_id,
            "session_id": r.session_id,
            "user_role": r.user_role,
            "runtime_mode": r.runtime_mode,
            "user_query": r.user_query,
            "tools_used": json.loads(r.tools_used_json or "[]"),
            "citations": json.loads(r.citations_json or "[]"),
            "status": r.status,
            "latency_ms": r.latency_ms,
            "created_at": r.created_at,
        }
        for r in rows
    ]
