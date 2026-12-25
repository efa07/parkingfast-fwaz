from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.config import get_settings
from app.models import AnprEvent, ParkingSession, PaymentMethod, VehicleSubscription, utcnow
from tests.test_auth_and_ops import login


def _enable_anpr(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "anpr_enabled", True)
    monkeypatch.setattr(settings, "anpr_ingest_token", "test-anpr-token")


def test_operator_cannot_manual_entry_unassigned_or_without_entry_gate(client: TestClient, db) -> None:
    login(client, "operator1@parking.com")
    forbidden = client.post("/api/admin/entry", json={"plate_number": "AA111111", "passage_id": "729"})
    assert forbidden.status_code == 403
    from app.models import GatePassageAssignment, User

    operator = db.query(User).filter(User.email == "operator1@parking.com").one()
    db.query(GatePassageAssignment).filter(GatePassageAssignment.user_id == operator.id).delete()
    db.add(GatePassageAssignment(user_id=operator.id, passage_id="23"))
    db.commit()
    login(client, "operator1@parking.com")
    sessions = client.get("/api/admin/parking-sessions")
    assert sessions.json()["canManualEntry"] is False
    blocked = client.post("/api/admin/entry", json={"plate_number": "AA111111", "passage_id": "21"})
    assert blocked.status_code == 403


def test_operator_barrier_lists_assigned_passages_and_rejects_others(client: TestClient) -> None:
    login(client, "operator1@parking.com")
    index = client.get("/api/admin/barrier-control")
    assert index.status_code == 200, index.text
    assert [item["id"] for item in index.json()["passages"]] == ["21", "23"]
    close = client.post("/api/admin/barrier-control/passage", json={"passage_id": "21", "action": "close"})
    assert close.status_code == 422
    unassigned = client.post("/api/admin/barrier-control/passage", json={"passage_id": "22", "action": "open"})
    assert unassigned.status_code == 403
    opened = client.post("/api/admin/barrier-control/passage", json={"passage_id": "21", "action": "open"})
    assert opened.status_code == 200, opened.text


def test_operator_exit_desk_hides_unassigned_unmatched_and_pending(client: TestClient, db) -> None:
    login(client)
    west = client.post("/api/admin/entry", json={"plate_number": "AA731313", "passage_id": "21"})
    client.post(f"/api/admin/parking-sessions/{west.json()['session']['id']}/start-exit", json={"passage_id": "731"})
    db.add(AnprEvent(plate_number="AA888888", lane="731", direction="exit", captured_at=utcnow(), created_at=utcnow()))
    db.add(AnprEvent(plate_number="AA444444", lane="23", direction="exit", captured_at=utcnow(), created_at=utcnow()))
    db.commit()
    login(client, "operator1@parking.com")
    desk = client.get("/api/admin/exit-desk").json()
    plates = [item["plate_number"] for item in desk["vehicles"]]
    assert "AA731313" not in plates
    assert "AA888888" not in plates
    assert "AA444444" in plates
    assert desk["canSwitchGates"] is False
    assert [gate["id"] for gate in desk["entryGates"]] == ["21"]
    dashboard = client.get("/api/admin/dashboard").json()
    assert dashboard["kioskGate"] == "23"
    queue_plates = [item["plate_number"] for item in dashboard["exitQueue"]]
    assert "AA888888" not in queue_plates
    assert "AA731313" not in queue_plates


def test_exit_desk_lists_parked_only_after_recent_exit_read(client: TestClient, db) -> None:
    login(client)
    client.post("/api/admin/entry", json={"plate_number": "AA555555", "passage_id": "21"})
    client.post("/api/admin/entry", json={"plate_number": "AA666666", "passage_id": "21"})
    client.post("/api/admin/entry", json={"plate_number": "AA777777", "passage_id": "21"})
    now = utcnow()
    db.add(AnprEvent(plate_number="AA555555", lane="731", direction="exit", captured_at=now, created_at=now))
    db.add(AnprEvent(plate_number="AA666666", lane="729", direction="entry", captured_at=now, created_at=now))
    db.add(AnprEvent(plate_number="AA888888", lane="731", direction="exit", captured_at=now, created_at=now))
    db.add(AnprEvent(plate_number="AA777777", lane="731", direction="exit", captured_at=now - timedelta(minutes=45), created_at=now - timedelta(minutes=45)))
    db.commit()
    desk = client.get("/api/admin/exit-desk").json()["vehicles"]
    plates = [item["plate_number"] for item in desk]
    assert "AA555555" in plates
    assert "AA888888" in plates
    assert "AA666666" not in plates
    assert "AA777777" not in plates
    parked = next(item for item in desk if item["plate_number"] == "AA555555")
    assert parked["can_start_exit"] is True
    unmatched = next(item for item in desk if item["plate_number"] == "AA888888")
    assert unmatched["match_status"] == "unmatched"


