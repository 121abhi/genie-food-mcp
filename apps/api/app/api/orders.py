from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..domain import OrderOut, PreviewOut, TrackOut
from ..models import User
from ..services import orders as order_service

router = APIRouter(tags=["orders"])


class PreviewIn(BaseModel):
    max_total: int | None = Field(default=None, ge=0, description="Hard cap the user stated, in rupees")


class PlaceIn(BaseModel):
    confirmation_id: str = Field(max_length=80)
    acknowledge_high_value: bool = False


@router.post("/api/orders/preview", response_model=PreviewOut)
def preview(body: PreviewIn | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> PreviewOut:
    return order_service.preview_order(db, user, body.max_total if body else None)


@router.post("/api/orders", response_model=OrderOut, status_code=201)
def place(body: PlaceIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> OrderOut:
    return order_service.place_order(db, user, body.confirmation_id, body.acknowledge_high_value)


@router.get("/api/orders", response_model=list[OrderOut])
def list_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[OrderOut]:
    return order_service.list_orders(db, user)


@router.get("/api/orders/{order_id}", response_model=TrackOut)
def track(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> TrackOut:
    return order_service.track_order(db, user, order_id)


@router.post("/api/orders/{order_id}/cancel", response_model=OrderOut)
def cancel(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> OrderOut:
    return order_service.cancel_order(db, user, order_id)
