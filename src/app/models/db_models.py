"""Database ORM models for mock ERP, ticketing, chat history, and audit traces."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Order(Base):
    """Mock ERP order table."""

    __tablename__ = "erp_orders"

    order_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    customer_name: Mapped[str] = mapped_column(String(120), nullable=False)
    customer_tier: Mapped[str] = mapped_column(String(20), nullable=False, default="Standard")
    sku: Mapped[str] = mapped_column(String(40), nullable=False)
    product_name: Mapped[str] = mapped_column(String(160), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    amount_cny: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    carrier: Mapped[str] = mapped_column(String(60), nullable=False, default="SF-Express")
    tracking_no: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    delay_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    promised_delivery: Mapped[str] = mapped_column(String(40), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class InventoryItem(Base):
    """Mock ERP warehouse inventory table."""

    __tablename__ = "erp_inventory"

    sku: Mapped[str] = mapped_column(String(40), primary_key=True)
    product_name: Mapped[str] = mapped_column(String(160), nullable=False)
    warehouse: Mapped[str] = mapped_column(String(60), nullable=False)
    available_stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reserved_stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    safety_stock: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    stock_status: Mapped[str] = mapped_column(String(24), nullable=False, default="NORMAL")
    restock_eta_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SupportTicket(Base):
    """Mock enterprise support/incident ticket table."""

    __tablename__ = "support_tickets"

    ticket_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    order_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    priority: Mapped[str] = mapped_column(String(10), nullable=False, default="P2")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OPEN")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_role: Mapped[str] = mapped_column(String(40), nullable=False, default="support_agent")
    sla_target: Mapped[str] = mapped_column(String(80), nullable=False, default="4小时内响应")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ChatMessage(Base):
    """Multi-turn conversation memory table."""

    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AuditTrace(Base):
    """Enterprise audit trail for every agent turn."""

    __tablename__ = "audit_traces"

    trace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    user_role: Mapped[str] = mapped_column(String(40), nullable=False)
    runtime_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="live")
    user_query: Mapped[str] = mapped_column(Text, nullable=False)
    tools_used_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    citations_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="success")
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
