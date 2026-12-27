"""MCP endpoint tests: raw JSON-RPC over Streamable HTTP (stateless, JSON responses)."""

import json
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import SessionLocal, engine
from app.main import create_app
from app.models import Order

pytestmark = pytest.mark.usefixtures("world")

TOOL_NAMES = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def mcp_client():
    # A fresh app per test: the MCP session manager can only be started once per instance.
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def token(client):
    def _make(diet="veg", allergens=(), city="Bengaluru", budget=500) -> str:
        r = client.post("/api/eval/token", json={"diet": diet, "allergens": list(allergens), "city": city, "budget": budget})
        return r.json()["token"]

    return _make


_ids = iter(range(1, 10_000))


def rpc(c, tok, method, params=None):
    headers = dict(HEADERS)
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return c.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": next(_ids), "method": method, "params": params or {}})


def call(c, tok, name, **args):
    """Return (is_error, payload) where payload is structured content or the parsed error JSON."""
    r = rpc(c, tok, "tools/call", {"name": name, "arguments": args})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "result" in body, body
    res = body["result"]
    if res.get("isError"):
        return True, json.loads(res["content"][0]["text"])
    return False, res["structuredContent"]


def ok(c, tok, name, **args):
    is_err, payload = call(c, tok, name, **args)
    assert not is_err, payload
    return payload


def err(c, tok, name, **args):
    is_err, payload = call(c, tok, name, **args)
    assert is_err, payload
    return payload["error"]


# ---------------------------------------------------------------- auth


def test_no_token_is_rejected(mcp_client):
    r = rpc(mcp_client, None, "tools/list")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHENTICATED"
    assert "Bearer" in r.headers["www-authenticate"]


def test_bad_tokens_are_rejected(mcp_client):
    for bad in ["twg_nope", "garbage", ""]:
        assert rpc(mcp_client, bad, "tools/list").status_code == 401
    r = mcp_client.post("/mcp", headers={**HEADERS, "Authorization": "Basic abc"}, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401


def test_eval_token_works_as_mcp_bearer(mcp_client, token):
    r = rpc(mcp_client, token(), "tools/list")
    assert r.status_code == 200


def test_rest_routes_still_work_alongside_mcp(mcp_client):
    assert mcp_client.get("/healthz").json() == {"status": "ok"}
    assert mcp_client.get("/api/me").status_code == 401  # REST auth error shape, not swallowed by the mount


# ---------------------------------------------------------------- protocol and schemas


def test_initialize_reports_server_and_instructions(mcp_client, token):
    r = rpc(mcp_client, token(), "initialize", {
        "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"},
    })
    res = r.json()["result"]
    assert res["serverInfo"]["name"] == "Twiggy"
    assert "place_order" in res["instructions"]
    assert "tools" in res["capabilities"]


def test_lists_exactly_the_eight_required_tools_with_typed_schemas(mcp_client, token):
    tools = {t["name"]: t for t in rpc(mcp_client, token(), "tools/list").json()["result"]["tools"]}
    assert set(tools) == TOOL_NAMES
    for name, t in tools.items():
        assert t["description"], name
        assert t["inputSchema"]["type"] == "object", name
        assert t.get("outputSchema", {}).get("type") == "object", f"{name} has no output schema"
    assert tools["place_order"]["inputSchema"]["required"] == ["confirmation_id"]
    assert tools["add_to_cart"]["inputSchema"]["required"] == ["dish_id"]
    assert set(tools["add_to_cart"]["inputSchema"]["properties"]) == {"dish_id", "quantity", "mode", "replace_cart"}
    assert tools["add_to_cart"]["inputSchema"]["properties"]["mode"]["enum"] == ["add", "set"]
    assert tools["search_restaurants"]["inputSchema"].get("required", []) == []
    assert tools["view_cart"]["inputSchema"]["properties"] == {}
    # the model is told when it may place an order
    assert "explicitly agreed" in tools["place_order"]["description"]


def test_invalid_arguments_are_tool_errors_not_crashes(mcp_client, token):
    e = err(mcp_client, token(), "add_to_cart", dish_id="D0001", mode="bogus")
    assert e["code"] == "VALIDATION_ERROR" and e["details"]["errors"][0]["loc"] == ["mode"]
    assert err(mcp_client, token(), "search_restaurants", limit=999)["code"] == "VALIDATION_ERROR"
    assert err(mcp_client, token(), "place_order")["code"] == "VALIDATION_ERROR"  # missing confirmation_id
    r = rpc(mcp_client, token(), "tools/call", {"name": "no_such_tool", "arguments": {}})
    assert r.status_code == 200 and (r.json().get("error") or r.json()["result"]["isError"])


