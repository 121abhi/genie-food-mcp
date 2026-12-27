def bearer(token):
    return {"Authorization": f"Bearer {token}"}


SIGNUP = {
    "email": "Asha@Example.com",
    "password": "correct-horse-1",
    "name": "Asha",
    "diet": "jain",
    "allergens": ["Peanut"],
    "city": "Mumbai",
    "default_budget_inr": 400,
}


def test_signup_login_profile_flow(client):
    r = client.post("/api/auth/signup", json=SIGNUP)
    assert r.status_code == 201
    token = r.json()["token"]
    assert r.json()["user"]["email"] == "asha@example.com"
    assert "password" not in r.text

    me = client.get("/api/me", headers=bearer(token)).json()
    assert me["diet"] == "jain" and me["allergens"] == ["peanut"]

    r = client.post("/api/auth/login", json={"email": "ASHA@example.com", "password": "correct-horse-1"})
    assert r.status_code == 200
    assert client.get("/api/me", headers=bearer(r.json()["token"])).status_code == 200


def test_duplicate_email_and_wrong_password(client):
    client.post("/api/auth/signup", json=SIGNUP)
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 409
    r = client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": "nope-nope-nope"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "INVALID_CREDENTIALS"
    r = client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "whatever123"})
    assert r.status_code == 401


def test_weak_password_and_bad_email_rejected(client):
    assert client.post("/api/auth/signup", json={**SIGNUP, "password": "short"}).status_code == 422
    assert client.post("/api/auth/signup", json={**SIGNUP, "email": "not-an-email"}).status_code == 422


def test_update_profile(client):
    token = client.post("/api/auth/signup", json=SIGNUP).json()["token"]
    r = client.put(
        "/api/me",
        headers=bearer(token),
        json={"diet": "nonveg", "allergens": ["Shellfish", "soy"], "city": "Pune", "default_budget_inr": 800},
    )
    assert r.status_code == 200
    u = r.json()
    assert u["diet"] == "nonveg" and u["allergens"] == ["shellfish", "soy"]
    assert u["city"] == "Pune" and u["default_budget_inr"] == 800
    assert u["address_lat"] is not None


def test_users_cannot_see_each_other(client):
    a = client.post("/api/auth/signup", json=SIGNUP).json()
    b = client.post("/api/auth/signup", json={**SIGNUP, "email": "b@example.com"}).json()
    assert client.get("/api/me", headers=bearer(a["token"])).json()["id"] == a["user"]["id"]
    assert client.get("/api/me", headers=bearer(b["token"])).json()["id"] == b["user"]["id"]
    assert a["user"]["id"] != b["user"]["id"]
