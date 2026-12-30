"""Mock enterprise ticketing service with idempotent duplicate guard and escalation."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db_models import SupportTicket

SLA_MAP = {
    "P0": "30分钟内紧急响应，启动先行补发/专班介入",
    "P1": "2小时内响应，12小时内给出兜底履约方案",
    "P2": "4小时内响应，24小时内闭环处理",
    "P3": "24小时内常规响应",
}


def list_tickets(
    session: Session,
    order_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[SupportTicket]:
    stmt = select(SupportTicket)
    if order_id:
        stmt = stmt.where(SupportTicket.order_id == order_id.strip().upper())
    if status:
        stmt = stmt.where(SupportTicket.status == status.strip().upper())
    stmt = stmt.order_by(SupportTicket.created_at.desc()).limit(limit)
    return list(session.scalars(stmt).all())


def query_tickets_dict(
    session: Session,
    order_id: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    rows = list_tickets(session, order_id=order_id, status=status)
    return {
        "count": len(rows),
        "tickets": [
            {
                "ticket_id": t.ticket_id,
                "order_id": t.order_id,
                "category": t.category,
                "priority": t.priority,
                "status": t.status,
                "title": t.title,
                "description": t.description,
                "created_by_role": t.created_by_role,
                "sla_target": t.sla_target,
            }
            for t in rows
        ],
    }


def create_ticket(
    session: Session,
    *,
    order_id: str,
    category: str,
    priority: str,
    title: str,
    description: str,
    created_by_role: str,
) -> dict[str, Any]:
    norm_order = order_id.strip().upper()
    norm_priority = priority.strip().upper()
    if norm_priority not in SLA_MAP:
        norm_priority = "P2"

    # Idempotency guard: avoid creating duplicate open tickets for the same order + category
    existing_stmt = select(SupportTicket).where(
        SupportTicket.order_id == norm_order,
        SupportTicket.category == category,
        SupportTicket.status.in_(["OPEN", "ESCALATED"]),
    )
    existing = session.scalars(existing_stmt).first()
    if existing:
        return {
            "created": False,
            "deduplicated": True,
            "ticket_id": existing.ticket_id,
            "order_id": existing.order_id,
            "category": existing.category,
            "priority": existing.priority,
            "status": existing.status,
            "sla_target": existing.sla_target,
            "message": f"订单 {norm_order} 已存在未关闭的同类工单 {existing.ticket_id}，已自动触发幂等防重未重复建单。",
        }

    ticket_id = f"TKT-{datetime.now(UTC).strftime('%Y%m%d')}-{uuid4().hex[:4].upper()}"
    ticket = SupportTicket(
        ticket_id=ticket_id,
        order_id=norm_order,
        category=category,
        priority=norm_priority,
        status="OPEN",
        title=title.strip()[:200],
        description=description.strip(),
        created_by_role=created_by_role,
        sla_target=SLA_MAP[norm_priority],
    )
    session.add(ticket)
    session.flush()
    return {
        "created": True,
        "deduplicated": False,
        "ticket_id": ticket.ticket_id,
        "order_id": ticket.order_id,
        "category": ticket.category,
        "priority": ticket.priority,
        "status": ticket.status,
        "title": ticket.title,
        "sla_target": ticket.sla_target,
        "message": f"已成功创建 {ticket.priority} 工单 {ticket.ticket_id}。",
    }


def escalate_ticket(
    session: Session,
    *,
    ticket_id: str,
    new_priority: str,
    reason: str,
    operator_role: str,
) -> dict[str, Any]:
    norm_id = ticket_id.strip().upper()
    ticket = session.get(SupportTicket, norm_id)
    if not ticket:
        return {
            "updated": False,
            "ticket_id": norm_id,
            "message": f"未找到工单 {norm_id}，请先查询工单列表核实编号。",
        }
    target_priority = new_priority.strip().upper()
    if target_priority not in SLA_MAP:
        target_priority = "P0"

    old_priority = ticket.priority
    ticket.priority = target_priority
    ticket.status = "ESCALATED"
    ticket.sla_target = SLA_MAP[target_priority]
    ticket.description = f"{ticket.description}\n[升级记录 by {operator_role}]: {reason.strip()}"
    ticket.updated_at = datetime.now(UTC)
    session.flush()
    return {
        "updated": True,
        "ticket_id": ticket.ticket_id,
        "order_id": ticket.order_id,
        "old_priority": old_priority,
        "new_priority": ticket.priority,
        "status": ticket.status,
        "sla_target": ticket.sla_target,
        "message": f"工单 {ticket.ticket_id} 已由 {old_priority} 升级至 {ticket.priority}。",
    }
