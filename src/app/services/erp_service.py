"""Mock ERP service for order status, logistics delay, and warehouse inventory queries."""

from __future__ import annotations

from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.db_models import InventoryItem, Order


def list_orders(session: Session, limit: int = 50) -> list[Order]:
    stmt = select(Order).order_by(Order.order_id.asc()).limit(limit)
    return list(session.scalars(stmt).all())


def get_order_by_id(session: Session, order_id: str) -> dict[str, Any]:
    normalized = order_id.strip().upper()
    order = session.get(Order, normalized)
    if not order:
        return {
            "found": False,
            "order_id": normalized,
            "message": f"未在 ERP 系统中找到订单 {normalized}，请向用户核实完整订单号（例如 ORD-2026-1002）。",
        }
    return {
        "found": True,
        "order_id": order.order_id,
        "customer_name": order.customer_name,
        "customer_tier": order.customer_tier,
        "sku": order.sku,
        "product_name": order.product_name,
        "quantity": order.quantity,
        "amount_cny": order.amount_cny,
        "status": order.status,
        "carrier": order.carrier,
        "tracking_no": order.tracking_no,
        "delay_hours": order.delay_hours,
        "promised_delivery": order.promised_delivery,
        "notes": order.notes,
    }


def list_inventory(session: Session, limit: int = 50) -> list[InventoryItem]:
    stmt = select(InventoryItem).order_by(InventoryItem.sku.asc()).limit(limit)
    return list(session.scalars(stmt).all())


def query_inventory_items(session: Session, query: str) -> dict[str, Any]:
    keyword = query.strip()
    if not keyword:
        return {"found": False, "items": [], "message": "请提供 SKU 编号或产品关键词。"}

    exact = session.get(InventoryItem, keyword.upper())
    if exact:
        items = [exact]
    else:
        pattern = f"%{keyword}%"
        stmt = select(InventoryItem).where(
            or_(
                InventoryItem.sku.ilike(pattern),
                InventoryItem.product_name.ilike(pattern),
                InventoryItem.warehouse.ilike(pattern),
            )
        )
        items = list(session.scalars(stmt).all())

    if not items:
        return {
            "found": False,
            "query": keyword,
            "items": [],
            "message": f"未检索到与 '{keyword}' 匹配的 SKU 或库存记录。",
        }

    return {
        "found": True,
        "query": keyword,
        "items": [
            {
                "sku": item.sku,
                "product_name": item.product_name,
                "warehouse": item.warehouse,
                "available_stock": item.available_stock,
                "reserved_stock": item.reserved_stock,
                "safety_stock": item.safety_stock,
                "stock_status": item.stock_status,
                "restock_eta_days": item.restock_eta_days,
            }
            for item in items
        ],
    }
