"""Two-phase checkout and order lifecycle.

preview_order  -> stores a confirmation (single use, user bound, cart-hash bound, short lived)
place_order    -> consumes it inside one locked transaction; nothing else can create an order.
"""

import hashlib
import json
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..domain import CartLine, OrderOut, PreviewOut, TimelineEvent, TrackOut
from ..errors import DomainError
from ..models import Cart, Order, OrderConfirmation, OrderEvent, Restaurant, User, utcnow
from ..timeutil import as_utc
from . import cart as cart_service
from . import guards, simulator
from .catalog import safe_label

CANCELLABLE = ("PLACED", "ACCEPTED")


def cart_hash(cart: Cart) -> str:
    payload = {
        "r": cart.restaurant_id,
        "i": sorted([i.dish_id, i.quantity, i.dish.price_inr] for i in cart.items),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _validated_cart(db: Session, user: User) -> tuple[Cart, Restaurant]:
    cart = cart_service.get_cart(db, user)
    if cart is None or not cart.items or cart.restaurant_id is None:
        raise DomainError("CART_EMPTY", "The cart is empty. Add dishes first.", status=409)
    restaurant = db.get(Restaurant, cart.restaurant_id)
    for item in cart.items:
        guards.check_dish(user, item.dish, restaurant)
    return cart, restaurant


def preview_order(db: Session, user: User, max_total: int | None = None) -> PreviewOut:
    s = get_settings()
    cart, restaurant = _validated_cart(db, user)
    summary = cart_service.summarize(db, user, cart)
    total = summary.subtotal
    if max_total is not None and total > max_total:
        raise DomainError(
            "BUDGET_EXCEEDED",
            f"The cart total ₹{total} is above the limit of ₹{max_total}. Remove or swap items first.",
            status=422,
            details={"total_inr": total, "max_total": max_total},
        )
    requires_ack = total > s.high_value_limit
    warnings = [w for w in cart_service.cart_warnings(user, cart, summary)]
    now = utcnow()
    conf = OrderConfirmation(
        id="cf_" + secrets.token_urlsafe(16),
        user_id=user.id,
        restaurant_id=restaurant.id,
        cart_hash=cart_hash(cart),
        total_inr=total,
        eta_minutes=summary.eta,
        requires_high_value_ack=requires_ack,
        snapshot={"items": [line.model_dump() for line in summary.lines], "restaurant_name": restaurant.name},
        expires_at=now + timedelta(minutes=s.preview_ttl_min),
    )
    # Only the newest preview stays usable.
    db.execute(
        update(OrderConfirmation)
        .where(OrderConfirmation.user_id == user.id, OrderConfirmation.consumed_at.is_(None))
        .values(consumed_at=now)
    )
    db.add(conf)
    db.commit()
    return PreviewOut(
        confirmation_id=conf.id,
        expires_at=conf.expires_at,
        restaurant_id=restaurant.id,
        restaurant_name=safe_label(restaurant.name, f"Restaurant {restaurant.id}"),
        items=summary.lines,
        total_inr=total,
        eta_minutes=summary.eta,
        requires_high_value_ack=requires_ack,
        warnings=warnings,
    )


def _order_out(db: Session, order: Order, already_placed: bool = False) -> OrderOut:
    restaurant = db.get(Restaurant, order.restaurant_id)
    return OrderOut(
        order_id=order.id,
        status=order.status,
        restaurant_id=order.restaurant_id,
        restaurant_name=safe_label(restaurant.name, f"Restaurant {restaurant.id}"),
        items=[CartLine(**i) for i in order.items],
        total_inr=order.total_inr,
        eta_minutes=order.eta_minutes,
        placed_at=order.placed_at,
        already_placed=already_placed,
    )


def place_order(db: Session, user: User, confirmation_id: str, acknowledge_high_value: bool = False) -> OrderOut:
    conf = db.execute(
        select(OrderConfirmation)
        .where(OrderConfirmation.id == confirmation_id, OrderConfirmation.user_id == user.id)
        .with_for_update()
    ).scalar_one_or_none()
    if conf is None:
        raise DomainError(
            "CONFIRMATION_INVALID",
            "Unknown confirmation id. Call preview_order, show the preview to the user, and use the id it returns.",
            status=409,
        )
    if conf.consumed_at is not None:
        existing = db.scalar(select(Order).where(Order.confirmation_id == conf.id, Order.user_id == user.id))
        if existing is not None:
            return _order_out(db, existing, already_placed=True)  # idempotent replay
        raise DomainError(
            "CONFIRMATION_INVALID",
            "This confirmation id is no longer valid (it was replaced by a newer preview). Call preview_order again.",
            status=409,
        )
    if as_utc(conf.expires_at) < utcnow():
        raise DomainError("CONFIRMATION_EXPIRED", "The preview expired. Call preview_order again.", status=409)

    cart = cart_service.get_cart(db, user)
    if cart is None or not cart.items or cart_hash(cart) != conf.cart_hash:
        raise DomainError(
            "CART_CHANGED",
            "The cart changed after the preview. Call preview_order again and re-confirm with the user.",
            status=409,
        )
    restaurant = db.get(Restaurant, cart.restaurant_id)
    for item in cart.items:
        guards.check_dish(user, item.dish, restaurant)  # re-run: profile or restaurant may have changed
    if conf.requires_high_value_ack and not acknowledge_high_value:
        raise DomainError(
            "HIGH_VALUE_ACK_REQUIRED",
            f"The total ₹{conf.total_inr} is above ₹{get_settings().high_value_limit}. Ask the user to explicitly "
            "confirm this amount, then call place_order with acknowledge_high_value=true.",
            status=409,
            details={"total_inr": conf.total_inr},
        )

    now = utcnow()
    summary = cart_service.summarize(db, user, cart)
    order = Order(
        id="ord_" + secrets.token_hex(6),
        user_id=user.id,
        restaurant_id=restaurant.id,
        confirmation_id=conf.id,
        status="PLACED",
        items=[line.model_dump() for line in summary.lines],
        total_inr=summary.subtotal,
        eta_minutes=conf.eta_minutes,
        placed_at=now,
        updated_at=now,
    )
    db.add(order)
    db.flush()
    db.add(OrderEvent(order_id=order.id, status="PLACED", at=now))
    conf.consumed_at = now
    cart_service._clear(cart)
    db.commit()
    return _order_out(db, order)


def _get_order(db: Session, user: User, order_id: str) -> Order:
    order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
    if order is None:
        raise DomainError("ORDER_NOT_FOUND", f"No order with id {order_id}.", status=404)
    return order


def track_order(db: Session, user: User, order_id: str) -> TrackOut:
    order = _get_order(db, user, order_id)
    simulator.advance_order(db, order)
    restaurant = db.get(Restaurant, order.restaurant_id)
    events = db.scalars(select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.id)).all()
    return TrackOut(
        order_id=order.id,
        status=order.status,
        restaurant_name=safe_label(restaurant.name, f"Restaurant {restaurant.id}"),
        eta_minutes=order.eta_minutes,
        eta_remaining_minutes=simulator.eta_remaining_minutes(order),
        timeline=[TimelineEvent(status=e.status, at=e.at) for e in events],
    )


def cancel_order(db: Session, user: User, order_id: str) -> OrderOut:
    order = _get_order(db, user, order_id)
    simulator.advance_order(db, order)
    db.refresh(order, with_for_update=True)
    if order.status not in CANCELLABLE:
        raise DomainError(
            "NOT_CANCELLABLE",
            f"Order {order.id} is {order.status} and can no longer be cancelled.",
            status=409,
            details={"status": order.status},
        )
    now = utcnow()
    order.status = "CANCELLED"
    order.updated_at = now
    db.add(OrderEvent(order_id=order.id, status="CANCELLED", at=now))
    db.commit()
    return _order_out(db, order)


def list_orders(db: Session, user: User, limit: int = 20) -> list[OrderOut]:
    orders = db.scalars(
        select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc()).limit(max(1, min(limit, 50)))
    ).all()
    for o in orders:
        simulator.advance_order(db, o)
    return [_order_out(db, o) for o in orders]
