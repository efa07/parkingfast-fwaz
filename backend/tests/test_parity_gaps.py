from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.config import get_settings
from app.models import ActivityLog, AnprEvent, GateOpenCommand, ParkingSession, PassageAutoOpen
from app.operations import addis_day_bounds
from tests.test_auth_and_ops import login


def _enable_anpr(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "anpr_enabled", True)
    monkeypatch.setattr(settings, "anpr_ingest_token", "test-anpr-token")


def _park_and_exit(client: TestClient, plate: str, passage_id: str) -> int:
    entry = client.post("/api/admin/entry", json={"plate_number": plate, "passage_id": "21"})
    assert entry.status_code == 200, entry.text
    session_id = entry.json()["session"]["id"]
    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": passage_id})
    assert started.status_code == 200, started.text
    return session_id


def test_operator_kiosk_lists_only_assigned_exit_gates(client: TestClient) -> None:
    login(client, "operator1@parking.com")
    payload = client.get("/api/kiosk").json()
    assert [gate["id"] for gate in payload["exitGates"]] == ["23"]
    forbidden = client.get("/api/kiosk?gate=731")
    assert forbidden.status_code == 403


def test_operator_kiosk_hides_pending_from_unassigned_exit(client: TestClient) -> None:
    login(client)
    _park_and_exit(client, "AA731313", "731")
    login(client, "operator1@parking.com")
    payload = client.get("/api/kiosk?gate=23").json()
    current = payload["current"]
    assert current is None or current.get("plate_number") != "AA731313"


def test_operator_kiosk_unpaid_queue_stays_on_assigned_gate(client: TestClient) -> None:
    login(client)
    _park_and_exit(client, "AA223232", "23")
    _park_and_exit(client, "AA224242", "23")
    _park_and_exit(client, "AA731313", "731")
    login(client, "operator1@parking.com")
    payload = client.get("/api/kiosk").json()
    assert payload["selectedGate"] == "23"
    plates = {payload["current"]["plate_number"], *[item["plate_number"] for item in payload["unpaidQueue"]]}
    assert "AA731313" not in plates
    assert "AA224242" in plates or payload["current"]["plate_number"] == "AA224242"


def test_operator_cannot_start_exit_at_unassigned_gate(client: TestClient) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA101010", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    login(client, "operator1@parking.com")
    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": "731"})
    assert started.status_code == 403


def test_operator_cannot_collect_or_prepare_unassigned_exit(client: TestClient) -> None:
    login(client)
    session_id = _park_and_exit(client, "AA121212", "731")
    login(client, "operator1@parking.com")
    cash = client.post(f"/api/admin/parking-sessions/{session_id}/collect-cash", json={})
    telebirr = client.post(f"/api/admin/parking-sessions/{session_id}/prepare-telebirr")
    assert cash.status_code == 403
    assert telebirr.status_code == 403
    show = client.get(f"/api/admin/parking-sessions/{session_id}")
    assert show.json()["canCollectCash"] is False


def test_operator_can_prepare_telebirr_at_assigned_exit(client: TestClient) -> None:
    login(client)
    session_id = _park_and_exit(client, "AA232323", "23")
    login(client, "operator1@parking.com")
    prepared = client.post(f"/api/admin/parking-sessions/{session_id}/prepare-telebirr")
    assert prepared.status_code == 200, prepared.text
    assert prepared.json()["session"]["status"] == "pending_payment"
    assert prepared.json()["session"]["gate_opened_at"] is None


def test_kiosk_refreshes_stale_pending_fee(client: TestClient, db) -> None:
    login(client)
    session_id = _park_and_exit(client, "AA515151", "23")
    session = db.get(ParkingSession, session_id)
    session.amount_cents = 1500
    session.receive_code = "https://example.test/old-qr"
    db.commit()
    kiosk = client.get("/api/kiosk?gate=23")
    assert kiosk.status_code == 200, kiosk.text
    current = kiosk.json()["current"]
    assert current["plate_number"] == "AA515151"
    assert current["amount_cents"] != 1500
    db.refresh(session)
    assert session.amount_cents == current["amount_cents"]


