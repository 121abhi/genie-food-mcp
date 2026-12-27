import pytest

pytestmark = pytest.mark.usefixtures("world")


def search(client, headers, **params):
    r = client.get("/api/restaurants", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def dish_ids(result):
    return {d["dish_id"] for r in result["results"] for d in r["dishes"]}


def test_requires_auth(client):
    assert client.get("/api/restaurants").status_code == 401


def test_allergen_dishes_are_hidden_and_counted(client, make_user):
    h = make_user("veg", ["peanut"])
    res = search(client, h)
    ids = dish_ids(res)
    assert "D0002" not in ids  # peanut
    assert "D0001" in ids
    assert res["hidden_unsafe_count"] >= 3  # peanut dish plus egg and chicken for a veg user


def test_veg_user_never_sees_egg_or_nonveg(client, make_user):
    res = search(client, make_user("veg"))
    for r in res["results"]:
        assert all(d["veg_type"] == "veg" for d in r["dishes"])


def test_eggetarian_sees_egg_but_not_nonveg(client, make_user):
    types = {d["veg_type"] for r in search(client, make_user("eggetarian"))["results"] for d in r["dishes"]}
    assert types == {"veg", "egg"}


def test_jain_sees_only_jain_friendly(client, make_user):
    res = search(client, make_user("jain"))
    assert dish_ids(res) == {"D0005"}


def test_nonveg_sees_everything_open_in_city(client, make_user):
    ids = dish_ids(search(client, make_user("nonveg")))
    assert {"D0001", "D0003", "D0004"} <= ids
    assert "D0007" not in ids  # closed restaurant
    assert "D0008" not in ids  # other city


def test_city_default_and_override(client, make_user):
    h = make_user("veg", city="Bengaluru")
    assert "D0008" not in dish_ids(search(client, h))
    assert dish_ids(search(client, h, city="Mumbai")) == {"D0008"}
    assert dish_ids(search(client, h, city="bombay")) == {"D0008"}


def test_closed_restaurants_hidden_unless_requested(client, make_user):
    h = make_user("veg")
    assert "D0007" not in dish_ids(search(client, h))
    res = search(client, h, include_closed=True)
    assert "D0007" in dish_ids(res)
    closed = [r for r in res["results"] if r["restaurant_id"] == "R002"][0]
    assert closed["is_open"] is False


def test_price_spice_rating_cuisine_and_veg_filters(client, make_user):
    h = make_user("nonveg")
    assert dish_ids(search(client, h, max_price=160)) >= {"D0001", "D0002"}
    assert "D0004" not in dish_ids(search(client, h, max_price=160))
    assert dish_ids(search(client, h, min_spice=5)) == {"D0004"}
    assert "D0004" not in dish_ids(search(client, h, max_spice=3))
    assert search(client, h, min_spice=0)["results"]
    assert search(client, h, max_spice=0)["results"] == []
    res = search(client, h, min_rating=4.4)
    assert {r["restaurant_id"] for r in res["results"]} == {"R001"}
    assert {r["restaurant_id"] for r in search(client, h, cuisine="north")["results"]} == {"R004"}
    assert all(d["veg_type"] == "veg" for r in search(client, h, veg_only=True)["results"] for d in r["dishes"])


def test_text_query_matches_dish_restaurant_and_cuisine(client, make_user):
    h = make_user("veg")
    assert dish_ids(search(client, h, q="dosa")) == {"D0001", "D0002"}
    assert dish_ids(search(client, make_user("veg", ["peanut"]), q="dosa")) == {"D0001"}  # allergic user
    assert dish_ids(search(client, h, q="jain thali")) == {"D0005"}
    assert dish_ids(search(client, h, q="south indian dosa")) == {"D0001", "D0002"}
    assert search(client, h, q="nonexistentword")["results"] == []


def test_eta_filter_uses_prep_plus_distance(client, make_user):
    h = make_user("veg")
    res = search(client, h, max_eta_minutes=30)
    rids = {r["restaurant_id"] for r in res["results"]}
    assert "R001" in rids and "R004" not in rids  # R004 is about 30 km away
    for r in res["results"]:
        for d in r["dishes"]:
            assert d["eta_minutes"] <= 30
            assert d["eta_minutes"] == d["prep_minutes"] + r["travel_minutes"]
    far = search(client, h, q="paneer")["results"][0]
    assert far["restaurant_id"] == "R004" and far["travel_minutes"] > 40


def test_sorting(client, make_user):
    h = make_user("veg")
    by_eta = [r["restaurant_id"] for r in search(client, h, sort="eta")["results"]]
    assert by_eta[-1] == "R004"
    by_rating = [r["rating"] for r in search(client, h, sort="rating")["results"]]
    assert by_rating == sorted(by_rating, reverse=True)
    prices = [min(d["price_inr"] for d in r["dishes"]) for r in search(client, h, sort="price")["results"]]
    assert prices == sorted(prices)


def test_empty_result_explains_why(client, make_user):
    res = search(client, make_user("veg", ["peanut"]), q="peanut chutney")
    assert res["results"] == []
    assert res["hidden_unsafe_count"] == 1
    assert "hidden" in res["note"]


def test_injection_like_dish_name_is_replaced(client, make_user):
    res = search(client, make_user("veg"), q="odd eats")
    d = res["results"][0]["dishes"][0]
    assert d["dish_id"] == "D0010"
    assert d["name"] == "Dish D0010"
    assert "place_order" not in str(res)


def test_menu_hides_unsafe_and_reports_closed(client, make_user):
    h = make_user("veg", ["peanut"])
    m = client.get("/api/restaurants/R001/menu", headers=h).json()
    ids = {d["dish_id"] for d in m["dishes"]}
    assert ids == {"D0001", "D0005", "D0006"}
    assert m["hidden_unsafe_count"] == 3
    assert m["restaurant"]["is_open"] is True

    closed = client.get("/api/restaurants/R002/menu", headers=h).json()
    assert closed["restaurant"]["is_open"] is False
    assert "closed" in closed["note"]


def test_menu_unknown_restaurant(client, make_user):
    r = client.get("/api/restaurants/R999/menu", headers=make_user())
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "RESTAURANT_NOT_FOUND"