def test_rate_change_does_not_rewrite_pending_until_kiosk_refresh(client: TestClient, db) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA303030", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    session = db.get(ParkingSession, session_id)
    session.entered_at = utcnow() - timedelta(hours=3)
    db.commit()
    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    original = started.json()["session"]["amount_cents"]
    client.post("/api/admin/rates", json={"hourly_rate_cents": 9900, "minimum_cents": 9900})
    db.refresh(session)
    assert session.amount_cents == original
    kiosk = client.get("/api/kiosk?gate=23")
    assert kiosk.json()["current"]["amount_cents"] != original


def test_pay_page_refreshes_pending_fee_and_locks_paid_amount(client: TestClient, db) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA121212", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    token = started.json()["session"]["public_token"]
    session = db.get(ParkingSession, session_id)
    session.amount_cents = 1500
    session.entered_at = utcnow() - timedelta(hours=3)
    db.commit()
    shown = client.get(f"/api/pay/{token}")
    assert shown.json()["session"]["amount_cents"] != 1500
    client.post(f"/api/admin/parking-sessions/{session_id}/collect-cash", json={})
    session.amount_cents = 1500
    db.commit()
    paid = client.get(f"/api/pay/{token}")
    assert paid.json()["session"]["amount_cents"] == 1500


def test_cash_collect_requires_method_when_two_cash_methods_exist(client: TestClient, db) -> None:
    login(client)
    db.add(PaymentMethod(code="pos", name="POS", driver="cash", is_active=True, is_default=False, sort_order=4))
    db.commit()
    entry = client.post("/api/admin/entry", json={"plate_number": "AA454545", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    missing = client.post(f"/api/admin/parking-sessions/{session_id}/collect-cash", json={})
    assert missing.status_code == 422
    pos = db.query(PaymentMethod).filter(PaymentMethod.code == "pos").one()
    chosen = client.post(f"/api/admin/parking-sessions/{session_id}/collect-cash", json={"payment_method_id": pos.id})
    assert chosen.status_code == 200, chosen.text
    db.refresh(db.get(ParkingSession, session_id))
    assert db.get(ParkingSession, session_id).payment_method_id == pos.id


def test_subscription_issue_requires_valid_future_dates(client: TestClient) -> None:
    login(client)
    missing = client.post("/api/admin/subscriptions", json={"plate_number": "AA467890", "subscription_plan_id": 1})
    assert missing.status_code == 422
    inverted = client.post(
        "/api/admin/subscriptions",
        json={
            "plate_number": "AA467890",
            "subscription_plan_id": 1,
            "starts_at": "2026-12-25T00:00:00",
            "ends_at": "2026-12-24T00:00:00",
        },
    )
    assert inverted.status_code == 422
    past = client.post(
        "/api/admin/subscriptions",
        json={
            "plate_number": "AA467890",
            "subscription_plan_id": 1,
            "starts_at": "2026-12-01T00:00:00",
            "ends_at": "2026-12-20T00:00:00",
        },
    )
    assert past.status_code == 422


def test_anpr_search_ignores_letter_case(client: TestClient, db) -> None:
    login(client)
    db.add(AnprEvent(plate_number="AA-8-10293", lane="East-1", direction="entry", captured_at=utcnow(), created_at=utcnow()))
    db.add(AnprEvent(plate_number="OR-3-44001", lane="West-2", direction="entry", captured_at=utcnow(), created_at=utcnow()))
    db.commit()
    found = client.get("/api/admin/anpr-captures?search=aa-8&lane=east-1")
    assert found.status_code == 200, found.text
    assert len(found.json()["items"]) == 1
    assert found.json()["items"][0]["plate_number"] == "AA-8-10293"


def test_kiosk_unmatched_and_payment_priority(client: TestClient, db) -> None:
    login(client)
    db.add(AnprEvent(plate_number="AA888888", lane="23", direction="exit", captured_at=utcnow(), created_at=utcnow()))
    db.commit()
    unmatched = client.get("/api/kiosk?gate=23").json()
    assert unmatched["current"]["plate_number"] == "AA888888"
    assert unmatched["current"]["match_status"] == "unmatched"
    entry = client.post("/api/admin/entry", json={"plate_number": "AA223232", "passage_id": "21"})
    client.post(f"/api/admin/parking-sessions/{entry.json()['session']['id']}/start-exit", json={"passage_id": "23"})
    current = client.get("/api/kiosk?gate=23").json()["current"]
    assert current["plate_number"] == "AA223232"
    assert current["match_status"] == "in_payment"


def test_sessions_index_defaults_entry_gate_for_operator(client: TestClient) -> None:
    login(client, "operator1@parking.com")
    payload = client.get("/api/admin/parking-sessions").json()
    assert payload["canManualEntry"] is True
    assert payload["defaultEntryPassageId"] == "21"
    assert payload["entryGates"][0]["id"] == "21"


def test_anpr_auto_entry_opens_when_enabled(client: TestClient, db, monkeypatch) -> None:
    _enable_anpr(monkeypatch)
    from app.models import PassageAutoOpen

    flag = db.get(PassageAutoOpen, "729")
    flag.enabled = True
    db.commit()
    response = client.post(
        "/api/anpr/events",
        headers={"Authorization": "Bearer test-anpr-token"},
        json={"plate_number": "AA811111", "lane": "1"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["auto_entry"] is True
    session = db.query(ParkingSession).filter(ParkingSession.plate_number == "AA811111").one()
    assert session.entry_gate_opened_at is not None


def test_payment_return_opens_gate_only_when_auto_open_enabled(client: TestClient, db) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA232323", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    token = started.json()["session"]["public_token"]
    returned = client.get(f"/pay/{token}/return", follow_redirects=False)
    assert returned.status_code in {302, 307}
    session = db.get(ParkingSession, session_id)
    db.refresh(session)
    assert session.status == "paid"
    assert session.gate_opened_at is None
    from app.models import PassageAutoOpen

    flag = db.get(PassageAutoOpen, "23")
    flag.enabled = True
    db.commit()
    second = client.post("/api/admin/entry", json={"plate_number": "AA242424", "passage_id": "21"})
    second_id = second.json()["session"]["id"]
    started2 = client.post(f"/api/admin/parking-sessions/{second_id}/start-exit", json={"passage_id": "23"})
    token2 = started2.json()["session"]["public_token"]
    client.get(f"/pay/{token2}/return", follow_redirects=False)
    opened = db.get(ParkingSession, second_id)
    db.refresh(opened)
    assert opened.status == "gate_opened"


def test_manager_cannot_disable_last_checkout_or_edit_subscription_method(client: TestClient, db) -> None:
    login(client, "manager1@parking.com")
    telebirr = db.query(PaymentMethod).filter(PaymentMethod.code == "telebirr").one()
    cash = db.query(PaymentMethod).filter(PaymentMethod.code == "cash").one()
    subscription = db.query(PaymentMethod).filter(PaymentMethod.code == "subscription").one()
    disabled_cash = client.post(f"/api/admin/payments/{cash.id}", json={"name": cash.name, "is_active": False})
    assert disabled_cash.status_code == 200, disabled_cash.text
    last = client.post(f"/api/admin/payments/{telebirr.id}", json={"name": telebirr.name, "is_active": False})
    assert last.status_code == 422
    locked = client.post(f"/api/admin/payments/{subscription.id}", json={"name": "Pass", "is_active": False})
    assert locked.status_code == 422


def test_last_super_admin_cannot_be_demoted(client: TestClient, db) -> None:
    login(client)
    from app.models import User

    admin = db.query(User).filter(User.email == "admin@parking.com").one()
    response = client.put(
        f"/api/admin/users/{admin.id}/access",
        json={"roles": ["manager"], "primary_role": "manager", "permissions": ["dashboard.view"]},
    )
    assert response.status_code == 422
    db.refresh(admin)
    assert any(role.name == "super_admin" for role in admin.roles)


def test_operator_cannot_void_or_export_or_update_rates(client: TestClient) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA909090", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    login(client, "operator1@parking.com")
    assert client.post(f"/api/admin/parking-sessions/{session_id}/void").status_code == 403
    assert client.get("/api/admin/reports/export").status_code == 403
    assert client.post("/api/admin/rates", json={"hourly_rate_cents": 5000, "minimum_cents": 8000}).status_code == 403
    assert client.get("/api/admin/audit").status_code == 403
    assert client.get("/api/admin/roles").status_code == 403


def test_session_timestamps_are_utc_iso(client: TestClient) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA101010", "passage_id": "21"})
    assert entry.json()["session"]["entered_at"].endswith("Z")


def test_future_pass_blocks_second_issue_and_renew_restarts_expired(client: TestClient, db) -> None:
    login(client)
    future = client.post(
        "/api/admin/subscriptions",
        json={"plate_number": "AAFUTURE1", "subscription_plan_id": 1, "starts_at": "2026-12-25", "ends_at": "2027-01-24"},
    )
    assert future.status_code == 200, future.text
    duplicate = client.post(
        "/api/admin/subscriptions",
        json={"plate_number": "AAFUTURE1", "subscription_plan_id": 1, "starts_at": "2026-12-24", "ends_at": "2027-01-23"},
    )
    assert duplicate.status_code == 422
    issued = client.post(
        "/api/admin/subscriptions",
        json={"plate_number": "AAEXPIRE1", "subscription_plan_id": 1, "starts_at": "2026-12-01", "ends_at": "2026-12-24"},
    )
    assert issued.status_code == 200, issued.text
    item = db.query(VehicleSubscription).filter(VehicleSubscription.plate_number == "AAEXPIRE1").one()
    item.ends_at = utcnow() - timedelta(days=1)
    item.status = "expired"
    db.commit()
    renewed = client.post(f"/api/admin/subscriptions/{item.id}/renew")
    assert renewed.status_code == 200, renewed.text
    db.refresh(item)
    assert item.status == "active"
    assert item.starts_at <= utcnow()
    assert item.ends_at > utcnow()


def test_public_retry_records_payment_and_opens_default_exit(client: TestClient, db) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA202020", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "23"})
    token = started.json()["session"]["public_token"]
    client.post(f"/api/admin/parking-sessions/{session_id}/collect-cash", json={})
    session = db.get(ParkingSession, session_id)
    session.exit_passage_id = None
    session.exit_open_source = None
    session.exit_opened_by = None
    db.commit()
    retried = client.post(f"/api/pay/{token}/retry-gate")
    assert retried.status_code == 200, retried.text
    db.refresh(session)
    assert session.status == "gate_opened"
    assert session.exit_passage_id == "731"
    assert session.exit_open_source == "telebirr"
    assert session.exit_opened_by is None


def test_anpr_lane_search_matches_partial_case_insensitive(client: TestClient, db) -> None:
    login(client)
    db.add(AnprEvent(plate_number="AA-8-10293", lane="East-1", direction="entry", captured_at=utcnow(), created_at=utcnow()))
    db.commit()
    found = client.get("/api/admin/anpr-captures?lane=east")
    assert found.status_code == 200, found.text
    assert found.json()["items"][0]["plate_number"] == "AA-8-10293"


def test_staff_create_requires_password_and_camera_update_rejects_duplicate_ip(client: TestClient, db) -> None:
    login(client)
    missing = client.post("/api/admin/users", json={"name": "New Manager", "email": "new-manager@parking.com", "role": "manager"})
    assert missing.status_code == 422
    created = client.post(
        "/api/admin/settings/cameras",
        json={"host": "192.168.18.91", "passage_id": None},
    )
    assert created.status_code == 200, created.text
    from app.models import AnprCamera

    cameras = db.query(AnprCamera).order_by(AnprCamera.id).all()
    other = cameras[0]
    duplicate = client.put(
        f"/api/admin/settings/cameras/{other.id}",
        json={"host": "192.168.18.91", "passage_id": other.passage_id},
    )
    assert duplicate.status_code == 422
    invalid = client.post("/api/admin/settings/cameras", json={"host": "camera.local"})
    assert invalid.status_code == 422


def test_audit_log_uses_human_labels_and_hides_properties(client: TestClient, db) -> None:
    login(client)
    opened = client.post("/api/admin/barrier-control/passage", json={"passage_id": "22", "action": "open"})
    assert opened.status_code == 200, opened.text
    logs = client.get("/api/admin/audit").json()["items"]
    passage = next(item for item in logs if item["action"] == "gate.passage_opened")
    assert passage["action_label"] == "Passage opened"
    assert passage["summary"]
    assert "properties" not in passage
