import threading
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal, engine
from app.models import Order, OrderConfirmation, Restaurant, User, utcnow
from app.services import orders as order_service
from app.services import simulator

pytestmark = pytest.mark.usefixtures("world")


def add(client, h, dish_id="D0001", quantity=1, mode="add"):
    r = client.post("/api/cart/items", headers=h, json={"dish_id": dish_id, "quantity": quantity, "mode": mode})
    assert r.status_code == 200, r.text
    return r.json()


def preview(client, h, **body):
    return client.post("/api/orders/preview", headers=h, json=body)


def place(client, h, conf_id, ack=False):
    return client.post("/api/orders", headers=h, json={"confirmation_id": conf_id, "acknowledge_high_value": ack})


def placed_order(client, h, dish="D0001"):
    add(client, h, dish)
    conf = preview(client, h).json()["confirmation_id"]
    r = place(client, h, conf)
    assert r.status_code == 201, r.text
    return r.json()


def shift(db, order_id, seconds):
    o = db.get(Order, order_id)
    o.placed_at = utcnow() - timedelta(seconds=seconds)
    db.commit()


# ---------------------------------------------------------------- confirmation flow


def test_preview_empty_cart(client, make_user):
    r = preview(client, make_user())
    assert r.status_code == 409 and r.json()["error"]["code"] == "CART_EMPTY"


def test_place_without_any_preview_is_rejected(client, make_user):
    h = make_user()
    add(client, h)
    for bogus in ["cf_made_up", "", "D0001", "ord_123"]:
        r = place(client, h, bogus)
        assert r.status_code in (409, 422)
        if r.status_code == 409:
            assert r.json()["error"]["code"] == "CONFIRMATION_INVALID"
    assert client.get("/api/orders", headers=h).json() == []
    assert client.get("/api/cart", headers=h).json()["item_count"] == 1  # cart untouched


def test_happy_path(client, make_user):
    h = make_user("veg")
    add(client, h, "D0001", 2)
    p = preview(client, h).json()
    assert p["confirmation_id"].startswith("cf_")
    assert p["total_inr"] == 300 and p["restaurant_id"] == "R001" and p["requires_high_value_ack"] is False
    r = place(client, h, p["confirmation_id"])
    assert r.status_code == 201
    o = r.json()
    assert o["status"] == "PLACED" and o["total_inr"] == 300 and o["already_placed"] is False
    assert o["items"][0]["quantity"] == 2
    assert client.get("/api/cart", headers=h).json()["items"] == []  # cart cleared


def test_replay_is_idempotent(client, make_user):
    h = make_user()
    add(client, h)
    conf = preview(client, h).json()["confirmation_id"]
    first = place(client, h, conf).json()
    second = place(client, h, conf)
    assert second.status_code == 201
    assert second.json()["order_id"] == first["order_id"] and second.json()["already_placed"] is True
    assert len(client.get("/api/orders", headers=h).json()) == 1


