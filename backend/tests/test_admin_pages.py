from fastapi.testclient import TestClient

from tests.test_auth_and_ops import login


def test_rates_can_be_updated(client: TestClient) -> None:
    login(client)
    current = client.get("/api/admin/rates")
    assert current.status_code == 200
    updated = client.post("/api/admin/rates", json={"hourly_rate_cents": 4500, "minimum_cents": 9000})
    assert updated.status_code == 200, updated.text
    assert updated.json()["rate"]["hourly_rate_cents"] == 4500


def test_subscription_issue_and_cancel(client: TestClient) -> None:
    login(client)
    created = client.post(
        "/api/admin/subscriptions",
        json={"plate_number": "AA998877", "subscription_plan_id": 1, "holder_name": "Marta", "starts_at": "2026-12-24", "ends_at": "2027-01-23"},
    )
    assert created.status_code == 200, created.text
    listed = client.get("/api/admin/subscriptions")
    subscription_id = listed.json()["subscriptions"][0]["id"]
    cancelled = client.post(f"/api/admin/subscriptions/{subscription_id}/cancel")
    assert cancelled.status_code == 200


def test_roles_index_includes_permission_modules(client: TestClient) -> None:
    login(client)
    response = client.get("/api/admin/roles")
    assert response.status_code == 200
    assert response.json()["modules"]
    users = client.get("/api/admin/users")
    assert "manager" in users.json()["roles"]


def test_forgot_password_accepts_known_email(client: TestClient) -> None:
    response = client.post("/api/auth/forgot-password", json={"email": "admin@parking.com"})
    assert response.status_code == 200
    assert "reset" in response.json()["status"].lower()


def test_user_and_operator_can_be_updated(client: TestClient) -> None:
    login(client)
    users = client.get("/api/admin/users").json()["users"]
    manager = next(item for item in users if item["email"] == "manager1@parking.com")
    updated = client.put(
        f"/api/admin/users/{manager['id']}",
        json={"name": "Selamawit Updated", "email": manager["email"], "role": "manager", "is_active": True},
    )
    assert updated.status_code == 200, updated.text
    operators = client.get("/api/admin/operators").json()["operators"]
    operator = operators[0]
    saved = client.put(
        f"/api/admin/operators/{operator['id']}",
        json={"name": operator["name"], "email": operator["email"], "passages": operator["passages"], "is_active": True},
    )
    assert saved.status_code == 200, saved.text


def test_camera_snapshot_unavailable_without_camera_response(client: TestClient, db, monkeypatch) -> None:
    login(client)
    from app.models import AnprCamera

    monkeypatch.setattr("app.api.admin.download_camera_still", lambda host: None)
    camera = db.query(AnprCamera).first()
    assert camera is not None
    response = client.get(f"/api/admin/settings/cameras/{camera.id}/snapshot")
    assert response.status_code == 503
