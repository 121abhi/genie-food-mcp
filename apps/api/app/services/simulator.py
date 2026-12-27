"""Order lifecycle simulator: PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED.

Time is derived from `placed_at`, so progress is computed on read (lazy) as well as by the background
loop. Either alone is correct, which means a restarted or sleeping free-tier worker cannot stall orders.

Demo timeline: the whole lifecycle takes max(60, eta_minutes * 3) seconds, divided by SIM_SPEED.
"""

import asyncio
import logging
import math
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal
from ..models import Order, OrderEvent, utcnow
from ..timeutil import as_utc

log = logging.getLogger("twiggy.simulator")

TERMINAL = ("DELIVERED", "CANCELLED")
STAGES = ("ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")


def total_demo_seconds(order: Order) -> float:
    return float(max(60, order.eta_minutes * 3))


def stage_offsets(order: Order) -> list[tuple[str, float]]:
    """(status, offset in demo seconds from placed_at)."""
    total = total_demo_seconds(order)
    return [
        ("ACCEPTED", max(5.0, total * 0.10)),
        ("PREPARING", total * 0.20),
        ("OUT_FOR_DELIVERY", total * 0.60),
        ("DELIVERED", total),
    ]


def elapsed_demo_seconds(order: Order, now: datetime) -> float:
    return (now - as_utc(order.placed_at)).total_seconds() * get_settings().sim_speed


def eta_remaining_minutes(order: Order, now: datetime | None = None) -> int:
    if order.status == "DELIVERED":
        return 0
    if order.status == "CANCELLED":
        return 0
    now = now or utcnow()
    frac = min(1.0, max(0.0, elapsed_demo_seconds(order, now) / total_demo_seconds(order)))
    return max(0, math.ceil(order.eta_minutes * (1 - frac)))


def advance_order(db: Session, order: Order, now: datetime | None = None) -> list[str]:
    """Apply every transition that is due. Returns the statuses newly reached."""
    if order.status in TERMINAL:
        return []
    now = now or utcnow()
    db.refresh(order, with_for_update=True)  # serialise with the background loop on Postgres
    if order.status in TERMINAL:
        return []
    speed = get_settings().sim_speed
    elapsed = elapsed_demo_seconds(order, now)
    seen = set(db.scalars(select(OrderEvent.status).where(OrderEvent.order_id == order.id)))
    reached: list[str] = []
    for status, offset in stage_offsets(order):
        if elapsed >= offset and status not in seen:
            at = as_utc(order.placed_at) + timedelta(seconds=offset / speed)
            db.add(OrderEvent(order_id=order.id, status=status, at=at))
            order.status = status
            order.updated_at = now
            reached.append(status)
    db.commit()
    return reached


def tick() -> int:
    """Advance every active order once. Safe to call from any thread."""
    n = 0
    with SessionLocal() as db:
        orders = db.scalars(select(Order).where(Order.status.notin_(TERMINAL))).all()
        for order in orders:
            try:
                n += len(advance_order(db, order))
            except Exception:  # one bad order must not stop the loop
                db.rollback()
                log.exception("failed to advance order %s", order.id)
    return n


async def run_loop(interval: float = 1.0) -> None:
    while True:
        try:
            await asyncio.to_thread(tick)
        except Exception:
            log.exception("simulator tick failed")
        await asyncio.sleep(interval)