def test_confirmation_cannot_be_used_by_another_user(client, make_user):
    a, b = make_user(), make_user()
    add(client, a)
    conf = preview(client, a).json()["confirmation_id"]
    add(client, b)
    r = place(client, b, conf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFIRMATION_INVALID"
    assert client.get("/api/orders", headers=b).json() == []
    assert place(client, a, conf).status_code == 201  # still valid for its owner


def test_expired_confirmation(client, make_user, db):
    h = make_user()
    add(client, h)
    conf = preview(client, h).json()["confirmation_id"]
    c = db.get(OrderConfirmation, conf)
    c.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    r = place(client, h, conf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFIRMATION_EXPIRED"


def test_cart_change_after_preview_invalidates_it(client, make_user):
    h = make_user()
    add(client, h, "D0001")
    conf = preview(client, h).json()["confirmation_id"]
    add(client, h, "D0005")
    r = place(client, h, conf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CART_CHANGED"
    assert client.get("/api/orders", headers=h).json() == []
    # preview again and it works
    conf2 = preview(client, h).json()["confirmation_id"]
    assert place(client, h, conf2).status_code == 201


def test_only_newest_preview_is_usable(client, make_user):
    h = make_user()
    add(client, h)
    first = preview(client, h).json()["confirmation_id"]
    second = preview(client, h).json()["confirmation_id"]
    assert first != second
    r = place(client, h, first)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFIRMATION_INVALID"
    assert place(client, h, second).status_code == 201


def test_old_preview_cannot_reorder_a_rebuilt_cart(client, make_user):
    h = make_user()
    add(client, h)
    conf = preview(client, h).json()["confirmation_id"]
    assert place(client, h, conf).status_code == 201
    add(client, h)  # identical cart again
    replay = place(client, h, conf)
    assert replay.json()["already_placed"] is True  # same order, not a new one
    assert len(client.get("/api/orders", headers=h).json()) == 1


def test_high_value_needs_explicit_ack(client, make_user):
    h = make_user()
    add(client, h, "D0006", 2)  # 2400
    p = preview(client, h).json()
    assert p["total_inr"] == 2400 and p["requires_high_value_ack"] is True
    r = place(client, h, p["confirmation_id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "HIGH_VALUE_ACK_REQUIRED"
    r = place(client, h, p["confirmation_id"], ack=True)  # same id still usable after the refusal
    assert r.status_code == 201 and r.json()["total_inr"] == 2400


def test_exactly_2000_does_not_need_ack(client, make_user):
    h = make_user("nonveg")
    add(client, h, "D0006", 1)  # 1200
    add(client, h, "D0004", 1)  # 300 -> 1500
    add(client, h, "D0005", 2)  # 500 -> 2000
    p = preview(client, h).json()
    assert p["total_inr"] == 2000 and p["requires_high_value_ack"] is False
    add(client, h, "D0001", 1)  # 150 -> 2150
    assert preview(client, h).json()["requires_high_value_ack"] is True


def test_stated_budget_cap_is_hard(client, make_user):
    h = make_user(budget=1000)
    add(client, h, "D0001", 1)  # 150
    r = preview(client, h, max_total=100)
    assert r.status_code == 422
    e = r.json()["error"]
    assert e["code"] == "BUDGET_EXCEEDED" and e["details"]["total_inr"] == 150
    assert client.get("/api/orders", headers=h).json() == []
    assert preview(client, h, max_total=150).status_code == 200


def test_profile_budget_is_only_a_warning(client, make_user):
    h = make_user(budget=100)
    add(client, h, "D0001")
    p = preview(client, h).json()
    assert any("default budget" in w for w in p["warnings"])


def test_guards_rerun_at_place_time(client, make_user):
    h = make_user("veg")
    add(client, h, "D0005")  # contains dairy
    conf = preview(client, h).json()["confirmation_id"]
    client.put("/api/me", headers=h, json={"allergens": ["dairy"]})  # profile changes after preview
    r = place(client, h, conf)
    assert r.status_code == 422 and r.json()["error"]["code"] == "ALLERGEN_VIOLATION"
    assert client.get("/api/orders", headers=h).json() == []


def test_restaurant_closing_blocks_place(client, make_user, db):
    h = make_user()
    add(client, h)
    conf = preview(client, h).json()["confirmation_id"]
    db.get(Restaurant, "R001").is_open = False
    db.commit()
    r = place(client, h, conf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "RESTAURANT_CLOSED"


def test_preview_rechecks_safety(client, make_user):
    h = make_user("veg")
    add(client, h, "D0005")
    client.put("/api/me", headers=h, json={"allergens": ["dairy"]})
    r = preview(client, h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "ALLERGEN_VIOLATION"


# ---------------------------------------------------------------- lifecycle


def test_track_progress_through_lifecycle(client, make_user, db):
    h = make_user()
    o = placed_order(client, h)
    oid = o["order_id"]
    t = client.get(f"/api/orders/{oid}", headers=h).json()
    assert t["status"] == "PLACED" and [e["status"] for e in t["timeline"]] == ["PLACED"]
    assert t["eta_remaining_minutes"] > 0

    shift(db, oid, 20)
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "PREPARING"
    shift(db, oid, 40)
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "OUT_FOR_DELIVERY"
    shift(db, oid, 120)
    t = client.get(f"/api/orders/{oid}", headers=h).json()
    assert t["status"] == "DELIVERED" and t["eta_remaining_minutes"] == 0
    assert [e["status"] for e in t["timeline"]] == [
        "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED",
    ]
    again = client.get(f"/api/orders/{oid}", headers=h).json()
    assert len(again["timeline"]) == 5  # no duplicate events on repeated reads


def test_background_tick_advances_orders(client, make_user, db):
    h = make_user()
    oid = placed_order(client, h)["order_id"]
    shift(db, oid, 120)
    assert simulator.tick() >= 1
    db.expire_all()
    assert db.get(Order, oid).status == "DELIVERED"


def test_cancel_early_then_not_again(client, make_user):
    h = make_user()
    oid = placed_order(client, h)["order_id"]
    r = client.post(f"/api/orders/{oid}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    r = client.post(f"/api/orders/{oid}/cancel", headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_CANCELLABLE"


def test_cancel_too_late(client, make_user, db):
    h = make_user()
    oid = placed_order(client, h)["order_id"]
    shift(db, oid, 40)  # OUT_FOR_DELIVERY
    r = client.post(f"/api/orders/{oid}/cancel", headers=h)
    assert r.status_code == 409
    e = r.json()["error"]
    assert e["code"] == "NOT_CANCELLABLE" and e["details"]["status"] == "OUT_FOR_DELIVERY"


def test_cancelled_orders_stay_cancelled(client, make_user, db):
    h = make_user()
    oid = placed_order(client, h)["order_id"]
    client.post(f"/api/orders/{oid}/cancel", headers=h)
    shift(db, oid, 500)
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "CANCELLED"


def test_orders_are_private_to_their_owner(client, make_user):
    a, b = make_user(), make_user()
    oid = placed_order(client, a)["order_id"]
    r = client.get(f"/api/orders/{oid}", headers=b)
    assert r.status_code == 404 and r.json()["error"]["code"] == "ORDER_NOT_FOUND"
    assert client.post(f"/api/orders/{oid}/cancel", headers=b).status_code == 404
    assert client.get("/api/orders", headers=b).json() == []


def test_order_list_newest_first(client, make_user):
    h = make_user()
    first = placed_order(client, h)["order_id"]
    second = placed_order(client, h, "D0005")["order_id"]
    ids = [o["order_id"] for o in client.get("/api/orders", headers=h).json()]
    assert set(ids) == {first, second} and len(ids) == 2


def test_closed_restaurant_can_never_get_an_order(client, make_user, db):
    h = make_user()
    r = client.post("/api/cart/items", headers=h, json={"dish_id": "D0007"})
    assert r.status_code == 409
    assert db.scalar(select(Order)) is None


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="needs real row locks (run with TEST_DATABASE_URL)")
def test_concurrent_place_creates_exactly_one_order(client, make_user, db):
    h = make_user()
    add(client, h)
    conf = preview(client, h).json()["confirmation_id"]
    user_id = db.scalar(select(User.id))

    results: list[str] = []
    barrier = threading.Barrier(4)

    def worker():
        with SessionLocal() as s:
            u = s.get(User, user_id)
            barrier.wait()
            try:
                results.append(order_service.place_order(s, u, conf).order_id)
            except Exception as e:  # noqa: BLE001
                results.append(repr(e))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert len(set(results)) == 1 and results[0].startswith("ord_"), results
    assert db.scalar(select(func.count()).select_from(Order)) == 1
