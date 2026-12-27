from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..domain import CartOut
from ..models import User
from ..services import cart as cart_service

router = APIRouter(tags=["cart"])


class AddItemIn(BaseModel):
    dish_id: str = Field(max_length=20)
    quantity: int = Field(default=1, ge=0, le=100)
    mode: Literal["add", "set"] = "add"
    replace_cart: bool = False


@router.get("/api/cart", response_model=CartOut)
def get_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> CartOut:
    return cart_service.view_cart(db, user)


@router.post("/api/cart/items", response_model=CartOut)
def add_item(body: AddItemIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> CartOut:
    return cart_service.add_to_cart(db, user, body.dish_id, body.quantity, body.mode, body.replace_cart)


@router.delete("/api/cart/items/{dish_id}", response_model=CartOut)
def remove_item(dish_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> CartOut:
    return cart_service.add_to_cart(db, user, dish_id, quantity=0, mode="set")
