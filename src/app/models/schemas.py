"""Pydantic request/response schemas for REST API and SSE events."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    session_id: str = Field(default="default-session", min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=4000)


class ChatHistoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: str
    role: str
    content: str
    trace_id: str
    created_at: datetime


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    order_id: str
    customer_name: str
    customer_tier: str
    sku: str
    product_name: str
    quantity: int
    amount_cny: float
    status: str
    carrier: str
    tracking_no: str
    delay_hours: int
    promised_delivery: str
    notes: str


class InventoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sku: str
    product_name: str
    warehouse: str
    available_stock: int
    reserved_stock: int
    safety_stock: int
    stock_status: str
    restock_eta_days: int


class TicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ticket_id: str
    order_id: str
    category: str
    priority: str
    status: str
    title: str
    description: str
    created_by_role: str
    sla_target: str
    created_at: datetime


class KnowledgeDocOut(BaseModel):
    doc_id: str
    filename: str
    department: str
    chunk_count: int


class KnowledgeUploadResponse(BaseModel):
    doc_id: str
    filename: str
    department: str
    chunks_indexed: int


class AuditTraceOut(BaseModel):
    trace_id: str
    session_id: str
    user_role: str
    runtime_mode: str
    user_query: str
    tools_used: list[str]
    citations: list[dict[str, Any]]
    status: str
    latency_ms: int
    created_at: datetime


class HealthResponse(BaseModel):
    status: str
    database: str
    vector_store: str
    indexed_chunks: int
    config: dict[str, Any]
