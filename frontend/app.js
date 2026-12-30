const ALL_TOOLS = [
  { id: "search_knowledge_base", label: "知识库 RAG 检索" },
  { id: "query_order_status", label: "ERP 订单查询" },
  { id: "query_inventory", label: "ERP 库存查询" },
  { id: "query_tickets", label: "工单查询" },
  { id: "create_support_ticket", label: "创建工单 (写)" },
  { id: "escalate_ticket", label: "升级 P0/P1 工单 (高权限)" },
];

const ROLE_PERMISSIONS = {
  viewer: new Set(["search_knowledge_base", "query_order_status", "query_inventory", "query_tickets"]),
  support_agent: new Set([
    "search_knowledge_base",
    "query_order_status",
    "query_inventory",
    "query_tickets",
    "create_support_ticket",
  ]),
  ops_admin: new Set(ALL_TOOLS.map((t) => t.id)),
};

const state = {
  sessionId: "sess-demo-01",
  role: "support_agent",
  streaming: false,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderMarkdown(md) {
  const lines = String(md || "").split(/\r?\n/);
  const html = [];
  let inList = false;

  const inline = (txt) =>
    escapeHtml(txt)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");

  for (const raw of lines) {
    const line = raw.trim();
    if (!line) {
      if (inList) {
        html.push("</ul>");
        inList = false;
      }
      continue;
    }
    if (line.startsWith("### ")) {
      if (inList) { html.push("</ul>"); inList = false; }
      html.push(`<h3>${inline(line.slice(4))}</h3>`);
    } else if (line.startsWith("> ")) {
      if (inList) { html.push("</ul>"); inList = false; }
      html.push(`<blockquote>${inline(line.slice(2))}</blockquote>`);
    } else if (/^[-*]\s+/.test(line) || /^\d+\.\s+/.test(line)) {
      if (!inList) { html.push("<ul>"); inList = true; }
      html.push(`<li>${inline(line.replace(/^([-*]|\d+\.)\s+/, ""))}</li>`);
    } else {
      if (inList) { html.push("</ul>"); inList = false; }
      html.push(`<p>${inline(line)}</p>`);
    }
  }
  if (inList) html.push("</ul>");
  return html.join("");
}

function renderRbacMatrix() {
  const allowed = ROLE_PERMISSIONS[state.role] || new Set();
  const listEl = $("#rbacToolList");
  listEl.innerHTML = ALL_TOOLS.map((tool) => {
    const ok = allowed.has(tool.id);
    return `
      <li class="rbac-item">
        <span>${escapeHtml(tool.label)}</span>
        <span class="${ok ? "rbac-allow" : "rbac-deny"}">${ok ? "● 允许" : "○ 拦截"}</span>
      </li>
    `;
  }).join("");
}

async function fetchJson(url, opts = {}) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(`${res.status} ${errText}`);
  }
  return res.json();
}

async function refreshHealth() {
  try {
    const data = await fetchJson("/health");
    const badge = $("#statusBadge");
    badge.className = `pill ${data.status === "ok" ? "pill-ok" : "pill-warn"}`;
    badge.innerHTML = `<span class="dot"></span>${data.status === "ok" ? "服务在线" : "服务降级"}`;
    $("#modeBadge").textContent = `MODE: ${(data.config?.agent_runtime_mode || "live").toUpperCase()}`;
    $("#kbBadge").textContent = `Chroma: ${data.indexed_chunks} chunks`;
  } catch (err) {
    const badge = $("#statusBadge");
    badge.className = "pill pill-warn";
    badge.innerHTML = `<span class="dot"></span>连接失败`;
  }
}

