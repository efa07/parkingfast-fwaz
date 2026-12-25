from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.config import get_settings
from app.telebirr import TelebirrPaymentService
from tests.test_auth_and_ops import login


def _pem_keys() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    body = "".join(line for line in private_pem.splitlines() if not line.startswith("-----"))
    public_body = "".join(line for line in public_pem.splitlines() if not line.startswith("-----"))
    return body, public_body


def enable_live_telebirr(monkeypatch) -> None:
    private_key, public_key = _pem_keys()
    monkeypatch.setenv("TELEBIRR_MOCK", "false")
    monkeypatch.setenv("TELEBIRR_FABRIC_APP_ID", "fabric-app-id")
    monkeypatch.setenv("TELEBIRR_APP_SECRET", "app-secret")
    monkeypatch.setenv("TELEBIRR_MERCHANT_APP_ID", "merchant-app-id")
    monkeypatch.setenv("TELEBIRR_SHORT_CODE", "200001")
    monkeypatch.setenv("TELEBIRR_PRIVATE_KEY", private_key)
    monkeypatch.setenv("TELEBIRR_PUBLIC_KEY", public_key)
    get_settings.cache_clear()


def test_sign_string_flattens_biz_content() -> None:
    service = TelebirrPaymentService()
    signed = service.build_sign_string(
        {
            "timestamp": "1",
            "nonce_str": "abc",
            "method": "payment.preorder",
            "version": "1.0",
            "biz_content": {"title": "Parking_AA754321", "appid": "m1", "total_amount": "80.00"},
        }
    )
    assert signed == "appid=m1&method=payment.preorder&nonce_str=abc&timestamp=1&title=Parking_AA754321&total_amount=80.00&version=1.0"


def test_live_checkout_stores_prepay_id(client: TestClient, monkeypatch) -> None:
    enable_live_telebirr(monkeypatch)
    monkeypatch.setattr(TelebirrPaymentService, "apply_fabric_token", lambda self: "Bearer test-token")
    monkeypatch.setattr(
        TelebirrPaymentService,
        "create_order",
        lambda self, session, merch_order_id, fabric_token: "prepayTEST123",
    )
    monkeypatch.setattr(
        TelebirrPaymentService,
        "pay_token_from_checkout_url",
        lambda self, checkout_url: "Checkout:paytokenTEST",
    )
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA754321", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    token = entry.json()["session"]["public_token"]
    client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    checkout = client.post(f"/api/pay/{token}/checkout")
    assert checkout.status_code == 200, checkout.text
    assert "prepay_id=prepayTEST123" in checkout.json()["checkout_url"]
    assert checkout.json()["session"]["status"] == "pending_payment"
    get_settings.cache_clear()


def test_kiosk_qr_and_query_marks_paid_without_opening_gate(client: TestClient, monkeypatch) -> None:
    enable_live_telebirr(monkeypatch)
    monkeypatch.setattr(TelebirrPaymentService, "apply_fabric_token", lambda self: "Bearer test-token")
    monkeypatch.setattr(
        TelebirrPaymentService,
        "create_order",
        lambda self, session, merch_order_id, fabric_token: "prepayQR123",
    )
    monkeypatch.setattr(
        TelebirrPaymentService,
        "pay_token_from_checkout_url",
        lambda self, checkout_url: "Checkout:paytokenQR123",
    )
    monkeypatch.setattr(
        TelebirrPaymentService,
        "verify",
        lambda self, merch_order_id: {
            "status": "PENDING",
            "amount": 8000,
            "currency": "ETB",
            "prepay_id": "prepayQR123",
            "merchant_reference": merch_order_id,
            "raw": {},
        },
    )
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "OR124680", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    assert started.status_code == 200, started.text
    kiosk = client.get("/api/kiosk")
    assert kiosk.status_code == 200, kiosk.text
    receive_code = kiosk.json()["current"]["receive_code"]
    assert "tradeType=PayByQrCode" in receive_code
    assert "prepayId=prepayQR123" in receive_code
    assert "payToken=Checkout:paytokenQR123" in receive_code

    monkeypatch.setattr(
        TelebirrPaymentService,
        "verify",
        lambda self, merch_order_id: {
            "status": "SUCCESS",
            "amount": started.json()["session"]["amount_cents"],
            "currency": "ETB",
            "prepay_id": "prepayQR123",
            "merchant_reference": merch_order_id,
            "raw": {},
        },
    )
    paid = client.get("/api/kiosk")
    assert paid.json()["current"]["status"] == "paid"
    assert paid.json()["current"]["gate_opened_at"] is None
    get_settings.cache_clear()


def test_notify_rejects_invalid_signature(client: TestClient, monkeypatch) -> None:
    enable_live_telebirr(monkeypatch)
    response = client.post("/telebirr/notify", json={"merch_order_id": "pk000001", "sign": "nope"})
    assert response.status_code == 401
    assert response.text == "Invalid signature"
    get_settings.cache_clear()
