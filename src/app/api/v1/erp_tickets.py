"""Read-only mock ERP & Ticket inspector endpoints powering the live right-hand console."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.core.security import verify_api_token
from app.models.schemas import InventoryOut, OrderOut, TicketOut
from app.services.db import db_session
from app.services.erp_service import list_inventory, list_orders
from app.services.ticket_service import list_tickets

router = APIRouter(prefix="/api/v1", tags=["erp-tickets"], dependencies=[Depends(verify_api_token)])


@router.get("/erp/orders", response_model=list[OrderOut])
def get_orders(settings: Settings = Depends(get_settings)) -> list[OrderOut]:
    with db_session(settings) as session:
        return [OrderOut.model_validate(o) for o in list_orders(session)]


@router.get("/erp/inventory", response_model=list[InventoryOut])
def get_inventory(settings: Settings = Depends(get_settings)) -> list[InventoryOut]:
    with db_session(settings) as session:
        return [InventoryOut.model_validate(i) for i in list_inventory(session)]


@router.get("/tickets", response_model=list[TicketOut])
def get_tickets(
    order_id: str | None = None,
    status: str | None = None,
    settings: Settings = Depends(get_settings),
) -> list[TicketOut]:
    with db_session(settings) as session:
        return [TicketOut.model_validate(t) for t in list_tickets(session, order_id=order_id, status=status)]