async function refreshTickets() {
  const rows = await fetchJson("/api/v1/tickets");
  $("#ticketCount").textContent = `${rows.length} 条`;
  const el = $("#ticketsList");
  if (!rows.length) {
    el.innerHTML = `<div class="data-card">暂无工单记录</div>`;
    return;
  }
  el.innerHTML = rows
    .map((t) => {
      const pCls = t.priority === "P0" ? "chip-p0" : t.priority === "P1" ? "chip-p1" : "chip-p2";
      const sCls = t.status === "ESCALATED" ? "chip-danger" : "chip-ok";
      return `
        <div class="data-card">
          <div class="data-card-top">
            <span class="data-card-title">${escapeHtml(t.ticket_id)}</span>
            <div>
              <span class="chip ${pCls}">${escapeHtml(t.priority)}</span>
              <span class="chip ${sCls}">${escapeHtml(t.status)}</span>
            </div>
          </div>
          <div>${escapeHtml(t.title)}</div>
          <div class="data-card-meta">订单: ${escapeHtml(t.order_id)} · 分类: ${escapeHtml(t.category)} · 创建角色: ${escapeHtml(t.created_by_role)}</div>
          <div class="data-card-meta">SLA: ${escapeHtml(t.sla_target)}</div>
        </div>
      `;
    })
    .join("");
}

async function refreshErp() {
  const [orders, inv] = await Promise.all([
    fetchJson("/api/v1/erp/orders"),
    fetchJson("/api/v1/erp/inventory"),
  ]);

  $("#orderCount").textContent = `${orders.length} 单`;
  $("#ordersList").innerHTML = orders
    .map((o) => {
      const stCls =
        o.status === "CUSTOMS_DELAYED" || o.status === "SYNC_ERROR"
          ? "chip-danger"
          : o.status === "DELIVERED"
            ? "chip-ok"
            : "chip-info";
      return `
        <div class="data-card">
          <div class="data-card-top">
            <span class="data-card-title">${escapeHtml(o.order_id)}</span>
            <div>
              ${o.customer_tier === "VIP" ? `<span class="chip chip-vip">VIP</span>` : ""}
              <span class="chip ${stCls}">${escapeHtml(o.status)}</span>
            </div>
          </div>
          <div>${escapeHtml(o.customer_name)} · ${escapeHtml(o.product_name)} × ${o.quantity}</div>
          <div class="data-card-meta">SKU: ${escapeHtml(o.sku)} · 金额: ¥${Number(o.amount_cny).toLocaleString()} · 延误: ${o.delay_hours}h</div>
        </div>
      `;
    })
    .join("");

  $("#inventoryCount").textContent = `${inv.length} SKU`;
  $("#inventoryList").innerHTML = inv
    .map((i) => {
      const stCls =
        i.stock_status === "OUT_OF_STOCK"
          ? "chip-danger"
          : i.stock_status === "LOW_STOCK"
            ? "chip-warn"
            : "chip-ok";
      return `
        <div class="data-card">
          <div class="data-card-top">
            <span class="data-card-title">${escapeHtml(i.sku)}</span>
            <span class="chip ${stCls}">${escapeHtml(i.stock_status)}</span>
          </div>
          <div>${escapeHtml(i.product_name)}（${escapeHtml(i.warehouse)}）</div>
          <div class="data-card-meta">可用: ${i.available_stock} · 预留: ${i.reserved_stock} · 安全阈值: ${i.safety_stock}</div>
        </div>
      `;
    })
    .join("");
}

async function refreshKnowledge() {
  const docs = await fetchJson("/api/v1/knowledge/docs");
  $("#docCount").textContent = `${docs.length} 份`;
  $("#docsList").innerHTML = docs
    .map(
      (d) => `
      <div class="data-card">
        <div class="data-card-top">
          <span class="data-card-title">${escapeHtml(d.filename)}</span>
          <span class="chip chip-info">${d.chunk_count} chunks</span>
        </div>
        <div class="data-card-meta">部门: ${escapeHtml(d.department)} · ID: ${escapeHtml(d.doc_id)}</div>
      </div>
    `
    )
    .join("");
}

async function refreshAudit() {
  const traces = await fetchJson("/api/v1/audit/traces?limit=15");
  $("#traceCount").textContent = `${traces.length} 条`;
  const el = $("#auditList");
  if (!traces.length) {
    el.innerHTML = `<div class="data-card">发起对话后将实时记录审计轨迹</div>`;
    return;
  }
  el.innerHTML = traces
    .map((t) => {
      const tools = (t.tools_used || []).join(" → ") || "无工具调用";
      return `
        <div class="data-card">
          <div class="data-card-top">
            <span class="data-card-title">${escapeHtml(t.trace_id)}</span>
            <span class="chip ${t.status === "success" ? "chip-ok" : "chip-danger"}">${t.latency_ms}ms</span>
          </div>
          <div>${escapeHtml(t.user_query.slice(0, 56))}${t.user_query.length > 56 ? "..." : ""}</div>
          <div class="data-card-meta">角色: ${escapeHtml(t.user_role)} · 工具: ${escapeHtml(tools)}</div>
        </div>
      `;
    })
    .join("");
}