def test_recent_entries_use_addis_day_and_invalid_date_fallback(client: TestClient, db) -> None:
    login(client)
    start, _end, today = addis_day_bounds(None)
    yesterday = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).date().isoformat()
    today_entry = client.post("/api/admin/entry", json={"plate_number": "AA333333", "passage_id": "21"})
    old_entry = client.post("/api/admin/entry", json={"plate_number": "AA444444", "passage_id": "22"})
    db.get(ParkingSession, today_entry.json()["session"]["id"]).entered_at = start + timedelta(hours=1)
    db.get(ParkingSession, old_entry.json()["session"]["id"]).entered_at = start - timedelta(hours=1)
    db.commit()

    listed = client.get("/api/admin/recent-entries")
    plates = [item["plate_number"] for item in listed.json()["items"]]
    assert listed.json()["filters"]["date"] == today
    assert "AA333333" in plates
    assert "AA444444" not in plates

    selected = client.get(f"/api/admin/recent-entries?date={yesterday}")
    selected_plates = [item["plate_number"] for item in selected.json()["items"]]
    assert selected.json()["filters"]["date"] == yesterday
    assert "AA444444" in selected_plates
    assert "AA333333" not in selected_plates

    invalid = client.get("/api/admin/recent-entries?date=not-a-date")
    assert invalid.json()["filters"]["date"] == today
    assert "AA333333" in [item["plate_number"] for item in invalid.json()["items"]]


