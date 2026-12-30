"""Automated offline evaluation runner measuring tool accuracy, citation hit rate, RBAC guardrails, and latency."""

from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def parse_sse(raw_text: str) -> list[tuple[str, dict | list]]:
    events: list[tuple[str, dict | list]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data_lines.append(line.removeprefix("data:").strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


def main() -> None:
    cases = json.loads((ROOT_DIR / "eval" / "golden_cases.json").read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        os.environ.setdefault("AGENT_RUNTIME_MODE", "demo")
        os.environ.setdefault("EMBEDDING_PROVIDER", "local_hash")
        os.environ["DATABASE_URL"] = f"sqlite:///{(tmp_path / 'eval.db').as_posix()}"
        os.environ["CHROMA_PERSIST_DIR"] = str(tmp_path / "chroma")
        os.environ["CONFIG_DIR"] = str(ROOT_DIR / "configs")

        from fastapi.testclient import TestClient

        from app.core.config import get_settings
        from app.main import create_app
        from app.services.db import reset_db_engine
        from app.services.rag_service import reset_rag_service

        get_settings.cache_clear()
        reset_db_engine()
        reset_rag_service()

        tool_passes = 0
        cite_applicable = 0
        cite_passes = 0
        rbac_passes = 0
        latencies: list[int] = []

        print(f"Running {len(cases)} enterprise evaluation cases (mode={os.environ['AGENT_RUNTIME_MODE']})...\n")
        with TestClient(create_app()) as client:
            for case in cases:
                resp = client.post(
                    "/api/v1/chat/stream",
                    headers={"X-User-Role": case["role"]},
                    json={"session_id": f"eval-{case['id']}", "message": case["message"]},
                )
                events = parse_sse(resp.text)
                done = next((p for n, p in events if n == "done"), {})
                citations = next((p for n, p in events if n == "citations"), [])
                tool_ends = [p for n, p in events if n == "tool_end"]

                used_tools = set(done.get("tools_used", []))
                expected_tools = set(case["expected_tools"])
                tool_ok = expected_tools.issubset(used_tools) if expected_tools else len(used_tools) == 0
                if tool_ok:
                    tool_passes += 1

                expected_doc = case["expect_citation_doc"]
                cite_ok = True
                if expected_doc:
                    cite_applicable += 1
                    cite_ok = any(c.get("doc") == expected_doc for c in citations)
                    if cite_ok:
                        cite_passes += 1

                blocked_seen = any((not t.get("ok")) and ("权限" in t.get("summary", "")) for t in tool_ends)
                rbac_ok = blocked_seen == bool(case["expect_rbac_block"])
                if rbac_ok:
                    rbac_passes += 1

                latency_ms = int(done.get("latency_ms", 0))
                latencies.append(latency_ms)
                status_icon = "PASS" if (tool_ok and cite_ok and rbac_ok) else "FAIL"
                print(
                    f"[{status_icon}] {case['id']} {case['name']} | "
                    f"tools={sorted(used_tools)} | latency={latency_ms}ms"
                )

        avg_ms = int(statistics.mean(latencies)) if latencies else 0
        p95_ms = int(sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)]) if latencies else 0
        print("\n=== Evaluation Summary ===")
        print(f"Tool Routing Accuracy : {tool_passes}/{len(cases)} ({tool_passes / len(cases) * 100:.1f}%)")
        print(
            f"RAG Citation Hit Rate : {cite_passes}/{cite_applicable} "
            f"({(cite_passes / cite_applicable * 100) if cite_applicable else 100.0:.1f}%)"
        )
        print(f"RBAC Guardrail Pass   : {rbac_passes}/{len(cases)} ({rbac_passes / len(cases) * 100:.1f}%)")
        print(f"Latency (Avg / P95)   : {avg_ms}ms / {p95_ms}ms")


if __name__ == "__main__":
    main()