async function refreshAllPanels() {
  await Promise.allSettled([
    refreshHealth(),
    refreshTickets(),
    refreshErp(),
    refreshKnowledge(),
    refreshAudit(),
  ]);
}

function appendUserMessage(text) {
  const container = $("#chatMessages");
  const welcome = container.querySelector(".welcome-card");
  if (welcome) welcome.remove();

  const el = document.createElement("div");
  el.className = "msg msg-user";
  el.innerHTML = `<div class="msg-bubble">${escapeHtml(text)}</div>`;
  container.appendChild(el);
  container.scrollTop = container.scrollHeight;
}

function createAssistantMessageNode() {
  const container = $("#chatMessages");
  const wrap = document.createElement("div");
  wrap.className = "msg msg-assistant";
  wrap.innerHTML = `
    <details class="trace-box" open>
      <summary>⚡ Agent 执行轨迹 <span class="trace-summary-badge">思考中...</span></summary>
      <div class="trace-steps"></div>
    </details>
    <div class="citations-slot"></div>
    <div class="msg-bubble md-body">正在连接智能体流式通道...</div>
    <div class="msg-footer"></div>
  `;
  container.appendChild(wrap);
  container.scrollTop = container.scrollHeight;
  return {
    wrap,
    traceSummary: wrap.querySelector(".trace-summary-badge"),
    traceSteps: wrap.querySelector(".trace-steps"),
    citationsSlot: wrap.querySelector(".citations-slot"),
    bubble: wrap.querySelector(".msg-bubble"),
    footer: wrap.querySelector(".msg-footer"),
  };
}

