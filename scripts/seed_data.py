"""Idempotent seed script for mock ERP orders, inventory, tickets, and Chroma SOP knowledge base."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from app.core.config import Settings, get_settings
from app.models.db_models import InventoryItem, Order, SupportTicket
from app.services.db import db_session, init_db
from app.services.rag_service import get_rag_service

SAMPLE_ORDERS_DATA: list[dict[str, Any]] = [
    {
        "order_id": "ORD-2026-1001",
        "customer_name": "华东智造科技有限公司",
        "customer_tier": "Gold",
        "sku": "SKU-EDGE-200",
        "product_name": "工业边缘计算网关 Pro",
        "quantity": 5,
        "amount_cny": 18500.0,
        "status": "IN_TRANSIT",
        "carrier": "顺丰速运",
        "tracking_no": "SF1029384756",
        "delay_hours": 0,
        "promised_delivery": "2026-12-31 18:00",
        "notes": "干线运输正常，预计次日送达上海浦东分拨中心。",
    },
    {
        "order_id": "ORD-2026-1002",
        "customer_name": "星海医疗集团（核心大客户）",
        "customer_tier": "VIP",
        "sku": "SKU-GPU-400",
        "product_name": "AI 推理加速卡 X400",
        "quantity": 2,
        "amount_cny": 36000.0,
        "status": "CUSTOMS_DELAYED",
        "carrier": "京东企业物流",
        "tracking_no": "JD9988112233",
        "delay_hours": 52,
        "promised_delivery": "2026-12-28 12:00",
        "notes": "华南保税仓清关滞留超 48 小时，客户已两次催单。",
    },
    {
        "order_id": "ORD-2026-1003",
        "customer_name": "蓝鲸零售连锁",
        "customer_tier": "Standard",
        "sku": "SKU-SCAN-105",
        "product_name": "高精度条码扫描终端 S5",
        "quantity": 20,
        "amount_cny": 9600.0,
        "status": "SYNC_ERROR",
        "carrier": "德邦快递",
        "tracking_no": "",
        "delay_hours": 30,
        "promised_delivery": "2026-12-29 18:00",
        "notes": "ERP 与华北 WMS 仓配同步失败（错误码 WMS-409），尚未出库。",
    },
    {
        "order_id": "ORD-2026-1004",
        "customer_name": "启明新能源股份",
        "customer_tier": "VIP",
        "sku": "SKU-SENSOR-88",
        "product_name": "温湿度工业物联网传感套件",
        "quantity": 10,
        "amount_cny": 14200.0,
        "status": "DELIVERED",
        "carrier": "顺丰速运",
        "tracking_no": "SF5566778899",
        "delay_hours": 0,
        "promised_delivery": "2026-12-26 16:00",
        "notes": "客户已签收，反映其中 1 套外箱轻微破损。",
    },
]

SAMPLE_INVENTORY_DATA: list[dict[str, Any]] = [
    {
        "sku": "SKU-EDGE-200",
        "product_name": "工业边缘计算网关 Pro",
        "warehouse": "上海青浦主仓",
        "available_stock": 42,
        "reserved_stock": 8,
        "safety_stock": 15,
        "stock_status": "NORMAL",
        "restock_eta_days": 0,
    },
    {
        "sku": "SKU-GPU-400",
        "product_name": "AI 推理加速卡 X400",
        "warehouse": "深圳前海保税仓",
        "available_stock": 6,
        "reserved_stock": 4,
        "safety_stock": 10,
        "stock_status": "LOW_STOCK",
        "restock_eta_days": 4,
    },
    {
        "sku": "SKU-SCAN-105",
        "product_name": "高精度条码扫描终端 S5",
        "warehouse": "北京大兴仓",
        "available_stock": 85,
        "reserved_stock": 20,
        "safety_stock": 20,
        "stock_status": "NORMAL",
        "restock_eta_days": 0,
    },
    {
        "sku": "SKU-SENSOR-88",
        "product_name": "温湿度工业物联网传感套件",
        "warehouse": "上海青浦主仓",
        "available_stock": 0,
        "reserved_stock": 0,
        "safety_stock": 12,
        "stock_status": "OUT_OF_STOCK",
        "restock_eta_days": 5,
    },
]

SAMPLE_TICKETS_DATA: list[dict[str, Any]] = [
    {
        "ticket_id": "TKT-20261229-A001",
        "order_id": "ORD-2026-1003",
        "category": "erp_incident",
        "priority": "P1",
        "status": "OPEN",
        "title": "订单 ORD-2026-1003 ERP-WMS 同步失败排查",
        "description": "WMS 返回错误码 WMS-409 导致未出库，已通知交付 IT 排查。",
        "created_by_role": "support_agent",
        "sla_target": "1小时内技术支持介入",
    },
]


def seed_all(settings: Settings | None = None) -> dict[str, int]:
    cfg = settings or get_settings()
    init_db(cfg)

    orders_added = 0
    inv_added = 0
    tickets_added = 0

    with db_session(cfg) as session:
        for row in SAMPLE_ORDERS_DATA:
            if session.get(Order, row["order_id"]) is None:
                session.add(Order(**row))
                orders_added += 1
        for row in SAMPLE_INVENTORY_DATA:
            if session.get(InventoryItem, row["sku"]) is None:
                session.add(InventoryItem(**row))
                inv_added += 1
        for row in SAMPLE_TICKETS_DATA:
            if session.get(SupportTicket, row["ticket_id"]) is None:
                session.add(SupportTicket(**row))
                tickets_added += 1

    rag = get_rag_service(cfg)
    seed_dir = cfg.config_path / "seed_docs"
    docs_indexed = 0
    total_chunks = 0
    dept_map = {
        "sla_logistics_policy.md": "物流履约部",
        "return_refund_sop.md": "售后服务部",
        "erp_troubleshooting_manual.md": "企业 IT 与交付部",
    }
    if seed_dir.exists():
        for md_file in sorted(seed_dir.glob("*.md")):
            text = md_file.read_text(encoding="utf-8")
            res = rag.upsert_document(
                filename=md_file.name,
                content=text,
                department=dept_map.get(md_file.name, "企业运营部"),
            )
            docs_indexed += 1
            total_chunks += int(res["chunks_indexed"])

    return {
        "orders_added": orders_added,
        "inventory_added": inv_added,
        "tickets_added": tickets_added,
        "docs_indexed": docs_indexed,
        "total_chunks": total_chunks,
    }


if __name__ == "__main__":
    summary = seed_all()
    print(f"[seed_data] Initialization complete: {summary}")
