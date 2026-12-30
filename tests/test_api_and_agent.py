"""End-to-end API, RAG, ERP/Ticket tools, RBAC guardrail, and SSE streaming tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.services.db import reset_db_engine
from app.services.rag_service import reset_rag_service


def parse_sse_events(raw_text: str) -> list[tuple[str, dict | list]]:
    events: list[tuple[str, dict | list]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data_lines.append(line.removeprefix("data:").strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_erp.db"
    chroma_dir = tmp_path / "chroma"
    repo_root = Path(__file__).resolve().parents[1]

    monkeypatch.setenv("AGENT_RUNTIME_MODE", "demo")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local_hash")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(chroma_dir))
    monkeypatch.setenv("CONFIG_DIR", str(repo_root / "configs"))
    monkeypatch.setenv("API_ACCESS_TOKEN", "")
    monkeypatch.setenv("LLM_API_KEY", "your_llm_api_key_here")

    get_settings.cache_clear()
    reset_db_engine()
    reset_rag_service()

    app = create_app()
    with TestClient(app) as tc:
        yield tc

    get_settings.cache_clear()
    reset_db_engine()
    reset_rag_service()


def test_health_and_seeded_erp_endpoints(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["vector_store"] == "ok"
    assert body["indexed_chunks"] >= 3

    orders = client.get("/api/v1/erp/orders").json()
    assert len(orders) == 4
    assert any(o["order_id"] == "ORD-2026-1002" and o["customer_tier"] == "VIP" for o in orders)

    inventory = client.get("/api/v1/erp/inventory").json()
    assert len(inventory) == 4


def test_knowledge_upload_list_and_delete(client: TestClient) -> None:
    initial_docs = client.get("/api/v1/knowledge/docs").json()
    assert len(initial_docs) == 3

    md_content = "# 测试财务开票规范\n\n## 1. 增值税专票\n企业订单金额满 1,000 元支持开具 13% 增值税专票。\n"
    upload_resp = client.post(
        "/api/v1/knowledge/upload",
        data={"department": "财务共享中心"},
        files={"file": ("invoice_sop.md", md_content.encode("utf-8"), "text/markdown")},
    )
    assert upload_resp.status_code == 201
    uploaded = upload_resp.json()
    assert uploaded["filename"] == "invoice_sop.md"
    assert uploaded["chunks_indexed"] >= 1

    del_resp = client.delete(f"/api/v1/knowledge/docs/{uploaded['doc_id']}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted_chunks"] >= 1


def test_sse_three_source_workflow_and_idempotency(client: TestClient) -> None:
    prompt = "客户反馈订单 ORD-2026-1002 超时 48 小时未送达，按 VIP 客户 SLA 规范怎么处理？帮我建一个加急工单。"
    resp = client.post(
        "/api/v1/chat/stream",
        headers={"X-User-Role": "support_agent"},
        json={"session_id": "test-sess-1", "message": prompt},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")

    events = parse_sse_events(resp.text)
    event_names = [name for name, _ in events]
    assert "meta" in event_names
    assert "tool_start" in event_names
    assert "tool_end" in event_names
    assert "citations" in event_names
    assert "token" in event_names
    assert "done" in event_names

    done_payload = dict(events)["done"]
    assert "query_order_status" in done_payload["tools_used"]
    assert "search_knowledge_base" in done_payload["tools_used"]
    assert "create_support_ticket" in done_payload["tools_used"]
    assert done_payload["citations_count"] >= 1

    tickets = client.get("/api/v1/tickets", params={"order_id": "ORD-2026-1002"}).json()
    assert len(tickets) == 1
    assert tickets[0]["priority"] == "P1"

    # Re-sending should trigger idempotency guard and NOT create a duplicate ticket
    resp_again = client.post(
        "/api/v1/chat/stream",
        headers={"X-User-Role": "support_agent"},
        json={"session_id": "test-sess-1", "message": prompt},
    )
    assert resp_again.status_code == 200
    tickets_after = client.get("/api/v1/tickets", params={"order_id": "ORD-2026-1002"}).json()
    assert len(tickets_after) == 1

    # Verify audit trace and session history persisted
    traces = client.get("/api/v1/audit/traces").json()
    assert len(traces) >= 2
    history = client.get("/api/v1/sessions/test-sess-1/history").json()
    assert len(history) >= 2


def test_rbac_guardrails_block_and_allow(client: TestClient) -> None:
    # support_agent is NOT allowed to escalate tickets to P0
    deny_resp = client.post(
        "/api/v1/chat/stream",
        headers={"X-User-Role": "support_agent"},
        json={"session_id": "rbac-test", "message": "请把工单 TKT-20261229-A001 紧急升级为 P0 级别"},
    )
    deny_events = parse_sse_events(deny_resp.text)
    tool_ends = [p for name, p in deny_events if name == "tool_end" and p["tool"] == "escalate_ticket"]
    assert len(tool_ends) == 1
    assert tool_ends[0]["ok"] is False

    # ops_admin IS allowed to escalate tickets to P0
    allow_resp = client.post(
        "/api/v1/chat/stream",
        headers={"X-User-Role": "ops_admin"},
        json={"session_id": "rbac-test", "message": "请把工单 TKT-20261229-A001 紧急升级为 P0 级别"},
    )
    allow_events = parse_sse_events(allow_resp.text)
    allow_ends = [p for name, p in allow_events if name == "tool_end" and p["tool"] == "escalate_ticket"]
    assert len(allow_ends) == 1
    assert allow_ends[0]["ok"] is True

    tickets = client.get("/api/v1/tickets", params={"order_id": "ORD-2026-1003"}).json()
    assert tickets[0]["priority"] == "P0"
    assert tickets[0]["status"] == "ESCALATED"


def test_live_mode_without_api_key_returns_structured_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("AGENT_RUNTIME_MODE", "live")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local_hash")
    monkeypatch.setenv("LLM_API_KEY", "your_llm_api_key_here")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'live.db').as_posix()}")
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma_live"))
    monkeypatch.setenv("CONFIG_DIR", str(repo_root / "configs"))

    get_settings.cache_clear()
    reset_db_engine()
    reset_rag_service()

    with TestClient(create_app()) as tc:
        resp = tc.post(
            "/api/v1/chat/stream",
            json={"session_id": "live-check", "message": "你好"},
        )
        assert resp.status_code == 200
        events = parse_sse_events(resp.text)
        err_events = [p for name, p in events if name == "error"]
        assert len(err_events) == 1
        assert err_events[0]["code"] == "LLM_NOT_CONFIGURED"

    get_settings.cache_clear()
    reset_db_engine()
    reset_rag_service()