async function sendPrompt(message) {
  if (!message.trim() || state.streaming) return;
  state.streaming = true;
  $("#sendBtn").disabled = true;

  appendUserMessage(message);
  const ui = createAssistantMessageNode();
  let accumulatedText = "";
  let toolCount = 0;
  let currentTraceId = "";

  try {
    const response = await fetch("/api/v1/chat/stream", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-User-Role": state.role,
      },
      body: JSON.stringify({
        session_id: state.sessionId,
        message,
      }),
    });

    if (!response.ok || !response.body) {
      throw new Error(`HTTP ${response.status}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    const handleSseBlock = (block) => {
      let eventType = "message";
      const dataLines = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith("event:")) eventType = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (!dataLines.length) return;
      const payload = JSON.parse(dataLines.join("\n"));

      if (eventType === "meta") {
        currentTraceId = payload.trace_id;
        ui.traceSummary.textContent = `trace: ${payload.trace_id} · role: ${payload.user_role}`;
      } else if (eventType === "tool_start") {
        toolCount += 1;
        const step = document.createElement("div");
        step.className = "trace-step";
        step.dataset.tool = payload.tool;
        step.innerHTML = `
          <div class="trace-step-head">
            <span>▶ 调用工具：${escapeHtml(payload.tool)}</span>
            <span class="step-status">执行中...</span>
          </div>
          <div class="trace-step-args">args: ${escapeHtml(JSON.stringify(payload.args))}</div>
        `;
        ui.traceSteps.appendChild(step);
      } else if (eventType === "tool_end") {
        const pending = ui.traceSteps.querySelectorAll(`.trace-step[data-tool="${payload.tool}"]`);
        const step = pending[pending.length - 1];
        if (step) {
          step.classList.add(payload.ok ? "step-ok" : "step-warn");
          const statusEl = step.querySelector(".step-status");
          if (statusEl) statusEl.textContent = `${payload.ok ? "✓" : "!"} ${payload.latency_ms}ms`;
          const summaryEl = document.createElement("div");
          summaryEl.textContent = payload.summary;
          step.appendChild(summaryEl);
        }
      } else if (eventType === "citations" && Array.isArray(payload) && payload.length) {
        ui.citationsSlot.innerHTML = `
          <div class="citations-box">
            <div class="citations-title">📚 知识库来源溯源（命中 ${payload.length} 处）</div>
            ${payload
              .map(
                (c) => `
                <div class="citation-item">
                  <div class="citation-head">
                    <span>${escapeHtml(c.doc)} · ${escapeHtml(c.section)}</span>
                    <span>score: ${c.score}</span>
                  </div>
                  <div class="citation-snippet">${escapeHtml(String(c.snippet || "").slice(0, 140))}...</div>
                </div>
              `
              )
              .join("")}
          </div>
        `;
      } else if (eventType === "token") {
        accumulatedText += payload.content || "";
        ui.bubble.innerHTML = renderMarkdown(accumulatedText);
      } else if (eventType === "error") {
        ui.bubble.innerHTML = `<p style="color:#dc2626;font-weight:600;">${escapeHtml(payload.message)}</p>`;
        ui.traceSummary.textContent = "执行中断";
      } else if (eventType === "done") {
        ui.traceSummary.textContent = `已完成 · 调用 ${toolCount} 个工具 · 总耗时 ${payload.latency_ms}ms`;
        ui.footer.innerHTML = `
          <span>Trace ID: <code>${escapeHtml(payload.trace_id || currentTraceId)}</code></span>
          <span>耗时: ${payload.latency_ms}ms</span>
          <span>工具: ${(payload.tools_used || []).join(", ") || "无"}</span>
        `;
      }

      const container = $("#chatMessages");
      container.scrollTop = container.scrollHeight;
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() || "";
      for (const block of parts) {
        if (block.trim()) handleSseBlock(block);
      }
    }
  } catch (err) {
    ui.bubble.innerHTML = `<p style="color:#dc2626;">流式请求失败：${escapeHtml(err.message)}</p>`;
    ui.traceSummary.textContent = "请求异常";
  } finally {
    state.streaming = false;
    $("#sendBtn").disabled = false;
    await refreshAllPanels();
  }
}

function bindEvents() {
  $("#roleSelect").addEventListener("change", (e) => {
    state.role = e.target.value;
    renderRbacMatrix();
  });

  $("#newSessionBtn").addEventListener("click", () => {
    state.sessionId = `sess-${Math.random().toString(16).slice(2, 8)}`;
    $("#sessionIdDisplay").textContent = state.sessionId;
    $("#chatMessages").innerHTML = "";
  });

  $("#refreshAllBtn").addEventListener("click", () => refreshAllPanels());

  $$(".scenario-card").forEach((btn) => {
    btn.addEventListener("click", () => {
      const prompt = btn.dataset.prompt || "";
      $("#chatInput").value = "";
      sendPrompt(prompt);
    });
  });

  $("#chatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("#chatInput");
    const msg = input.value.trim();
    if (!msg) return;
    input.value = "";
    sendPrompt(msg);
  });

  $("#chatInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("#chatForm").requestSubmit();
    }
  });

  $$(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".tab-btn").forEach((b) => b.classList.remove("active"));
      $$(".tab-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`#tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  $("#uploadForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fileInput = $("#docFile");
    const statusEl = $("#uploadStatus");
    if (!fileInput.files?.length) return;

    const formData = new FormData();
    formData.append("file", fileInput.files[0]);
    formData.append("department", $("#docDept").value.trim() || "企业运营部");

    statusEl.textContent = "正在解析并写入 Chroma 向量库...";
    try {
      const res = await fetchJson("/api/v1/knowledge/upload", {
        method: "POST",
        body: formData,
      });
      statusEl.textContent = `✓ 已索引 ${res.filename}（${res.chunks_indexed} chunks）`;
      fileInput.value = "";
      await Promise.all([refreshKnowledge(), refreshHealth()]);
    } catch (err) {
      statusEl.style.color = "#dc2626";
      statusEl.textContent = `上传失败：${err.message}`;
    }
  });
}

renderRbacMatrix();
bindEvents();
refreshAllPanels();
