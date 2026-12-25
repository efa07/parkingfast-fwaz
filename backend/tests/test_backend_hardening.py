from base64 import b64encode
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api import auth
from app.config import DEVELOPMENT_SECRET, Settings
from app.errors import AppError
from app.models import AnprEvent, AuthSession, GateOpenCommand, PasswordResetToken, User, utcnow
from app.operations import store_snapshot
from app.reset_mail import send_password_reset
from app.security import verify_password
from app.telebirr import TelebirrPaymentService
from tests.test_auth_and_ops import login


def test_production_rejects_default_secret_and_uses_explicit_origin() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(app_env=" PRODUCTION ", secret_key=DEVELOPMENT_SECRET)
    settings = Settings(app_env="production", secret_key="unit-test-key-for-production-settings", frontend_origin="https://parking.test/")
    assert settings.cors_origins == ["https://parking.test"]


def test_password_reset_email_keeps_token_in_url_fragment(monkeypatch) -> None:
    from app import reset_mail

    messages = []

    class SmtpStub:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            pass

        def starttls(self, *, context):
            assert context.check_hostname

        def send_message(self, message):
            messages.append(message)

    monkeypatch.setattr(reset_mail.smtplib, "SMTP", SmtpStub)
    settings = Settings(public_app_url="https://parking.test", smtp_host="smtp.parking.test", smtp_from="sender@parking.test")
    send_password_reset(settings, "staff@parking.test", "test-reset-token")
    assert "https://parking.test/reset-password#token=test-reset-token" in messages[0].get_content()


def test_telebirr_transport_uses_verified_tls_without_automatic_redirects(monkeypatch) -> None:
    from app import telebirr

    options = {}
    monkeypatch.setattr(telebirr.httpx, "Client", lambda **kwargs: options.update(kwargs))
    TelebirrPaymentService()._client(timeout=10)
    assert options.get("verify", True) is True
    assert options["follow_redirects"] is False


def test_login_rate_limit_preserves_retry_header(client: TestClient) -> None:
    payload = {"email": "unknown@parking.com", "password": "invalid"}
    for _ in range(5):
        assert client.post("/api/auth/login", json=payload).status_code == 422
    response = client.post("/api/auth/login", json=payload)
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0


def test_reset_is_expiring_single_use_and_revokes_sessions(client: TestClient, db, monkeypatch) -> None:
    login(client)
    email = "admin@parking.com"
    user = db.query(User).filter_by(email=email).one()
    user_id = user.id
    token = "test-password-reset-token"
    delivered = []
    settings = auth.get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.parking.test")
    monkeypatch.setattr(settings, "smtp_from", "parking@parking.test")
    monkeypatch.setattr(auth, "SessionLocal", lambda: nullcontext(db))
    monkeypatch.setattr(auth, "new_token", lambda _: token)
    monkeypatch.setattr(auth, "send_password_reset", lambda _settings, recipient, value: delivered.append((recipient, value)))

    response = client.post("/api/auth/forgot-password", json={"email": email})
    assert response.status_code == 200
    assert token not in response.text
    assert delivered == [(email, token)]
    row = db.get(PasswordResetToken, email)
    assert row.token != token
    row.created_at = utcnow() - timedelta(minutes=settings.password_reset_minutes + 1)
    db.commit()

    payload = {"email": email, "token": token, "password": "new-strong-password", "password_confirmation": "new-strong-password"}
    assert client.post("/api/auth/reset-password", json=payload).status_code == 422
    row.created_at = utcnow()
    db.commit()
    assert client.post("/api/auth/reset-password", json=payload).status_code == 200
    assert client.post("/api/auth/reset-password", json=payload).status_code == 422
    assert not db.query(AuthSession).filter_by(user_id=user_id).count()
    assert verify_password(payload["password"], db.get(User, user_id).password)


def test_manager_cannot_change_super_admin_profile_or_grant_unheld_permission(client: TestClient, db) -> None:
    login(client, email="manager1@parking.com")
    admin = db.query(User).filter_by(email="admin@parking.com").one()
    employee = db.query(User).filter_by(email="operator1@parking.com").one()
    response = client.put(
        f"/api/admin/users/{admin.id}",
        json={"name": admin.name, "email": admin.email, "role": "super_admin", "password": "replacement-password"},
    )
    assert response.status_code == 403
    response = client.put(
        f"/api/admin/users/{employee.id}/access",
        json={"roles": ["operator"], "primary_role": "operator", "permissions": ["roles.manage"]},
    )
    assert response.status_code == 403


def test_gate_claim_must_precede_ack_and_completion_is_idempotent(client: TestClient, db, monkeypatch) -> None:
    monkeypatch.setattr(auth.get_settings(), "gate_agent_token", "test-gate-agent")
    command = GateOpenCommand(passage_id="21", lane="entry", status="pending")
    db.add(command)
    db.commit()
    command_id = command.id
    endpoint = f"/api/gate-agent/commands/{command_id}/ack"
    headers = {"Authorization": "Bearer test-gate-agent"}
    unauthorized = client.get("/api/gate-agent/next")
    assert unauthorized.headers["WWW-Authenticate"] == "Bearer"
    assert client.post(endpoint, json={"ok": True}, headers=headers).status_code == 409
    assert client.get("/api/gate-agent/next", headers=headers).json()["command"]["id"] == command_id
    assert client.get("/api/gate-agent/next", headers=headers).json()["command"] is None
    assert client.post(endpoint, json={"ok": True}, headers=headers).status_code == 200
    assert client.post(endpoint, json={"ok": False}, headers=headers).status_code == 200
    db.refresh(command)
    assert command.attempts == 1
    assert command.status == "done"


def test_snapshot_uses_server_filename_and_rejects_non_images(db, tmp_path, monkeypatch) -> None:
    from app import operations

    monkeypatch.setattr(operations, "SNAPSHOT_ROOT", tmp_path)
    event = AnprEvent(plate_number="AA / 1234")
    db.add(event)
    db.commit()
    with pytest.raises(AppError, match="JPEG"):
        store_snapshot(db, event, b64encode(b"not an image").decode())
    assert event.snapshot_path is None
    jpeg = b"\xff\xd8example\xff\xd9"
    stored = store_snapshot(db, event, b64encode(jpeg).decode())
    path = Path(stored.snapshot_path)
    assert path.is_relative_to(tmp_path)
    assert path.name.startswith(f"{event.id}-")
    assert path.read_bytes() == jpeg


def test_dashboard_revenue_keeps_unclassified_payments_in_total(client: TestClient, db) -> None:
    from app.models import ParkingSession, PaymentMethod

    login(client)
    now = utcnow()
    method = db.query(PaymentMethod).filter_by(driver="cash").first()
    db.add_all([
        ParkingSession(plate_number="AA0001", public_token="test-cash-revenue", entered_at=now, paid_at=now, status="paid", amount_cents=4000, payment_method=method),
        ParkingSession(plate_number="AA0002", public_token="test-other-revenue", entered_at=now, paid_at=now, status="paid", amount_cents=8000),
    ])
    db.commit()
    stats = client.get("/api/admin/dashboard").json()["stats"]
    assert stats["revenue_today_cents"] == 12000
    assert stats["cash_today_cents"] == 4000
    assert stats["telebirr_today_cents"] == 0
