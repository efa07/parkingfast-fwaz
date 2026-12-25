from fastapi.testclient import TestClient


def login(client: TestClient, email: str = "admin@parking.com") -> str:
    response = client.post("/api/auth/login", json={"email": email, "password": "password"})
    assert response.status_code == 200, response.text
    token = response.json()["csrf_token"]
    client.headers["X-CSRF-Token"] = token
    return token


def test_health(client: TestClient) -> None:
    assert client.get("/up").json()["status"] == "ok"


def test_guest_cannot_open_kiosk(client: TestClient) -> None:
    assert client.get("/api/kiosk").status_code == 401


def test_inactive_user_cannot_login(client: TestClient, db) -> None:
    from app.models import User

    user = db.query(User).filter(User.email == "operator1@parking.com").one()
    user.is_active = False
    db.commit()
    response = client.post("/api/auth/login", json={"email": "operator1@parking.com", "password": "password"})
    assert response.status_code == 422


def test_admin_login_and_dashboard(client: TestClient) -> None:
    login(client)
    me = client.get("/api/auth/me")
    assert me.json()["user"]["email"] == "admin@parking.com"
    dashboard = client.get("/api/admin/dashboard")
    assert dashboard.status_code == 200
    assert "parked" in dashboard.json()["stats"]


def test_manual_entry_start_exit_and_cash(client: TestClient) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "aa 3 12345", "passage_id": "21"})
    assert entry.status_code == 200, entry.text
    session_id = entry.json()["session"]["id"]
    assert entry.json()["session"]["plate_number"] == "AA312345"

    duplicate = client.post("/api/admin/entry", json={"plate_number": "AA312345", "passage_id": "21"})
    assert duplicate.status_code == 422

    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    assert started.status_code == 200, started.text
    assert started.json()["session"]["status"] == "pending_payment"
    assert started.json()["session"]["amount_cents"] >= 8000

    paid = client.post(f"/api/admin/parking-sessions/{session_id}/collect-cash", json={"cash_note": "booth"})
    assert paid.status_code == 200, paid.text
    assert paid.json()["session"]["status"] == "paid"

    retried = client.post(f"/api/admin/parking-sessions/{session_id}/retry-gate")
    assert retried.status_code == 200, retried.text
    assert retried.json()["session"]["status"] == "gate_opened"


def test_operator_cannot_manage_users(client: TestClient) -> None:
    login(client, "operator1@parking.com")
    assert client.get("/api/admin/users").status_code == 403


def test_subscription_exit_is_zero(client: TestClient) -> None:
    login(client)
    created = client.post(
        "/api/admin/subscriptions",
        json={"plate_number": "AA467890", "subscription_plan_id": 1, "holder_name": "Marta", "starts_at": "2026-12-24", "ends_at": "2027-01-23"},
    )
    assert created.status_code == 200, created.text
    entry = client.post("/api/admin/entry", json={"plate_number": "AA467890", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    assert started.status_code == 200, started.text
    assert started.json()["session"]["amount_cents"] == 0
    assert started.json()["session"]["status"] == "paid"


def test_public_pay_page(client: TestClient) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "OR124680", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    token = entry.json()["session"]["public_token"]
    client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    client.post("/api/auth/logout")
    pay = client.get(f"/pay/{token}")
    assert pay.status_code == 200
    assert pay.json()["session"]["status"] == "pending_payment"