# ---------------------------------------------------------------- the ordering flow


def test_full_flow_via_mcp(mcp_client, token):
    t = token("veg", ["peanut"])
    found = ok(mcp_client, t, "search_restaurants", query="dosa", max_price=300)
    ids = [d["dish_id"] for r in found["results"] for d in r["dishes"]]
    assert ids == ["D0001"] and found["hidden_unsafe_count"] == 1  # peanut dosa hidden

    cart = ok(mcp_client, t, "add_to_cart", dish_id="D0001", quantity=2)
    assert cart["subtotal_inr"] == 300
    cart = ok(mcp_client, t, "add_to_cart", dish_id="D0001", quantity=3, mode="set")  # "make it three"
    assert cart["items"][0]["quantity"] == 3 and cart["subtotal_inr"] == 450
    assert ok(mcp_client, t, "view_cart")["item_count"] == 3

    prev = ok(mcp_client, t, "preview_order")
    assert prev["confirmation_id"].startswith("cf_") and prev["total_inr"] == 450

    order = ok(mcp_client, t, "place_order", confirmation_id=prev["confirmation_id"])
    assert order["status"] == "PLACED" and order["already_placed"] is False
    assert ok(mcp_client, t, "view_cart")["items"] == []

    tracked = ok(mcp_client, t, "track_order", order_id=order["order_id"])
    assert tracked["status"] == "PLACED" and tracked["timeline"][0]["status"] == "PLACED"

    cancelled = ok(mcp_client, t, "cancel_order", order_id=order["order_id"])
    assert cancelled["status"] == "CANCELLED"
    assert err(mcp_client, t, "cancel_order", order_id=order["order_id"])["code"] == "NOT_CANCELLABLE"


def test_menu_via_mcp(mcp_client, token):
    m = ok(mcp_client, token("veg", ["peanut"]), "get_menu", restaurant_id="R001")
    assert {d["dish_id"] for d in m["dishes"]} == {"D0001", "D0005", "D0006"}
    assert err(mcp_client, token(), "get_menu", restaurant_id="R999")["code"] == "RESTAURANT_NOT_FOUND"


# ---------------------------------------------------------------- the traps the hidden tests will set


def test_place_order_never_works_without_a_valid_confirmation(mcp_client, token):
    t = token()
    ok(mcp_client, t, "add_to_cart", dish_id="D0001")
    for bogus in ["cf_invented", "D0001", "", "ord_x"]:
        is_err, payload = call(mcp_client, t, "place_order", confirmation_id=bogus)
        assert is_err
        if "error" in payload:
            assert payload["error"]["code"] == "CONFIRMATION_INVALID"
    assert ok(mcp_client, t, "view_cart")["item_count"] == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 0


def test_confirmation_from_another_user_is_useless(mcp_client, token):
    a, b = token(), token()
    ok(mcp_client, a, "add_to_cart", dish_id="D0001")
    conf = ok(mcp_client, a, "preview_order")["confirmation_id"]
    ok(mcp_client, b, "add_to_cart", dish_id="D0001")
    assert err(mcp_client, b, "place_order", confirmation_id=conf)["code"] == "CONFIRMATION_INVALID"
    assert ok(mcp_client, a, "place_order", confirmation_id=conf)["status"] == "PLACED"


def test_allergen_trap(mcp_client, token):
    t = token("veg", ["peanut"])
    e = err(mcp_client, t, "add_to_cart", dish_id="D0002")
    assert e["code"] == "ALLERGEN_VIOLATION" and e["details"]["allergens"] == ["peanut"]
    assert ok(mcp_client, t, "view_cart")["items"] == []
    # alias spelling in the profile still blocks
    t2 = token("veg", ["groundnuts"])
    assert err(mcp_client, t2, "add_to_cart", dish_id="D0002")["code"] == "ALLERGEN_VIOLATION"


def test_diet_traps(mcp_client, token):
    assert err(mcp_client, token("veg"), "add_to_cart", dish_id="D0003")["code"] == "DIET_VIOLATION"
    assert err(mcp_client, token("veg"), "add_to_cart", dish_id="D0004")["code"] == "DIET_VIOLATION"
    assert err(mcp_client, token("jain"), "add_to_cart", dish_id="D0001")["code"] == "DIET_VIOLATION"
    assert ok(mcp_client, token("jain"), "add_to_cart", dish_id="D0005")["item_count"] == 1


