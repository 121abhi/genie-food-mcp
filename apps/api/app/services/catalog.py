"""Restaurant search and menus. Unsafe dishes (diet/allergen) are hidden and only counted."""

import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..domain import DishOut, MenuOut, RestaurantOut, SearchOut
from ..errors import DomainError
from ..models import Dish, Restaurant, User
from . import guards
from .eta import canonical_city, city_centroid, eta_minutes, travel_minutes
from .sanitize import detect

MAX_LIMIT = 25


def safe_label(text: str | None, fallback: str) -> str:
    """Names come from the dataset; if one looks like an injection, serve a neutral label instead."""
    text = (text or "").strip()
    return fallback if (not text or detect(text)) else text


def user_travel_minutes(user: User, restaurant: Restaurant) -> int:
    """Travel time from the restaurant to the user's address (or a deterministic fallback)."""
    point: tuple[float, float] | None = None
    if user.address_lat is not None and user.address_lng is not None:
        point = (user.address_lat, user.address_lng)
    else:
        point = city_centroid(user.city) or city_centroid(restaurant.city)
    if point is None:
        return get_settings().default_travel_min
    return travel_minutes(restaurant.lat, restaurant.lng, point[0], point[1])


def dish_out(dish: Dish, travel: int) -> DishOut:
    return DishOut(
        dish_id=dish.id,
        restaurant_id=dish.restaurant_id,
        name=safe_label(dish.name, f"Dish {dish.id}"),
        price_inr=dish.price_inr,
        spice_level=dish.spice_level,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        allergens=list(dish.allergens or []),
        prep_minutes=dish.prep_minutes,
        rating=dish.rating,
        eta_minutes=eta_minutes(dish.prep_minutes, travel),
    )


def restaurant_out(r: Restaurant, travel: int, dishes: list[DishOut] | None = None, matching: int = 0) -> RestaurantOut:
    return RestaurantOut(
        restaurant_id=r.id,
        name=safe_label(r.name, f"Restaurant {r.id}"),
        city=r.city,
        cuisine=r.cuisine,
        rating=r.rating,
        price_band=r.price_band,
        is_open=r.is_open,
        open_hours=r.open_hours,
        travel_minutes=travel,
        untrusted_text=r.description_safe,
        matching_dish_count=matching,
        dishes=dishes or [],
    )


def search_restaurants(
    db: Session,
    user: User,
    *,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    city: str | None = None,
    include_closed: bool = False,
    sort: str = "rating",
    limit: int = 10,
    dishes_per_restaurant: int = 5,
) -> SearchOut:
    limit = max(1, min(int(limit or 10), MAX_LIMIT))
    city_used = (canonical_city(city) or (city.strip() if city else None)) or user.city

    stmt = select(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
    if city_used:
        stmt = stmt.where(func.lower(Restaurant.city) == city_used.lower())
    if not include_closed:
        stmt = stmt.where(Restaurant.is_open.is_(True))
    if cuisine:
        stmt = stmt.where(func.lower(Restaurant.cuisine).contains(cuisine.strip().lower(), autoescape=True))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if max_price is not None:
        stmt = stmt.where(Dish.price_inr <= max_price)
    if min_spice is not None:
        stmt = stmt.where(Dish.spice_level >= min_spice)
    if max_spice is not None:
        stmt = stmt.where(Dish.spice_level <= max_spice)
    if veg_only:
        stmt = stmt.where(Dish.veg_type == "veg")

    tokens = re.findall(r"[a-z0-9]+", (query or "").lower())
    travel_cache: dict[str, int] = {}
    grouped: dict[str, tuple[Restaurant, list[DishOut]]] = {}
    hidden = 0

    for dish, rest in db.execute(stmt).all():
        if tokens:
            hay = f"{dish.name} {rest.name} {rest.cuisine}".lower()
            if not all(t in hay for t in tokens):
                continue
        travel = travel_cache.setdefault(rest.id, user_travel_minutes(user, rest))
        if max_eta_minutes is not None and eta_minutes(dish.prep_minutes, travel) > max_eta_minutes:
            continue
        if not guards.is_dish_safe(user, dish):
            hidden += 1
            continue
        grouped.setdefault(rest.id, (rest, []))[1].append(dish_out(dish, travel))

    rows = list(grouped.values())
    for _, dishes in rows:
        dishes.sort(key=lambda d: (-(d.rating or 0), d.price_inr, d.dish_id))

    def key(item: tuple[Restaurant, list[DishOut]]):
        rest, dishes = item
        if sort == "eta":
            return (min(d.eta_minutes for d in dishes), -(rest.rating or 0), rest.id)
        if sort == "price":
            return (min(d.price_inr for d in dishes), -(rest.rating or 0), rest.id)
        return (-(rest.rating or 0), min(d.eta_minutes for d in dishes), rest.id)

    rows.sort(key=key)
    results = [
        restaurant_out(r, travel_cache[r.id], dishes[:dishes_per_restaurant], matching=len(dishes))
        for r, dishes in rows[:limit]
    ]
    note = None
    if not results:
        note = "No safe dishes matched. Try relaxing price, ETA, spice or cuisine filters."
        if hidden:
            note += f" {hidden} matching dish(es) were hidden because of the user's diet or allergens."
    return SearchOut(
        results=results,
        total_restaurants_matched=len(rows),
        hidden_unsafe_count=hidden,
        city_used=city_used,
        note=note,
    )


def get_menu(db: Session, user: User, restaurant_id: str) -> MenuOut:
    rest = db.get(Restaurant, restaurant_id)
    if rest is None:
        raise DomainError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id}.", status=404)
    travel = user_travel_minutes(user, rest)
    dishes = list(db.scalars(select(Dish).where(Dish.restaurant_id == rest.id).order_by(Dish.veg_type, Dish.name)))
    safe = [dish_out(d, travel) for d in dishes if guards.is_dish_safe(user, d)]
    hidden = len(dishes) - len(safe)
    note: Any = None
    if not rest.is_open:
        note = "This restaurant is closed and cannot take orders right now."
    return MenuOut(
        restaurant=restaurant_out(rest, travel, matching=len(safe)),
        dishes=safe,
        hidden_unsafe_count=hidden,
        note=note,
    )
