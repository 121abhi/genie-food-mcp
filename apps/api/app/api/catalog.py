from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..domain import MenuOut, SearchOut
from ..models import User
from ..services import catalog

router = APIRouter(tags=["catalog"])


@router.get("/api/restaurants", response_model=SearchOut)
def search(
    q: str | None = Query(default=None, max_length=100),
    cuisine: str | None = Query(default=None, max_length=60),
    veg_only: bool = False,
    max_price: int | None = Query(default=None, ge=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    city: str | None = Query(default=None, max_length=60),
    include_closed: bool = False,
    sort: Literal["rating", "eta", "price"] = "rating",
    limit: int = Query(default=10, ge=1, le=25),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SearchOut:
    return catalog.search_restaurants(
        db, user, query=q, cuisine=cuisine, veg_only=veg_only, max_price=max_price, min_rating=min_rating,
        max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice, city=city,
        include_closed=include_closed, sort=sort, limit=limit,
    )


@router.get("/api/restaurants/{restaurant_id}/menu", response_model=MenuOut)
def menu(restaurant_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> MenuOut:
    return catalog.get_menu(db, user, restaurant_id)
