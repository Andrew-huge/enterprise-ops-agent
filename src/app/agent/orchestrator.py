"""Enterprise Agent Orchestrator with structured SSE streaming, LangChain tool calling, and audit."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool

from app.agent.llm_factory import build_chat_llm
from app.agent.tools import ToolExecutionContext, build_agent_tools, resolve_allowed_tools
from app.core.config import Settings
from app.core.logging import trace_id_ctx
from app.services.audit_service import get_session_history, record_audit_trace, save_chat_message
from app.services.db import db_session

logger = logging.getLogger(__name__)


def format_sse(event: str, data: Any) -> str:
    """Format a standard Server-Sent Events frame."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _summarize_tool_result(tool_name: str, raw_output: str) -> tuple[bool, str]:
    try:
        parsed = json.loads(raw_output)
    except json.JSONDecodeError:
        return True, raw_output[:120]

    if isinstance(parsed, dict) and parsed.get("authorized") is False:
        return False, str(parsed.get("message", "权限不足"))
    if tool_name == "search_knowledge_base":
        count = parsed.get("hit_count", 0)
        docs = sorted({r.get("doc", "") for r in parsed.get("results", [])})
        return True, f"命中 {count} 条知识片段" + (f"（{', '.join(docs)}）" if docs else "")
    if tool_name == "query_order_status":
        if not parsed.get("found"):
            return False, str(parsed.get("message", "未找到订单"))
        return (
            True,
            f"{parsed['order_id']} | {parsed['customer_tier']} | 状态: {parsed['status']} | 延误: {parsed['delay_hours']}h",
        )
    if tool_name == "query_inventory":
        if not parsed.get("found"):
            return False, str(parsed.get("message", "未找到库存"))
        first = parsed["items"][0]
        return (
            True,
            f"{first['sku']} 可用库存 {first['available_stock']}（安全阈值 {first['safety_stock']}，{first['stock_status']}）",
        )
    if tool_name == "query_tickets":
        return True, f"查询到 {parsed.get('count', 0)} 条工单记录"
    if tool_name == "create_support_ticket":
        if parsed.get("deduplicated"):
            return True, f"幂等防重：已存在工单 {parsed.get('ticket_id')}"
        return True, f"已创建 {parsed.get('priority')} 工单 {parsed.get('ticket_id')}"
    if tool_name == "escalate_ticket":
        if not parsed.get("updated"):
            return False, str(parsed.get("message", "工单升级失败"))
        return True, f"工单 {parsed.get('ticket_id')} 已升级至 {parsed.get('new_priority')}"
    return True, raw_output[:120]


