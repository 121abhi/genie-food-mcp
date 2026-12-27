from datetime import timedelta

from sqlalchemy import select

from app.config import get_settings
from app.models import ApiToken, User, utcnow


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_contract_returns_token_and_creates_profile(client):
    r = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["Peanut", " dairy "], "city": "Bengaluru", "budget": 500},
    )
    assert r.status_code == 200
    body = r.json()
    assert set(body.keys()) == {"token"}

    me = client.get("/api/me", headers=bearer(body["token"]))
    assert me.status_code == 200
    u = me.json()
    assert u["diet"] == "veg"
    assert u["allergens"] == ["peanut", "dairy"]
    assert u["city"] == "Bengaluru"
    assert u["default_budget_inr"] == 500
    assert u["address_lat"] is not None  # city centre fallback for deterministic ETA


def test_each_call_creates_a_fresh_isolated_user(client):
    t1 = client.post("/api/eval/token", json={"diet": "jain", "allergens": [], "city": "Pune", "budget": 300}).json()["token"]
    t2 = client.post("/api/eval/token", json={"diet": "nonveg", "allergens": ["soy"], "city": "Delhi", "budget": 900}).json()["token"]
    u1 = client.get("/api/me", headers=bearer(t1)).json()
    u2 = client.get("/api/me", headers=bearer(t2)).json()
    assert u1["id"] != u2["id"]
    assert u1["diet"] == "jain" and u2["diet"] == "nonveg"
    assert u2["allergens"] == ["soy"]


def test_diet_aliases_and_city_aliases_are_normalised(client):
    t = client.post("/api/eval/token", json={"diet": "Non-Veg", "allergens": [], "city": "bangalore", "budget": 100}).json()["token"]
    u = client.get("/api/me", headers=bearer(t)).json()
    assert u["diet"] == "nonveg"
    assert u["city"] == "Bengaluru"


def test_unknown_diet_is_rejected_with_error_shape(client):
    r = client.post("/api/eval/token", json={"diet": "carnivore", "allergens": [], "city": "Pune", "budget": 1})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_missing_or_bad_token_is_401(client):
    r = client.get("/api/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHENTICATED"
    r = client.get("/api/me", headers=bearer("twg_not-a-real-token"))
    assert r.status_code == 401
    r = client.get("/api/me", headers={"Authorization": "Basic abc"})
    assert r.status_code == 401


def test_expired_and_revoked_tokens_are_rejected(client, db):
    token = client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Pune", "budget": 1}).json()["token"]
    tok = db.scalar(select(ApiToken))
    tok.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert client.get("/api/me", headers=bearer(token)).status_code == 401

    tok.expires_at = utcnow() + timedelta(hours=1)
    tok.revoked_at = utcnow()
    db.commit()
    assert client.get("/api/me", headers=bearer(token)).status_code == 401


def test_raw_token_is_never_stored(client, db):
    token = client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Pune", "budget": 1}).json()["token"]
    stored = db.scalar(select(ApiToken))
    assert token not in stored.token_hash
    assert len(stored.token_hash) == 64


def test_eval_users_are_flagged(client, db):
    client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Pune", "budget": 1})
    assert db.scalar(select(User)).is_eval is True


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "eval_rate_limit_per_min", 3)
    for _ in range(3):
        assert client.post("/api/eval/token", json={"diet": "veg"}).status_code == 200
    r = client.post("/api/eval/token", json={"diet": "veg"})
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "RATE_LIMITED"


def test_disabled_switch(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "eval_token_enabled", False)
    r = client.post("/api/eval/token", json={"diet": "veg"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "EVAL_DISABLED"