def test_admin_corrects_gates_and_writes_audit(client: TestClient, db) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA616161", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    updated = client.put(
        f"/api/admin/parking-sessions/{session_id}/gates",
        json={"entry_passage_id": "22", "exit_passage_id": "24"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["session"]["entry_passage_id"] == "22"
    assert updated.json()["session"]["exit_passage_id"] == "24"
    log = db.query(ActivityLog).filter(ActivityLog.action == "session.gates_corrected").one()
    assert log.subject_id == session_id
    login(client, "operator1@parking.com")
    forbidden = client.put(
        f"/api/admin/parking-sessions/{session_id}/gates",
        json={"entry_passage_id": "21", "exit_passage_id": None},
    )
    assert forbidden.status_code == 403


def test_cash_collect_opens_exit_only_when_auto_open_enabled(client: TestClient, db) -> None:
    login(client)
    closed_id = _park_and_exit(client, "AA555556", "23")
    closed = client.post(f"/api/admin/parking-sessions/{closed_id}/collect-cash", json={})
    assert closed.status_code == 200, closed.text
    assert closed.json()["session"]["status"] == "paid"
    assert closed.json()["session"]["gate_opened_at"] is None

    flag = db.get(PassageAutoOpen, "23")
    flag.enabled = True
    db.commit()
    open_id = _park_and_exit(client, "AA555555", "23")
    opened = client.post(f"/api/admin/parking-sessions/{open_id}/collect-cash", json={})
    assert opened.status_code == 200, opened.text
    assert opened.json()["session"]["status"] == "gate_opened"


def test_anpr_lane_one_parks_west_entry_without_opening(client: TestClient, db, monkeypatch) -> None:
    _enable_anpr(monkeypatch)
    unauthorized = client.post("/api/anpr/events", json={"plate_number": "AA-1-23456", "lane": "1"})
    assert unauthorized.status_code == 401
    response = client.post(
        "/api/anpr/events",
        headers={"Authorization": "Bearer test-anpr-token"},
        json={
            "event": {
                "TrafficCar": {"PlateNumber": "AA-1-23456"},
                "Lane": 1,
                "UTC": 1733740800,
                "UTCMS": 250,
            }
        },
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["auto_entry"] is False
    assert payload["event"]["direction"] == "entry"
    session = db.query(ParkingSession).filter(ParkingSession.plate_number == "AA-1-23456").one()
    assert session.status == "parked"
    assert session.entry_passage_id == "729"
    assert session.entry_gate_opened_at is None
    assert db.query(GateOpenCommand).filter(GateOpenCommand.parking_session_id == session.id).count() == 0


def test_unassigned_camera_lane_stores_capture_without_parking(client: TestClient, db, monkeypatch) -> None:
    _enable_anpr(monkeypatch)
    response = client.post(
        "/api/anpr/events",
        headers={"Authorization": "Bearer test-anpr-token"},
        json={"plate_number": "AA-CAM-001", "lane": "cam-15"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["event"]["direction"] == "unknown"
    assert db.query(AnprEvent).filter(AnprEvent.plate_number == "AA-CAM-001").one().direction == "unknown"
    assert db.query(ParkingSession).count() == 0


def test_anpr_exit_lane_two_stamps_west_exit(client: TestClient, db, monkeypatch) -> None:
    _enable_anpr(monkeypatch)
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA123456", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    stamped = client.post(
        "/api/anpr/events",
        headers={"Authorization": "Bearer test-anpr-token"},
        json={"plate_number": "AA123456", "lane": "2"},
    )
    assert stamped.status_code == 201, stamped.text
    assert stamped.json()["event"]["direction"] == "exit"
    session = db.get(ParkingSession, session_id)
    db.refresh(session)
    assert session.exit_passage_id == "731"
    assert session.status == "parked"


def test_anpr_duplicate_and_missing_plate(client: TestClient, monkeypatch) -> None:
    _enable_anpr(monkeypatch)
    headers = {"Authorization": "Bearer test-anpr-token"}
    first = client.post("/api/anpr/events", headers=headers, json={"plate_number": "ET-2-13579", "lane": "1"})
    duplicate = client.post("/api/anpr/events", headers=headers, json={"plate_number": "ET-2-13579", "lane": "1"})
    missing = client.post("/api/anpr/events", headers=headers, json={"lane": "1"})
    assert first.status_code == 201
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert missing.status_code == 422


def test_gate_agent_claim_and_ack_opens_exit(client: TestClient, db, monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "gate_agent_token", "test-agent-token")
    login(client)
    session_id = _park_and_exit(client, "AA754321", "23")
    paid = client.post(f"/api/admin/parking-sessions/{session_id}/collect-cash", json={})
    assert paid.json()["session"]["status"] == "paid"
    monkeypatch.setattr(settings, "gate_mode", "agent")
    retry = client.post(f"/api/admin/parking-sessions/{session_id}/retry-gate")
    assert retry.status_code == 200, retry.text
    assert retry.json()["session"]["status"] == "paid"
    command = db.query(GateOpenCommand).filter(GateOpenCommand.parking_session_id == session_id, GateOpenCommand.status == "pending").one()
    assert client.get("/api/gate-agent/next").status_code == 401
    claimed = client.get("/api/gate-agent/next", headers={"Authorization": "Bearer test-agent-token"})
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["command"]["id"] == command.id
    db.refresh(command)
    assert command.status == "processing"
    ack = client.post(
        f"/api/gate-agent/commands/{command.id}/ack",
        headers={"Authorization": "Bearer test-agent-token"},
        json={"ok": True, "body": "ok", "status": 200},
    )
    assert ack.status_code == 200, ack.text
    session = db.get(ParkingSession, session_id)
    db.refresh(session)
    db.refresh(command)
    assert command.status == "done"
    assert session.status == "gate_opened"
    assert session.gate_opened_at is not None
    empty = client.get("/api/gate-agent/next", headers={"Authorization": "Bearer test-agent-token"})
    assert empty.json()["command"] is None


def test_subscription_exit_anpr_auto_opens_when_enabled(client: TestClient, db, monkeypatch) -> None:
    _enable_anpr(monkeypatch)
    login(client)
    issued = client.post(
        "/api/admin/subscriptions",
        json={"plate_number": "AASUB001", "subscription_plan_id": 1, "holder_name": "Liya", "holder_phone": "0911000001", "starts_at": "2026-12-24", "ends_at": "2027-01-23"},
    )
    assert issued.status_code == 200, issued.text
    entry = client.post("/api/admin/entry", json={"plate_number": "AASUB001", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    flag = db.get(PassageAutoOpen, "731")
    flag.enabled = True
    db.commit()
    exited = client.post(
        "/api/anpr/events",
        headers={"Authorization": "Bearer test-anpr-token"},
        json={"plate_number": "AASUB001", "lane": "731"},
    )
    assert exited.status_code == 201, exited.text
    session = db.get(ParkingSession, session_id)
    db.refresh(session)
    assert session.status in {"paid", "gate_opened"}
    assert session.amount_cents == 0
    assert session.exit_passage_id == "731"