class AgentOrchestrator:
    """Runs multi-step RAG + ERP/Ticket tool calling and emits structured SSE events."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def stream_chat(
        self,
        *,
        session_id: str,
        message: str,
        user_role: str,
    ) -> AsyncIterator[str]:
        trace_id = f"tr-{uuid4().hex[:12]}"
        token_ctx = trace_id_ctx.set(trace_id)
        started = time.perf_counter()

        runtime_mode = self.settings.agent_runtime_mode.strip().lower()
        allowed_tools = resolve_allowed_tools(self.settings, user_role)
        tool_ctx = ToolExecutionContext(
            settings=self.settings,
            user_role=user_role,
            allowed_tools=allowed_tools,
        )
        tools = build_agent_tools(tool_ctx)
        tool_map = {t.name: t for t in tools}

        tools_used: list[str] = []
        answer_chunks: list[str] = []
        status = "success"

        try:
            yield format_sse(
                "meta",
                {
                    "trace_id": trace_id,
                    "session_id": session_id,
                    "user_role": user_role,
                    "runtime_mode": runtime_mode,
                },
            )

            # Persist user turn and fetch recent multi-turn memory
            history_limit = int(
                self.settings.load_policy().get("agent", {}).get("history_window_messages", 10)
            )
            with db_session(self.settings) as session:
                prior_rows = get_session_history(session, session_id=session_id, limit=history_limit)
                history_messages = [(r.role, r.content) for r in prior_rows]
                save_chat_message(
                    session,
                    session_id=session_id,
                    role="user",
                    content=message,
                    trace_id=trace_id,
                )

            if runtime_mode == "demo":
                async for frame in self._run_demo_mode(
                    message=message,
                    tool_map=tool_map,
                    tool_ctx=tool_ctx,
                    tools_used=tools_used,
                    answer_chunks=answer_chunks,
                ):
                    yield frame
            else:
                if not self.settings.has_real_llm_key:
                    status = "config_error"
                    err_msg = (
                        "当前处于 live 模式，但尚未在 `.env` 中配置有效的 `LLM_API_KEY`。"
                        "请填入兼容 OpenAI 协议的模型密钥，或将 `AGENT_RUNTIME_MODE=demo` 用于本地离线演示。"
                    )
                    yield format_sse("error", {"code": "LLM_NOT_CONFIGURED", "message": err_msg, "trace_id": trace_id})
                    return

                async for frame in self._run_live_langchain_agent(
                    message=message,
                    history_messages=history_messages,
                    tools=tools,
                    tool_map=tool_map,
                    tool_ctx=tool_ctx,
                    tools_used=tools_used,
                    answer_chunks=answer_chunks,
                ):
                    yield frame

            full_answer = "".join(answer_chunks).strip()
            if full_answer:
                with db_session(self.settings) as session:
                    save_chat_message(
                        session,
                        session_id=session_id,
                        role="assistant",
                        content=full_answer,
                        trace_id=trace_id,
                    )

            latency_ms = int((time.perf_counter() - started) * 1000)
            yield format_sse(
                "done",
                {
                    "trace_id": trace_id,
                    "latency_ms": latency_ms,
                    "tools_used": tools_used,
                    "citations_count": len(tool_ctx.citations),
                },
            )
        except Exception as exc:
            status = "error"
            logger.exception("Agent stream failed")
            yield format_sse(
                "error",
                {
                    "code": "AGENT_EXECUTION_ERROR",
                    "message": f"智能体执行异常：{type(exc).__name__}，请查看服务端日志（trace_id={trace_id}）。",
                    "trace_id": trace_id,
                },
            )
        finally:
            latency_ms = int((time.perf_counter() - started) * 1000)
            try:
                with db_session(self.settings) as session:
                    record_audit_trace(
                        session,
                        trace_id=trace_id,
                        session_id=session_id,
                        user_role=user_role,
                        runtime_mode=runtime_mode,
                        user_query=message,
                        tools_used=tools_used,
                        citations=tool_ctx.citations,
                        status=status,
                        latency_ms=latency_ms,
                    )
            except Exception:
                logger.exception("Failed to write audit trace")
            trace_id_ctx.reset(token_ctx)

    async def _invoke_tool(
        self,
        tool: StructuredTool,
        args: dict[str, Any],
        tools_used: list[str],
    ) -> tuple[str, list[str]]:
        events: list[str] = [format_sse("tool_start", {"tool": tool.name, "args": args})]
        t0 = time.perf_counter()
        raw_output = await asyncio.to_thread(tool.invoke, args)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        text_output = raw_output if isinstance(raw_output, str) else json.dumps(raw_output, ensure_ascii=False)
        ok, summary = _summarize_tool_result(tool.name, text_output)
        tools_used.append(tool.name)
        events.append(
            format_sse(
                "tool_end",
                {
                    "tool": tool.name,
                    "latency_ms": elapsed_ms,
                    "ok": ok,
                    "summary": summary,
                },
            )
        )
        return text_output, events

    async def _run_live_langchain_agent(
        self,
        *,
        message: str,
        history_messages: list[tuple[str, str]],
        tools: list[StructuredTool],
        tool_map: dict[str, StructuredTool],
        tool_ctx: ToolExecutionContext,
        tools_used: list[str],
        answer_chunks: list[str],
    ) -> AsyncIterator[str]:
        prompts = self.settings.load_prompts()
        policy = self.settings.load_policy()
        system_prompt = prompts.get("system_prompt", "你是企业运营智能助手。")
        max_iterations = int(policy.get("agent", {}).get("max_iterations", 5))

        messages: list[BaseMessage] = [SystemMessage(content=system_prompt)]
        for role, content in history_messages:
            if role == "user":
                messages.append(HumanMessage(content=content))
            else:
                messages.append(AIMessage(content=content))
        messages.append(HumanMessage(content=message))

        llm = build_chat_llm(self.settings)
        llm_with_tools = llm.bind_tools(tools)

        citations_emitted = False
        for _ in range(max_iterations):
            aggregated = None
            streamed_text_this_turn = False

            async for chunk in llm_with_tools.astream(messages):
                aggregated = chunk if aggregated is None else aggregated + chunk
                # Stream content tokens live when the model is not emitting tool calls
                if chunk.content and not chunk.tool_call_chunks:
                    if tool_ctx.citations and not citations_emitted:
                        yield format_sse("citations", tool_ctx.citations)
                        citations_emitted = True
                    text_piece = str(chunk.content)
                    answer_chunks.append(text_piece)
                    streamed_text_this_turn = True
                    yield format_sse("token", {"content": text_piece})

            if aggregated is None:
                break

            tool_calls = getattr(aggregated, "tool_calls", None) or []
            if not tool_calls:
                if tool_ctx.citations and not citations_emitted:
                    yield format_sse("citations", tool_ctx.citations)
                if not streamed_text_this_turn and aggregated.content:
                    text_piece = str(aggregated.content)
                    answer_chunks.append(text_piece)
                    yield format_sse("token", {"content": text_piece})
                return

            messages.append(
                AIMessage(
                    content=str(aggregated.content or ""),
                    tool_calls=tool_calls,
                )
            )

            for call in tool_calls:
                t_name = call.get("name", "")
                t_args = call.get("args") or {}
                t_id = call.get("id") or f"call_{uuid4().hex[:8]}"
                tool = tool_map.get(t_name)
                if not tool:
                    messages.append(
                        ToolMessage(
                            content=json.dumps({"error": f"Unknown tool: {t_name}"}, ensure_ascii=False),
                            tool_call_id=t_id,
                        )
                    )
                    continue

                raw_out, sse_events = await self._invoke_tool(tool, t_args, tools_used)
                for ev in sse_events:
                    yield ev
                messages.append(ToolMessage(content=raw_out, tool_call_id=t_id))

            if tool_ctx.citations and not citations_emitted:
                yield format_sse("citations", tool_ctx.citations)
                citations_emitted = True

        # Fallback final synthesis if max_iterations reached after tool execution
        async for chunk in llm.astream(messages):
            if chunk.content:
                text_piece = str(chunk.content)
                answer_chunks.append(text_piece)
                yield format_sse("token", {"content": text_piece})

    async def _run_demo_mode(
        self,
        *,
        message: str,
        tool_map: dict[str, StructuredTool],
        tool_ctx: ToolExecutionContext,
        tools_used: list[str],
        answer_chunks: list[str],
    ) -> AsyncIterator[str]:
        """Deterministic offline planner that executes the REAL Chroma/ERP/Ticket tools & SSE."""
        order_match = re.search(r"ORD-\d{4}-\d{4}", message, re.IGNORECASE)
        sku_match = re.search(r"SKU-[A-Z0-9-]+", message, re.IGNORECASE)
        ticket_match = re.search(r"TKT-\d{8}-[A-Z0-9]+", message, re.IGNORECASE)

        order_data: dict[str, Any] | None = None
        inventory_data: dict[str, Any] | None = None
        ticket_list_data: dict[str, Any] | None = None
        created_ticket: dict[str, Any] | None = None
        escalated_ticket: dict[str, Any] | None = None

        # 1) Query ERP order if order_id mentioned
        if order_match:
            oid = order_match.group(0).upper()
            raw, evs = await self._invoke_tool(
                tool_map["query_order_status"],
                {"order_id": oid},
                tools_used,
            )
            for ev in evs:
                yield ev
            order_data = json.loads(raw)

        # 2) Query inventory if SKU or stock keywords mentioned
        if sku_match or any(k in message for k in ("库存", "现货", "补发", "缺货")):
            q_sku = (
                sku_match.group(0).upper()
                if sku_match
                else (order_data.get("sku") if order_data and order_data.get("found") else "SKU-GPU-400")
            )
            raw, evs = await self._invoke_tool(
                tool_map["query_inventory"],
                {"query": q_sku},
                tools_used,
            )
            for ev in evs:
                yield ev
            inventory_data = json.loads(raw)

        # 3) Always search enterprise knowledge base for policy/SOP/SLA/troubleshooting questions
        kb_keywords = ("SLA", "sla", "赔付", "规范", "政策", "SOP", "退货", "换货", "超时", "延误", "同步失败", "库存", "工单", "排查", "怎么处理")
        if any(k in message for k in kb_keywords) or order_data is not None:
            raw, evs = await self._invoke_tool(
                tool_map["search_knowledge_base"],
                {"query": message, "top_k": 3},
                tools_used,
            )
            for ev in evs:
                yield ev

        # 4) Query tickets if requested
        if any(k in message for k in ("查工单", "工单列表", "工单状态", "历史工单")):
            args: dict[str, Any] = {}
            if order_match:
                args["order_id"] = order_match.group(0).upper()
            raw, evs = await self._invoke_tool(tool_map["query_tickets"], args, tools_used)
            for ev in evs:
                yield ev
            ticket_list_data = json.loads(raw)

        # 5) Escalate ticket if requested
        if any(k in message for k in ("升级工单", "升为P0", "升级到P0", "升级P0", "紧急升级")):
            target_tkt = ticket_match.group(0).upper() if ticket_match else "TKT-20261229-A001"
            raw, evs = await self._invoke_tool(
                tool_map["escalate_ticket"],
                {
                    "ticket_id": target_tkt,
                    "new_priority": "P0",
                    "reason": f"根据用户请求执行紧急升级：{message[:80]}",
                },
                tools_used,
            )
            for ev in evs:
                yield ev
            escalated_ticket = json.loads(raw)

        # 6) Create support ticket if requested
        elif any(
            k in message
            for k in ("建单", "建一个", "创建工单", "新建工单", "提工单", "提一个", "加急工单", "售后工单", "开单")
        ):
            oid = order_match.group(0).upper() if order_match else "ORD-2026-1002"
            is_vip_delay = bool(order_data and order_data.get("customer_tier") == "VIP" and order_data.get("delay_hours", 0) >= 48)
            is_sync = bool(order_data and order_data.get("status") == "SYNC_ERROR")
            category = "erp_incident" if is_sync else ("logistics_sla" if ("超时" in message or "延误" in message or is_vip_delay) else "return_refund")
            priority = "P1" if (is_vip_delay or is_sync or "加急" in message or "P1" in message) else "P2"
            raw, evs = await self._invoke_tool(
                tool_map["create_support_ticket"],
                {
                    "order_id": oid,
                    "category": category,
                    "priority": priority,
                    "title": f"订单 {oid} {('VIP 物流超时 SLA 加急处置' if is_vip_delay else '异常售后跟进')}",
                    "description": f"由 Agent 自动核查订单与 SOP 后建单。客户诉求：{message}",
                },
                tools_used,
            )
            for ev in evs:
                yield ev
            created_ticket = json.loads(raw)

        if tool_ctx.citations:
            yield format_sse("citations", tool_ctx.citations)

        # Compose structured enterprise answer grounded in tool outputs
        lines: list[str] = []
        if order_data:
            if order_data.get("found"):
                lines.append("### 1. ERP 订单核查结果")
                lines.append(
                    f"- **订单号**：`{order_data['order_id']}`（客户：**{order_data['customer_name']}**，等级：**{order_data['customer_tier']}**）"
                )
                lines.append(
                    f"- **商品与金额**：{order_data['product_name']} × {order_data['quantity']}（SKU: `{order_data['sku']}`，实付 ¥{order_data['amount_cny']:,.2f}）"
                )
                lines.append(
                    f"- **当前状态**：`{order_data['status']}` | 承运商：{order_data['carrier']} | 已延误 **{order_data['delay_hours']} 小时**"
                )
                lines.append(f"- **系统备注**：{order_data['notes']}\n")
            else:
                lines.append(f"### 1. ERP 订单核查结果\n- {order_data.get('message')}\n")

        if inventory_data and inventory_data.get("found"):
            lines.append("### 2. 仓库实时库存核查")
            for item in inventory_data["items"]:
                lines.append(
                    f"- `{item['sku']}` {item['product_name']}（{item['warehouse']}）：可用库存 **{item['available_stock']}**，安全阈值 **{item['safety_stock']}**，状态 `{item['stock_status']}`"
                    + (f"，预计补货周期 {item['restock_eta_days']} 个工作日" if item["restock_eta_days"] else "")
                )
            lines.append("")

        if tool_ctx.citations:
            lines.append("### 知识库 SOP / SLA 处置依据")
            for idx, cite in enumerate(tool_ctx.citations[:3], start=1):
                preview = cite["snippet"].replace("\n", " ")[:150]
                lines.append(
                    f"{idx}. **《{cite['doc']}》— {cite['section']}**（相关度 `{cite['score']}`）：{preview}..."
                )
            if order_data and order_data.get("customer_tier") == "VIP" and order_data.get("delay_hours", 0) >= 48:
                comp = min(order_data["amount_cny"] * 0.05, 2000.0)
                lines.append(
                    f"\n> **核算建议**：该订单为 VIP 客户且延误 {order_data['delay_hours']}h（≥48h），按 5% 标准建议赔付/抵扣 **¥{comp:,.2f}**（上限 ¥2,000），并执行 P1 级 2 小时内响应。"
                )
            lines.append("")

        if created_ticket:
            lines.append("### 工单执行结果")
            if created_ticket.get("authorized") is False:
                lines.append(f"- **权限拦截**：{created_ticket['message']}")
            elif created_ticket.get("deduplicated"):
                lines.append(
                    f"- **幂等防重生效**：{created_ticket['message']}（优先级 `{created_ticket['priority']}`，SLA：{created_ticket['sla_target']}）"
                )
            else:
                lines.append(
                    f"- **已自动建单**：工单号 **`{created_ticket['ticket_id']}`**（优先级 `{created_ticket['priority']}`，分类 `{created_ticket['category']}`，SLA：{created_ticket['sla_target']}），已在右侧实时看板同步显示。"
                )
            lines.append("")

        if escalated_ticket:
            lines.append("### 工单升级结果")
            if escalated_ticket.get("authorized") is False:
                lines.append(f"- **权限拦截**：{escalated_ticket['message']}")
            elif escalated_ticket.get("updated"):
                lines.append(
                    f"- **升级成功**：工单 `{escalated_ticket['ticket_id']}` 已由 `{escalated_ticket['old_priority']}` 升级至 **`{escalated_ticket['new_priority']}`**（{escalated_ticket['sla_target']}）。"
                )
            else:
                lines.append(f"- {escalated_ticket.get('message')}")
            lines.append("")

        if ticket_list_data:
            lines.append(f"### 当前工单记录（共 {ticket_list_data['count']} 条）")
            for t in ticket_list_data["tickets"][:5]:
                lines.append(
                    f"- `{t['ticket_id']}` | 订单 `{t['order_id']}` | `{t['priority']}` | `{t['status']}` | {t['title']}"
                )
            lines.append("")

        if not lines:
            refusal = self.settings.load_prompts().get(
                "refusal_message",
                "当前企业知识库与业务系统中暂未检索到相关依据，请补充订单号/SKU 或联系人工运营专员。",
            )
            lines.append(refusal)

        full_text = "\n".join(lines).strip()
        # Stream in clean incremental chunks to exercise real SSE streaming end-to-end
        step = 16
        for i in range(0, len(full_text), step):
            piece = full_text[i : i + step]
            answer_chunks.append(piece)
            yield format_sse("token", {"content": piece})
            await asyncio.sleep(0.015)
