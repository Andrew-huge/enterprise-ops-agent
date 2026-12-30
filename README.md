# Enterprise Ops Agent — 企业知识库与 ERP/工单协同智能体

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-SSE%20Streaming-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangChain](https://img.shields.io/badge/LangChain-Tool%20Calling%20%2B%20RAG-1C3C3C)](https://www.langchain.com/)
[![Chroma](https://img.shields.io/badge/Chroma-Vector%20Store-FF6B35)](https://www.trychroma.com/)
[![Docker](https://img.shields.io/badge/Docker%20Compose-Nginx%20Gateway-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)

面向 **企业 AI 落地与前线部署（AI FDE）场景** 设计的生产级 AI Agent Web 项目。系统打通了「非结构化企业知识库（Chroma RAG）」与「结构化业务系统（模拟 ERP 订单/库存 + 工单流转）」，提供配置全外置、可观测 SSE 流式交互、RBAC 权限护栏、审计追踪以及 Docker + Nginx 一键容器化交付能力。

---

## 一、项目背景与解决的业务痛点

| 企业真实痛点 | 传统 Demo 局限 | 本项目工程解法 |
| :--- | :--- | :--- |
| **信息孤岛、跨系统排障低效** | SOP 规范在文档、订单在 ERP、异常处理在工单系统，客服人工切换耗时 | Agent 自动编排 **RAG + ERP/工单 Tool Calling**，单轮完成“查单 → 匹配 SLA → 自动建单”闭环 |
| **大模型幻觉与执行黑盒** | 直接生成答案无法验证来源，且写操作缺乏权限与防重护栏 | 检索输出 **文档/章节/相关度引用卡片**；SSE 实时暴露工具调用入参与耗时；写操作强制 RBAC 与幂等防重 |
| **客户环境差异大、难以迁移** | 模型地址、密钥、Prompt 与规则写死在代码中，交付新客户改造成本高 | **配置全外置**：OpenAI 兼容接口（DeepSeek/通义千问/Ollama）与 `configs/*.yaml` 零代码切换 |
| **流式接口上线易卡顿/504** | 反向代理默认缓冲与 gzip 压缩导致 SSE 憋字，长推理触发 60s 超时 | **生产级 Nginx 网关配置**：同域代理免跨域、关闭 `proxy_buffering`/`gzip`、拉长 `proxy_read_timeout` 至 `300s` |

---

## 二、系统架构图

```mermaid
flowchart TB
    User["业务用户 / 客服运营人员 (Web 控制台)"]

    subgraph Gateway["接入与网关层 (Docker Network)"]
        Nginx["Nginx 网关 (同域静态托管 + SSE 零缓冲代理)"]
    end

    subgraph Backend["FastAPI 后端服务"]
        API["REST API 与 SSE 流式接口 (/api/v1/chat/stream)"]
        Auth["轻量鉴权与角色解析 (X-User-Role)"]
        Agent["LangChain Agent 编排器 (多步规划 + 结构化 SSE 事件流)"]
        Audit["审计与追踪服务 (trace_id / 耗时 / 工具链落库)"]
    end

    subgraph Capabilities["双源工具与知识层"]
        RAG["RAG 检索服务 (章节切块 / 元数据溯源)"]
        ERP["模拟 ERP 服务 (订单状态 / 物流延误 / 实时库存)"]
        Ticket["模拟工单服务 (查询 / 幂等建单 / P0 升级)"]
    end

    subgraph Storage["持久化存储与外置配置"]
        Chroma[("Chroma 向量库 (Docker Volume 持久化)")]
        DB[("SQLite 模拟业务与审计库 (Docker Volume 持久化)")]
        Configs["外置配置 (.env + configs/prompts.yaml + agent_policy.yaml)"]
    end

    LLM["外部大模型与 Embedding API (DeepSeek / 通义千问 / OpenAI 兼容 / Ollama)"]

    User -->|"HTTP / SSE (Port 8080)"| Nginx
    Nginx -->|"静态页面 (/)"| User
    Nginx -->|"/api/ 与 SSE 长连接"| API
    API --> Auth --> Agent
    Agent --> RAG
    Agent --> ERP
    Agent --> Ticket
    Agent <-->|"Function Calling / Streaming"| LLM
    RAG <--> Chroma
    RAG -.->|"Embedding"| LLM
    ERP <--> DB
    Ticket <--> DB
    Agent --> Audit --> DB
    Configs -.->|"运行时注入 (只读挂载)"| Backend
```

---

## 三、核心技术亮点

1. **可观测的结构化 SSE 流式交互**
   - `/api/v1/chat/stream` 按标准事件协议实时推送 `meta` → `tool_start` → `tool_end` → `citations` → `token` → `done`。
   - 前端控制台支持折叠展开每一步工具调用参数、耗时（ms）与知识出处卡片，右侧工单与审计看板自动同步刷新。
2. **章节级溯源的企业知识库 RAG**
   - 基于 Chroma 持久化存储，支持 `.md` / `.txt` / `.pdf` 在线上传、按 Markdown 标题保留章节元数据切块、相似度阈值过滤与幂等更新。
   - 支持 `openai_compatible` 云端向量接口及 `local_hash` 零下载离线轻量向量（方便 CI 测试与内网快速验收）。
3. **高可靠 Tool Calling 与企业级写操作护栏**
   - 所有业务工具通过 Pydantic `args_schema` 强类型约束参数；写操作（建单/升级）受外置 `configs/agent_policy.yaml` 的 RBAC 角色矩阵校验（`viewer` / `support_agent` / `ops_admin`）。
   - `create_support_ticket` 内置同订单+同分类未关闭工单的**幂等防重保护**，每次对话自动写入 `audit_traces` 审计表。
4. **多阶段 Docker + Nginx 一键生产部署**
   - `Dockerfile` 基于 `python:3.12-slim` 多阶段构建，先安装依赖再利用缓存拷贝源码，以非 root 用户运行并内置 `HEALTHCHECK`。
   - `docker-compose.yml` 编排内网隔离的后端、命名 Volume 持久化及 Nginx 网关，并预留 `--profile chroma-server` 独立向量库扩展入口。
5. **自动化单测与离线评测集**
   - 内置 `pytest` 端到端集成测试（`tests/test_api_and_agent.py`）与 8 组企业场景评测脚本（`eval/run_eval.py`），可量化输出工具路由准确率、RAG 引用命中率、RBAC 拦截通过率与 P95 延迟。

---

## 四、运行效果演示

> 下方为本地实测渲染的企业控制台界面截图（展示「三源闭环：查 VIP 订单 + 匹配 SLA 引用 + 自动建 P1 工单」实时流式轨迹与右侧工单看板联动）：

![企业智能体控制台实时演示](docs/images/demo-console-live.png)

---

## 五、3 步快速启动指南

### 方式 A：Docker Compose 一键生产部署（推荐）

前置条件：已安装 Docker 与 `docker compose`。

**第 1 步：克隆仓库**

```bash
git clone https://github.com/Andrew-huge/enterprise-ops-agent.git
cd enterprise-ops-agent
```

**第 2 步：配置环境变量**

```bash
# macOS / Linux
cp .env.example .env

# Windows PowerShell
Copy-Item .env.example .env
```

编辑 `.env`，填入你的 OpenAI 兼容模型密钥（如 DeepSeek、通义千问或本地 Ollama）；如果暂未配置 Key 想先体验完整界面与工具链路，可将 `AGENT_RUNTIME_MODE=demo`、`EMBEDDING_PROVIDER=local_hash`。

```dotenv
AGENT_RUNTIME_MODE=live
LLM_API_KEY=your_llm_api_key_here
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
```

**第 3 步：一键构建并启动**

```bash
docker compose up -d --build
docker compose ps
```

启动完成后访问：
- **企业 Web 控制台**：`http://localhost:8080`
- **健康检查接口**：`http://localhost:8080/health`

### 方式 B：本地 Python 虚拟环境运行与验证

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"

# 运行端到端单测与离线评测
.venv\Scripts\pytest -v
.venv\Scripts\python.exe eval\run_eval.py

# 本地启动（演示模式零 Key 直接体验，或配置 .env 后切回 live 模式）
$env:AGENT_RUNTIME_MODE="demo"; $env:EMBEDDING_PROVIDER="local_hash"
.venv\Scripts\uvicorn.exe app.main:app --app-dir src --host 127.0.0.1 --port 8000
```

---

## 六、项目目录结构

```text
enterprise-ops-agent/
├── configs/                    # 外置配置（prompts.yaml、agent_policy.yaml、示例企业 SOP）
├── deploy/
│   └── nginx.conf              # Nginx 同域代理与 SSE 防缓冲/防 504 配置
├── docs/images/                # README 真实界面演示截图
├── eval/                       # 企业场景评测集与自动化评测脚本
├── frontend/                   # 零构建三栏可视化 Web 控制台（HTML/CSS/ES Module）
├── scripts/
│   └── seed_data.py            # 模拟 ERP 订单/库存/工单与 Chroma 知识库幂等初始化脚本
├── src/app/
│   ├── agent/                  # LangChain 模型工厂、StructuredTool 封装与 SSE 编排器
│   ├── api/v1/                 # chat(SSE)、knowledge、erp_tickets、system 路由
│   ├── core/                   # 配置加载器、结构化 JSON 日志、鉴权与角色解析
│   ├── models/                 # SQLAlchemy ORM 与 Pydantic Schema
│   ├── services/               # 数据库、ERP、工单、Chroma RAG 与审计服务
│   └── main.py                 # FastAPI 入口与生命周期管理
├── tests/                      # pytest 端到端集成测试
├── .dockerignore
├── .env.example                # 零硬编码环境变量模板
├── .gitignore
├── Dockerfile                  # 多阶段精简构建镜像
├── docker-compose.yml          # 一键编排后端、持久化数据卷与 Nginx 网关
├── pyproject.toml
└── requirements.txt
```

---

## 七、核心接口一览

| 方法与路径 | 说明 |
| :--- | :--- |
| `GET /health` | 服务健康检查（数据库、Chroma 向量片段数及脱敏运行配置） |
| `POST /api/v1/chat/stream` | SSE 流式智能体对话（支持 `X-User-Role` 角色头） |
| `GET /api/v1/sessions/{session_id}/history` | 获取指定会话的多轮对话历史 |
| `GET /api/v1/knowledge/docs` | 列出 Chroma 中已索引的企业知识文档及分块数 |
| `POST /api/v1/knowledge/upload` | 上传 `.md` / `.txt` / `.pdf` 文档并实时写入向量库 |
| `DELETE /api/v1/knowledge/docs/{doc_id}` | 按文档 ID 删除向量库索引 |
| `GET /api/v1/erp/orders` & `/erp/inventory` | 查询模拟 ERP 订单与仓库实时库存 |
| `GET /api/v1/tickets` | 实时查看工单看板状态 |
| `GET /api/v1/audit/traces` | 查看全链路调用审计记录（`trace_id` / 工具链 / 耗时） |
