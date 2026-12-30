"""LangChain StructuredTool definitions with Pydantic validation and RBAC permission checks."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.services.db import db_session
from app.services.erp_service import get_order_by_id, query_inventory_items
from app.services.rag_service import get_rag_service
from app.services.ticket_service import create_ticket, escalate_ticket, query_tickets_dict


class SearchKBInput(BaseModel):
    query: str = Field(..., min_length=2, description="需要检索的企业制度、SOP、SLA 或排障问题关键词")
    top_k: int = Field(default=4, ge=1, le=8, description="返回最相关知识片段的数量")


class OrderQueryInput(BaseModel):
    order_id: str = Field(..., min_length=4, description="ERP 订单编号，例如 ORD-2026-1002")


class InventoryQueryInput(BaseModel):
    query: str = Field(..., min_length=2, description="SKU 编号或产品/仓库名称关键词，例如 SKU-GPU-400")


class TicketQueryInput(BaseModel):
    order_id: str | None = Field(default=None, description="可选，按订单编号筛选工单")
    status: str | None = Field(default=None, description="可选，按状态筛选：OPEN / ESCALATED / CLOSED")


class CreateTicketInput(BaseModel):
    order_id: str = Field(..., min_length=4, description="关联的 ERP 订单号")
    category: Literal["logistics_sla", "return_refund", "inventory_shortage", "erp_incident"] = Field(
        ...,
        description="工单分类：logistics_sla | return_refund | inventory_shortage | erp_incident",
    )
    priority: Literal["P0", "P1", "P2", "P3"] = Field(default="P2", description="工单优先级：P0/P1/P2/P3")
    title: str = Field(..., min_length=4, max_length=200, description="工单简明标题")
    description: str = Field(..., min_length=6, description="问题描述、订单异常情况与依据说明")


class EscalateTicketInput(BaseModel):
    ticket_id: str = Field(..., min_length=4, description="待升级工单编号，例如 TKT-20261229-A001")
    new_priority: Literal["P0", "P1"] = Field(default="P0", description="目标升级优先级：P0 或 P1")
    reason: str = Field(..., min_length=4, description="升级原因及业务影响说明")


@dataclass
class ToolExecutionContext:
    """Per-request context shared across tools for RBAC enforcement and citation capture."""

    settings: Settings
    user_role: str
    allowed_tools: set[str]
    citations: list[dict[str, Any]] = field(default_factory=list)

    def is_allowed(self, tool_name: str) -> bool:
        return tool_name in self.allowed_tools

    def deny_payload(self, tool_name: str, required_hint: str) -> str:
        return json.dumps(
            {
                "authorized": False,
                "tool": tool_name,
                "current_role": self.user_role,
                "required_role": required_hint,
                "message": (
                    f"权限校验拦截：当前角色 `{self.user_role}` 无权执行 `{tool_name}`，"
                    f"需要 `{required_hint}` 及以上角色权限。"
                ),
            },
            ensure_ascii=False,
        )


def resolve_allowed_tools(settings: Settings, user_role: str) -> set[str]:
    policy = settings.load_policy()
    enabled = set(policy.get("agent", {}).get("enabled_tools", []))
    roles = policy.get("rbac", {}).get("roles", {})
    role_tools = set(roles.get(user_role, {}).get("allowed_tools", []))
    if not enabled:
        return role_tools
    return enabled & role_tools


def build_agent_tools(ctx: ToolExecutionContext) -> list[StructuredTool]:
    """Build LangChain StructuredTools bound to the current request context."""

    def _search_knowledge_base(query: str, top_k: int = 4) -> str:
        if not ctx.is_allowed("search_knowledge_base"):
            return ctx.deny_payload("search_knowledge_base", "viewer")
        rag = get_rag_service(ctx.settings)
        hits = rag.search(query=query, top_k=top_k)
        # Deduplicate citations collected in this request
        seen = {(c["doc"], c["section"]) for c in ctx.citations}
        for hit in hits:
            key = (hit["doc"], hit["section"])
            if key not in seen:
                ctx.citations.append(hit)
                seen.add(key)
        return json.dumps(
            {
                "hit_count": len(hits),
                "results": hits,
                "note": "如 hit_count 为 0，表示知识库暂未命中相关条款，请勿编造。",
            },
            ensure_ascii=False,
        )

    def _query_order_status(order_id: str) -> str:
        if not ctx.is_allowed("query_order_status"):
            return ctx.deny_payload("query_order_status", "viewer")
        with db_session(ctx.settings) as session:
            result = get_order_by_id(session, order_id)
        return json.dumps(result, ensure_ascii=False)

    def _query_inventory(query: str) -> str:
        if not ctx.is_allowed("query_inventory"):
            return ctx.deny_payload("query_inventory", "viewer")
        with db_session(ctx.settings) as session:
            result = query_inventory_items(session, query)
        return json.dumps(result, ensure_ascii=False)

    def _query_tickets(order_id: str | None = None, status: str | None = None) -> str:
        if not ctx.is_allowed("query_tickets"):
            return ctx.deny_payload("query_tickets", "viewer")
        with db_session(ctx.settings) as session:
            result = query_tickets_dict(session, order_id=order_id, status=status)
        return json.dumps(result, ensure_ascii=False)

    def _create_support_ticket(
        order_id: str,
        category: Literal["logistics_sla", "return_refund", "inventory_shortage", "erp_incident"],
        priority: Literal["P0", "P1", "P2", "P3"],
        title: str,
        description: str,
    ) -> str:
        if not ctx.is_allowed("create_support_ticket"):
            return ctx.deny_payload("create_support_ticket", "support_agent")
        with db_session(ctx.settings) as session:
            result = create_ticket(
                session,
                order_id=order_id,
                category=category,
                priority=priority,
                title=title,
                description=description,
                created_by_role=ctx.user_role,
            )
        return json.dumps(result, ensure_ascii=False)

    def _escalate_ticket(
        ticket_id: str,
        new_priority: Literal["P0", "P1"],
        reason: str,
    ) -> str:
        if not ctx.is_allowed("escalate_ticket"):
            return ctx.deny_payload("escalate_ticket", "ops_admin")
        with db_session(ctx.settings) as session:
            result = escalate_ticket(
                session,
                ticket_id=ticket_id,
                new_priority=new_priority,
                reason=reason,
                operator_role=ctx.user_role,
            )
        return json.dumps(result, ensure_ascii=False)

    return [
        StructuredTool.from_function(
            func=_search_knowledge_base,
            name="search_knowledge_base",
            description="检索企业内部知识库（物流 SLA 赔付规范、退换货 SOP、ERP 排障手册），返回原文片段与来源章节。",
            args_schema=SearchKBInput,
        ),
        StructuredTool.from_function(
            func=_query_order_status,
            name="query_order_status",
            description="按订单编号查询模拟 ERP 系统中的订单状态、客户等级、物流延误时长和备注信息。",
            args_schema=OrderQueryInput,
        ),
        StructuredTool.from_function(
            func=_query_inventory,
            name="query_inventory",
            description="按 SKU 或商品关键词查询 ERP 仓库实时可用库存、安全库存和补货周期。",
            args_schema=InventoryQueryInput,
        ),
        StructuredTool.from_function(
            func=_query_tickets,
            name="query_tickets",
            description="查询企业工单系统中的历史或进行中工单，支持按订单号或状态过滤。",
            args_schema=TicketQueryInput,
        ),
        StructuredTool.from_function(
            func=_create_support_ticket,
            name="create_support_ticket",
            description="在工单系统中创建新的处理工单（写操作，需 support_agent 及以上权限，自动防重）。",
            args_schema=CreateTicketInput,
        ),
        StructuredTool.from_function(
            func=_escalate_ticket,
            name="escalate_ticket",
            description="将已有工单升级至 P0/P1 紧急优先级（高权限写操作，仅 ops_admin 可执行）。",
            args_schema=EscalateTicketInput,
        ),
    ]