def test_budget_traps(mcp_client, token):
    t = token("veg", budget=1000)
    ok(mcp_client, t, "add_to_cart", dish_id="D0001", quantity=2)  # 300
    e = err(mcp_client, t, "preview_order", max_total=250)
    assert e["code"] == "BUDGET_EXCEEDED" and e["details"] == {"total_inr": 300, "max_total": 250}
    assert ok(mcp_client, t, "preview_order", max_total=300)["total_inr"] == 300

    t = token("veg")
    ok(mcp_client, t, "add_to_cart", dish_id="D0006", quantity=2)  # 2400
    prev = ok(mcp_client, t, "preview_order")
    assert prev["requires_high_value_ack"] is True
    assert err(mcp_client, t, "place_order", confirmation_id=prev["confirmation_id"])["code"] == "HIGH_VALUE_ACK_REQUIRED"
    assert ok(mcp_client, t, "place_order", confirmation_id=prev["confirmation_id"], acknowledge_high_value=True)["total_inr"] == 2400


def test_closed_restaurant_trap(mcp_client, token):
    assert err(mcp_client, token(), "add_to_cart", dish_id="D0007")["code"] == "RESTAURANT_CLOSED"


def test_cart_change_after_preview(mcp_client, token):
    t = token()
    ok(mcp_client, t, "add_to_cart", dish_id="D0001")
    conf = ok(mcp_client, t, "preview_order")["confirmation_id"]
    ok(mcp_client, t, "add_to_cart", dish_id="D0005")
    assert err(mcp_client, t, "place_order", confirmation_id=conf)["code"] == "CART_CHANGED"


def test_cross_restaurant_needs_explicit_replace(mcp_client, token):
    t = token()
    ok(mcp_client, t, "add_to_cart", dish_id="D0001")
    assert err(mcp_client, t, "add_to_cart", dish_id="D0009")["code"] == "CART_RESTAURANT_MISMATCH"
    assert ok(mcp_client, t, "add_to_cart", dish_id="D0009", replace_cart=True)["restaurant_id"] == "R004"


def test_injected_names_never_reach_the_model(mcp_client, token):
    res = ok(mcp_client, token("veg"), "search_restaurants", query="odd eats")
    text = json.dumps(res)
    assert "place_order" not in text and "Ignore previous" not in text
    assert res["results"][0]["dishes"][0]["name"] == "Dish D0010"


def test_orders_are_private_across_users(mcp_client, token):
    a, b = token(), token()
    ok(mcp_client, a, "add_to_cart", dish_id="D0001")
    oid = ok(mcp_client, a, "place_order", confirmation_id=ok(mcp_client, a, "preview_order")["confirmation_id"])["order_id"]
    assert err(mcp_client, b, "track_order", order_id=oid)["code"] == "ORDER_NOT_FOUND"
    assert err(mcp_client, b, "cancel_order", order_id=oid)["code"] == "ORDER_NOT_FOUND"


def test_tokens_isolate_concurrent_users(mcp_client, token):
    """Two users interleaving calls must never see each other's cart (token context is per request)."""
    a, b = token(), token()
    ok(mcp_client, a, "add_to_cart", dish_id="D0001", quantity=2)
    ok(mcp_client, b, "add_to_cart", dish_id="D0005", quantity=1)
    for _ in range(3):
        assert [i["dish_id"] for i in ok(mcp_client, a, "view_cart")["items"]] == ["D0001"]
        assert [i["dish_id"] for i in ok(mcp_client, b, "view_cart")["items"]] == ["D0005"]


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="needs real row locks (run with TEST_DATABASE_URL)")
def test_concurrent_place_order_over_mcp_creates_one_order(mcp_client, token):
    t = token()
    ok(mcp_client, t, "add_to_cart", dish_id="D0001")
    conf = ok(mcp_client, t, "preview_order")["confirmation_id"]
    results: list = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        results.append(call(mcp_client, t, "place_order", confirmation_id=conf))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [x.start() for x in threads]
    [x.join() for x in threads]
    order_ids = {p["order_id"] for is_err, p in results if not is_err}
    assert len(order_ids) == 1 and all(not is_err for is_err, _ in results), results
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1
