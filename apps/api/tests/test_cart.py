import pytest

pytestmark = pytest.mark.usefixtures("world")


def add(client, h, dish_id, quantity=1, mode="add", replace_cart=False):
    return client.post(
        "/api/cart/items",
        headers=h,
        json={"dish_id": dish_id, "quantity": quantity, "mode": mode, "replace_cart": replace_cart},
    )


def cart(client, h):
    return client.get("/api/cart", headers=h).json()


def test_empty_cart(client, make_user):
    c = cart(client, make_user())
    assert c["items"] == [] and c["subtotal_inr"] == 0 and c["eta_minutes"] is None


def test_add_increment_set_and_remove(client, make_user):
    h = make_user("veg")
    c = add(client, h, "D0001").json()
    assert c["items"][0]["quantity"] == 1 and c["subtotal_inr"] == 150
    c = add(client, h, "D0001").json()
    assert c["items"][0]["quantity"] == 2 and c["subtotal_inr"] == 300
    c = add(client, h, "D0001", quantity=5, mode="set").json()  # "make it five"
    assert c["items"][0]["quantity"] == 5 and c["item_count"] == 5
    c = add(client, h, "D0005").json()
    assert len(c["items"]) == 2
    c = add(client, h, "D0001", quantity=0, mode="set").json()
    assert [i["dish_id"] for i in c["items"]] == ["D0005"]
    c = client.delete("/api/cart/items/D0005", headers=h).json()
    assert c["items"] == [] and c["restaurant_id"] is None


def test_allergen_dish_cannot_be_added(client, make_user):
    h = make_user("veg", ["peanut"])
    r = add(client, h, "D0002")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "ALLERGEN_VIOLATION"
    assert cart(client, h)["items"] == []


def test_alias_allergen_blocks(client, make_user):
    h = make_user("veg", ["groundnut"])
    assert add(client, h, "D0002").json()["error"]["code"] == "ALLERGEN_VIOLATION"


def test_diet_violations(client, make_user):
    veg = make_user("veg")
    assert add(client, veg, "D0003").json()["error"]["code"] == "DIET_VIOLATION"
    assert add(client, veg, "D0004").json()["error"]["code"] == "DIET_VIOLATION"
    egg = make_user("eggetarian")
    assert add(client, egg, "D0003").status_code == 200
    assert add(client, egg, "D0004").json()["error"]["code"] == "DIET_VIOLATION"
    jain = make_user("jain")
    assert add(client, jain, "D0001").json()["error"]["code"] == "DIET_VIOLATION"  # veg but not jain friendly
    assert add(client, jain, "D0005").status_code == 200


def test_closed_restaurant_rejected(client, make_user):
    r = add(client, make_user("veg"), "D0007")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "RESTAURANT_CLOSED"


def test_restaurant_mismatch_then_replace(client, make_user):
    h = make_user("veg")
    add(client, h, "D0001")
    r = add(client, h, "D0009")  # different restaurant
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "CART_RESTAURANT_MISMATCH"
    assert err["details"]["current_restaurant_id"] == "R001"
    assert [i["dish_id"] for i in cart(client, h)["items"]] == ["D0001"]  # untouched

    c = add(client, h, "D0009", replace_cart=True).json()
    assert [i["dish_id"] for i in c["items"]] == ["D0009"]
    assert c["restaurant_id"] == "R004"


def test_unknown_dish_and_bad_quantities(client, make_user):
    h = make_user("veg")
    r = add(client, h, "D9999")
    assert r.status_code == 404 and r.json()["error"]["code"] == "DISH_NOT_FOUND"
    assert add(client, h, "D0001", quantity=0, mode="add").json()["error"]["code"] == "INVALID_QUANTITY"
    assert add(client, h, "D0001", quantity=21, mode="set").json()["error"]["code"] == "QUANTITY_LIMIT"
    add(client, h, "D0001", quantity=20, mode="set")
    assert add(client, h, "D0001").json()["error"]["code"] == "QUANTITY_LIMIT"
    assert client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "mode": "bogus"}).status_code == 422


def test_totals_eta_and_warnings(client, make_user):
    h = make_user("veg", budget=500)
    c = add(client, h, "D0006", quantity=2).json()  # 2 x 1200 = 2400
    assert c["subtotal_inr"] == 2400
    assert c["eta_minutes"] >= 25 + 5  # max prep plus handoff at least
    text = " ".join(c["warnings"])
    assert "default budget of ₹500" in text
    assert "above ₹2000" in text


def test_cart_warns_when_profile_makes_item_unsafe(client, make_user):
    h = make_user("veg")
    add(client, h, "D0005")
    assert cart(client, h)["warnings"] == []
    client.put("/api/me", headers=h, json={"allergens": ["dairy"]})
    warnings = cart(client, h)["warnings"]
    assert any("dairy" in w for w in warnings)


def test_removal_always_allowed_even_if_item_now_unsafe(client, make_user):
    h = make_user("veg")
    add(client, h, "D0005")
    client.put("/api/me", headers=h, json={"allergens": ["dairy"]})
    c = client.delete("/api/cart/items/D0005", headers=h)
    assert c.status_code == 200 and c.json()["items"] == []


def test_carts_are_per_user(client, make_user):
    a, b = make_user("veg"), make_user("veg")
    add(client, a, "D0001")
    assert cart(client, a)["item_count"] == 1
    assert cart(client, b)["item_count"] == 0
