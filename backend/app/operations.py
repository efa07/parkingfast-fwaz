from __future__ import annotations

import json
import logging
from base64 import b64decode
from binascii import Error as Base64Error
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.orm import Session

from app.access import allows, assigned_passage_ids, can_control_passage
from app.audit import log_activity
from app.config import get_settings
from app.domain import FeeCalculator, RefreshPendingFee, iso_utc, normalize_plate, pay_url
from app.errors import AppError
from app.models import (
    AnprCamera,
    AnprEvent,
    GateOpenCommand,
    ParkingSession,
    PassageAutoOpen,
    PaymentMethod,
    User,
    VehicleSubscription,
    utcnow,
)
from app.passages import passage_by_id, passages_of_type
from app.security import new_token
from app.telebirr import TelebirrPaymentService

logger = logging.getLogger(__name__)
telebirr_service = TelebirrPaymentService()
MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
MAX_SNAPSHOT_BASE64 = 4 * ((MAX_SNAPSHOT_BYTES + 2) // 3)
SNAPSHOT_ROOT = Path(__file__).resolve().parents[1] / "storage" / "anpr"


def auto_open_enabled(db: Session, passage_id: str | None) -> bool:
    if not passage_id:
        return False
    row = db.get(PassageAutoOpen, passage_id)
    return bool(row and row.enabled)


def valid_subscription(db: Session, plate: str) -> VehicleSubscription | None:
    now = utcnow()
    expired = (
        db.query(VehicleSubscription)
        .filter(
            VehicleSubscription.status == "active",
            VehicleSubscription.ends_at < now,
        )
        .all()
    )
    for item in expired:
        item.status = "expired"
    if expired:
        db.commit()
    return (
        db.query(VehicleSubscription)
        .filter(
            VehicleSubscription.plate_number == plate,
            VehicleSubscription.status == "active",
            VehicleSubscription.starts_at <= now,
            VehicleSubscription.ends_at >= now,
        )
        .order_by(VehicleSubscription.ends_at.desc())
        .first()
    )


def parked_session_for_plate(db: Session, plate: str) -> ParkingSession | None:
    return (
        db.query(ParkingSession)
        .filter(ParkingSession.plate_number == plate, ParkingSession.status == "parked")
        .first()
    )


class GateControl:
    def open(
        self,
        db: Session,
        passage_id: str,
        remarks: str = "",
        session: ParkingSession | None = None,
    ) -> dict:
        passage = passage_by_id(passage_id)
        if passage is None:
            raise AppError("Unknown gate passage.")
        lane = "entry" if passage["type"] == "entry" else "exit"
        mode = get_settings().gate_mode
        if mode == "mock":
            result = {"ok": True, "mode": "mock", "lane": lane, "status": 200, "body": "mock-ok", "error": None}
            self._record(db, session, lane, passage_id, remarks, "done", json.dumps(result))
            return result
        if mode == "agent":
            command = self._enqueue(db, session, lane, passage_id, remarks)
            return {
                "ok": True,
                "mode": "agent",
                "lane": lane,
                "queued": True,
                "command_id": command.id,
                "status": None,
                "body": None,
                "error": None,
            }
        result = self._post_live(passage_id, remarks)
        self._record(
            db,
            session,
            lane,
            passage_id,
            remarks,
            "done" if result["ok"] else "failed",
            json.dumps(result),
        )
        return result

    def control_passage(self, db: Session, passage_id: str, action: str, remarks: str = "") -> dict:
        if action != "open":
            raise AppError("Only open commands are supported.")
        return self.open(db, passage_id, remarks, None)

    def _enqueue(
        self,
        db: Session,
        session: ParkingSession | None,
        lane: str,
        passage_id: str,
        remarks: str,
    ) -> GateOpenCommand:
        existing = (
            db.query(GateOpenCommand)
            .filter(
                GateOpenCommand.passage_id == passage_id,
                GateOpenCommand.status == "pending",
                GateOpenCommand.parking_session_id == (session.id if session else None),
            )
            .first()
        )
        if existing:
            return existing
        command = GateOpenCommand(
            parking_session_id=session.id if session else None,
            lane=lane,
            action="open",
            passage_id=passage_id,
            remarks=remarks,
            status="pending",
        )
        db.add(command)
        db.commit()
        db.refresh(command)
        return command

    def _record(
        self,
        db: Session,
        session: ParkingSession | None,
        lane: str,
        passage_id: str,
        remarks: str,
        status: str,
        response: str,
    ) -> None:
        db.add(
            GateOpenCommand(
                parking_session_id=session.id if session else None,
                lane=lane,
                action="open",
                passage_id=passage_id,
                remarks=remarks,
                status=status,
                attempts=1,
                response=response,
                claimed_at=utcnow(),
                finished_at=utcnow(),
            )
        )
        db.commit()

    def _post_live(self, passage_id: str, remarks: str) -> dict:
        settings = get_settings()
        try:
            response = httpx.post(
                f"{settings.gate_base_url.rstrip('/')}/client/gateControl",
                data={
                    "ctrl": settings.gate_ctrl,
                    "passageId": passage_id,
                    "operator": settings.gate_operator,
                    "remarks": remarks,
                },
                timeout=settings.gate_timeout,
            )
            return {
                "ok": response.is_success,
                "mode": "live",
                "lane": passage_by_id(passage_id)["type"] if passage_by_id(passage_id) else "exit",
                "status": response.status_code,
                "body": response.text,
                "error": None if response.is_success else response.text,
            }
        except httpx.HTTPError as exc:
            return {"ok": False, "mode": "live", "lane": "exit", "status": None, "body": None, "error": str(exc)}


class ParkingOps:
    def __init__(self) -> None:
        self.gates = GateControl()
        self.fees = FeeCalculator()
        self.refresh_fee = RefreshPendingFee(self.fees)

    def create_parked(
        self,
        db: Session,
        plate: str,
        actor: User | None,
        source: str,
        passage_id: str | None,
        open_gate: bool,
    ) -> ParkingSession:
        plate = normalize_plate(plate)
        if not plate:
            raise AppError("A plate number is required.")
        if parked_session_for_plate(db, plate):
            raise AppError("This plate is already parked.")
        subscription = valid_subscription(db, plate)
        session = ParkingSession(
            public_token=new_token(30)[:40],
            plate_number=plate,
            entered_at=utcnow(),
            currency=get_settings().parking_currency,
            status="parked",
            vehicle_subscription_id=subscription.id if subscription else None,
            entry_opened_by=actor.id if actor else None,
            entry_open_source=source,
            entry_passage_id=passage_id,
        )
        db.add(session)
        db.commit()
        db.refresh(session)
        if open_gate and passage_id:
            result = self.gates.open(db, passage_id, f"Entry {plate}", session)
            queued = result.get("mode") == "agent" and result.get("queued")
            session.entry_gate_response = json.dumps(result)
            if result.get("ok") and not queued:
                session.entry_gate_opened_at = utcnow()
            db.commit()
            db.refresh(session)
        return session

    def manual_entry(self, db: Session, plate: str, actor: User, passage_id: str) -> ParkingSession:
        if not allows(actor, "gate.open_entry"):
            raise AppError("Forbidden.", 403)
        if not can_control_passage(actor, passage_id) and not allows(actor, "gate.control_all"):
            if passage_id not in assigned_passage_ids(actor):
                raise AppError("You cannot open this entry gate.", 403)
        passage = passage_by_id(passage_id)
        if passage is None or passage["type"] != "entry":
            raise AppError("Choose a valid entry gate.")
        session = self.create_parked(db, plate, actor, "manual", passage_id, True)
        log_activity(db, actor, "session.manual_entry", "parking_session", session.id, {"plate_number": session.plate_number})
        return session

    def start_exit(self, db: Session, session: ParkingSession, actor: User, passage_id: str) -> ParkingSession:
        if session.status != "parked":
            raise AppError("Only parked vehicles can arrive at the exit.")
        if not allows(actor, "sessions.view") or not allows(actor, "payments.collect"):
            raise AppError("Forbidden.", 403)
        if not can_control_passage(actor, passage_id) and passage_id not in assigned_passage_ids(actor):
            if not allows(actor, "gate.control_all"):
                raise AppError("You cannot start exit at this gate.", 403)
        passage = passage_by_id(passage_id)
        if passage is None or passage["type"] != "exit":
            raise AppError("Choose a valid exit gate.")
        session.exit_passage_id = passage_id
        db.commit()
        subscription = valid_subscription(db, session.plate_number)
        if subscription:
            return self.complete_subscription_exit(db, session, subscription, "subscription")
        exited_at = utcnow()
        session.exited_at = exited_at
        session.amount_cents = self.fees.calculate(db, session.entered_at, exited_at)
        session.status = "pending_payment"
        db.commit()
        db.refresh(session)
        try:
            self.prepare_telebirr(db, session, qr=True)
        except AppError as exc:
            logger.warning("Telebirr kiosk QR order failed session_id=%s message=%s", session.id, exc.message)
        return session

    def complete_subscription_exit(
        self,
        db: Session,
        session: ParkingSession,
        subscription: VehicleSubscription,
        source: str,
    ) -> ParkingSession:
        method = db.query(PaymentMethod).filter(PaymentMethod.code == "subscription").first()
        session.exited_at = utcnow()
        session.amount_cents = 0
        session.status = "paid"
        session.paid_at = utcnow()
        session.vehicle_subscription_id = subscription.id
        session.payment_method_id = method.id if method else None
        db.commit()
        db.refresh(session)
        return self.open_exit_if_auto(db, session, None, source)

    def prepare_telebirr(
        self,
        db: Session,
        session: ParkingSession,
        qr: bool = True,
        force_new_reference: bool = False,
    ) -> ParkingSession:
        self.refresh_fee.handle(db, session)
        db.refresh(session)
        if session.status != "pending_payment":
            raise AppError("This session is not waiting for payment.")
        telebirr = db.query(PaymentMethod).filter(PaymentMethod.code == "telebirr", PaymentMethod.is_active.is_(True)).first()
        if telebirr is None:
            return session
        settings = get_settings()
        if settings.telebirr_mock:
            if not session.merchant_reference:
                session.merchant_reference = f"PK{session.id:08d}"[:20]
            session.receive_code = pay_url(session.public_token)
            session.checkout_url = f"{pay_url(session.public_token)}/return"
            session.prepay_id = session.prepay_id or f"MOCK{session.id}"
            session.chapa_reference = session.prepay_id
        elif qr:
            telebirr_service.initialize_qr(session)
        else:
            telebirr_service.initialize(session, force_new_reference=force_new_reference)
        db.commit()
        db.refresh(session)
        return session

    def collect_cash(
        self,
        db: Session,
        session: ParkingSession,
        actor: User,
        note: str | None,
        payment_method_id: int | None,
    ) -> ParkingSession:
        if not allows(actor, "payments.collect"):
            raise AppError("Forbidden.", 403)
        if not user_may_open_recorded_exit(actor, session):
            raise AppError("You cannot collect cash at this gate.", 403)
        cash_methods = (
            db.query(PaymentMethod)
            .filter(PaymentMethod.driver == "cash", PaymentMethod.is_active.is_(True))
            .all()
        )
        if not cash_methods:
            raise AppError("Cash collection is not available.")
        if payment_method_id is None:
            if len(cash_methods) > 1:
                raise AppError("Choose which cash method was collected.")
            cash = cash_methods[0]
        else:
            cash = next((item for item in cash_methods if item.id == payment_method_id), None)
            if cash is None:
                raise AppError("Choose which cash method was collected.")
        locked = db.query(ParkingSession).filter(ParkingSession.id == session.id).with_for_update().one()
        if locked.status != "pending_payment":
            raise AppError("Only pending exit payments can be collected in cash.")
        locked.status = "paid"
        locked.paid_at = utcnow()
        locked.payment_method_id = cash.id
        locked.collected_by = actor.id
        locked.cash_note = note
        db.commit()
        log_activity(db, actor, "session.cash_collected", "parking_session", locked.id, {"amount_cents": locked.amount_cents})
        return self.open_exit_if_auto(db, locked, actor, "cash")

    def fulfill_telebirr(
        self,
        db: Session,
        session: ParkingSession,
        payment_reference: str | None = None,
    ) -> ParkingSession:
        locked = db.query(ParkingSession).filter(ParkingSession.id == session.id).with_for_update().one()
        if locked.status in {"paid", "gate_opened", "gate_failed"}:
            return locked
        if locked.status != "pending_payment":
            raise AppError("This session cannot be paid.")
        self.refresh_fee.handle(db, locked)
        db.refresh(locked)
        settings = get_settings()
        verification: dict | None = None
        if not settings.telebirr_mock:
            reference = payment_reference or locked.merchant_reference or locked.prepay_id or locked.chapa_reference
            if not reference:
                raise AppError("Missing payment reference for verification.")
            verification = telebirr_service.verify(reference)
            if verification["status"] not in {"SUCCESS", "SUCCESSFUL", "COMPLETED"}:
                raise AppError(f"Payment is not successful yet ({verification['status']}).")
            if verification["amount"] is not None and verification["amount"] != locked.amount_cents:
                raise AppError("Paid amount does not match parking fee.")
            if verification["currency"] is not None and str(verification["currency"]).upper() != str(locked.currency).upper():
                raise AppError("Paid currency does not match parking fee.")
            if (
                verification["merchant_reference"]
                and locked.merchant_reference
                and verification["merchant_reference"] != locked.merchant_reference
            ):
                raise AppError("Merchant reference mismatch.")
            locked.prepay_id = verification["prepay_id"] or locked.prepay_id
            locked.chapa_reference = verification["prepay_id"] or locked.chapa_reference
            locked.merchant_reference = verification["merchant_reference"] or locked.merchant_reference
        method = db.query(PaymentMethod).filter(PaymentMethod.code == "telebirr").first()
        locked.status = "paid"
        locked.paid_at = utcnow()
        locked.payment_method_id = method.id if method else None
        db.commit()
        return self.open_exit_if_auto(db, locked, None, "payment")

    def try_fulfill_telebirr(self, db: Session, session: ParkingSession) -> ParkingSession:
        if session.status != "pending_payment":
            return session
        settings = get_settings()
        if settings.telebirr_mock:
            return session
        reference = session.merchant_reference or session.prepay_id or session.chapa_reference
        if not reference:
            return session
        try:
            session = self.fulfill_telebirr(db, session, reference)
        except AppError as exc:
            if "not successful yet" not in exc.message:
                logger.info("Kiosk payment still pending session_id=%s message=%s", session.id, exc.message)
            db.refresh(session)
        return session

    def open_exit_if_auto(
        self,
        db: Session,
        session: ParkingSession,
        actor: User | None,
        source: str,
    ) -> ParkingSession:
        if not auto_open_enabled(db, session.exit_passage_id):
            return session
        return self.open_exit(db, session, actor, source)

    def open_exit(
        self,
        db: Session,
        session: ParkingSession,
        actor: User | None,
        source: str,
    ) -> ParkingSession:
        if session.paid_at is None:
            raise AppError("The exit gate can open only after payment.")
        passage_id = session.exit_passage_id or get_settings().gate_exit_passage_id
        if not passage_id:
            raise AppError("No exit gate is recorded for this visit.")
        if not session.exit_passage_id:
            session.exit_passage_id = passage_id
        result = self.gates.open(db, passage_id, f"Exit {session.plate_number}", session)
        queued = result.get("mode") == "agent" and result.get("queued")
        session.gate_response = json.dumps(result)
        session.exit_opened_by = actor.id if actor else None
        session.exit_open_source = source
        if queued:
            session.status = "paid"
        elif result.get("ok"):
            session.status = "gate_opened"
            session.gate_opened_at = utcnow()
        else:
            session.status = "gate_failed"
        db.commit()
        db.refresh(session)
        return session

    def retry_gate(
        self,
        db: Session,
        session: ParkingSession,
        actor: User | None,
        source: str = "retry",
    ) -> ParkingSession:
        if session.status not in {"paid", "gate_failed"}:
            raise AppError("The gate can be retried only after payment.")
        return self.open_exit(db, session, actor, source)

    def start_exit_from_anpr(self, db: Session, session: ParkingSession, passage_id: str) -> ParkingSession:
        if session.status != "parked":
            return session
        session.exit_passage_id = passage_id
        db.commit()
        subscription = valid_subscription(db, session.plate_number)
        if not subscription:
            return session
        return self.complete_subscription_exit(db, session, subscription, "anpr")

    def void_session(self, db: Session, session: ParkingSession, actor: User, ip: str | None) -> ParkingSession:
        if not allows(actor, "sessions.manage"):
            raise AppError("Forbidden.", 403)
        if session.status != "pending_payment":
            raise AppError("Only pending payments can be voided.")
        session.status = "voided"
        db.commit()
        log_activity(db, actor, "session.voided", "parking_session", session.id, {"plate_number": session.plate_number}, ip)
        db.refresh(session)
        return session


def today_bounds() -> tuple[datetime, datetime]:
    start, end, _selected = addis_day_bounds(None)
    return start, end


def addis_day_bounds(date_str: str | None) -> tuple[datetime, datetime, str]:
    tz = ZoneInfo(get_settings().parking_timezone)
    today = datetime.now(tz).date().isoformat()
    selected = today
    if date_str:
        try:
            parsed = datetime.strptime(date_str.strip(), "%Y-%m-%d").date()
            if parsed.isoformat() == date_str.strip():
                selected = parsed.isoformat()
        except ValueError:
            selected = today
    start_local = datetime.strptime(selected, "%Y-%m-%d").replace(tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return (
        start_local.astimezone(ZoneInfo("UTC")).replace(tzinfo=None),
        end_local.astimezone(ZoneInfo("UTC")).replace(tzinfo=None),
        selected,
    )


def user_may_use_exit(user: User, passage_id: str) -> bool:
    passage = passage_by_id(passage_id)
    if passage is None or passage["type"] != "exit":
        return False
    return can_control_passage(user, passage_id)


def user_may_open_recorded_exit(user: User, session: ParkingSession) -> bool:
    if allows(user, "gate.control_all"):
        return True
    if session.exit_passage_id:
        return user_may_use_exit(user, session.exit_passage_id)
    return bool(visible_exit_passages(user))


def _split_lanes(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def resolve_anpr_passage(lane: str | None) -> dict | None:
    if lane is None or lane == "":
        return None
    if str(lane).startswith("cam-"):
        return None
    passage = passage_by_id(str(lane))
    if passage is not None:
        return passage
    settings = get_settings()
    if str(lane) in _split_lanes(settings.anpr_entry_lanes):
        return passage_by_id(settings.gate_entry_passage_id)
    if str(lane) in _split_lanes(settings.anpr_exit_lanes):
        return passage_by_id(settings.gate_exit_passage_id)
    return None


def map_anpr_direction(lane: str | None) -> str | None:
    passage = resolve_anpr_passage(lane)
    if passage is not None:
        return passage["type"]
    if lane is None or lane == "":
        return None
    return "unknown"


def exit_passage_id_from_lane(lane: str | None) -> str | None:
    if lane is None or lane == "":
        return None
    passage = passage_by_id(str(lane))
    if passage is not None and passage["type"] == "exit":
        return passage["id"]
    if str(lane) in _split_lanes(get_settings().anpr_exit_lanes):
        fallback = passage_by_id(get_settings().gate_exit_passage_id)
        return fallback["id"] if fallback else None
    return None


def visible_exit_passages(user: User) -> list[dict]:
    exits = passages_of_type("exit")
    if allows(user, "gate.control_all"):
        return exits
    assigned = set(assigned_passage_ids(user))
    return [passage for passage in exits if passage["id"] in assigned]


def visible_entry_passages(user: User) -> list[dict]:
    entries = passages_of_type("entry")
    if allows(user, "gate.control_all"):
        return entries
    assigned = set(assigned_passage_ids(user))
    return [passage for passage in entries if passage["id"] in assigned]


def camera_for_lane(db: Session, lane: str | None) -> AnprCamera | None:
    if not lane:
        return None
    camera = db.query(AnprCamera).filter(AnprCamera.passage_id == lane).first()
    if camera:
        return camera
    if lane.startswith("cam-"):
        try:
            return db.get(AnprCamera, int(lane.split("-", 1)[1]))
        except ValueError:
            return None
    return db.query(AnprCamera).filter(AnprCamera.host == lane).first()


def _find_string(data: Any, key: str) -> str | None:
    if isinstance(data, dict):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
        for nested in data.values():
            found = _find_string(nested, key)
            if found:
                return found
    elif isinstance(data, list):
        for nested in data:
            found = _find_string(nested, key)
            if found:
                return found
    return None


def parse_dahua_event(event: dict) -> dict:
    traffic = event.get("TrafficCar") if isinstance(event.get("TrafficCar"), dict) else {}
    nested = event.get("Object") if isinstance(event.get("Object"), dict) else {}
    plate_node = event.get("Plate") if isinstance(event.get("Plate"), dict) else {}
    plate = None
    for candidate in (
        traffic.get("PlateNumber"),
        plate_node.get("PlateNumber"),
        nested.get("Text"),
        event.get("PlateNumber"),
        _find_string(event, "PlateNumber"),
        _find_string(event, "Text"),
    ):
        if isinstance(candidate, str) and candidate.strip() and candidate.strip().upper() != "UNKNOWN":
            plate = candidate
            break
    lane = None
    for key in ("Lane", "lane", "Channel", "RoadwayNo"):
        if event.get(key) not in (None, ""):
            lane = str(event[key])
            break
    captured_at = None
    if event.get("UTC") is not None:
        seconds = int(event.get("UTC") or 0)
        millis = int(event.get("UTCMS") or 0)
        captured_at = datetime.fromtimestamp(seconds, tz=ZoneInfo("UTC")).replace(tzinfo=None) + timedelta(milliseconds=millis)
    return {"plate_number": plate, "lane": lane, "captured_at": captured_at, "payload": event}


def anpr_event_payload(event: AnprEvent) -> dict:
    captured = event.captured_at or event.created_at
    return {
        "id": event.id,
        "plate_number": event.plate_number,
        "lane": event.lane,
        "direction": event.direction,
        "captured_at": iso_utc(captured),
        "has_snapshot": bool(event.snapshot_path),
        "snapshot_url": f"/api/admin/anpr-captures/{event.id}/snapshot" if event.snapshot_path else None,
    }


def ingest_anpr(db: Session, payload: dict) -> dict:
    settings = get_settings()
    if not settings.anpr_enabled:
        raise AppError("ANPR capture is disabled.", 503)
    parsed = parse_dahua_event(payload["event"]) if isinstance(payload.get("event"), dict) else {}
    plate = normalize_plate(str(payload.get("plate_number") or parsed.get("plate_number") or payload.get("plate") or ""))
    if plate == "UNKNOWN":
        plate = ""
    lane_raw = payload.get("lane") if payload.get("lane") not in (None, "") else parsed.get("lane") or payload.get("passage_id")
    lane = str(lane_raw) if lane_raw not in (None, "") else None
    if not plate:
        raise AppError("Unable to store ANPR event (missing plate).", 422)
    dedupe_key = f"{lane or ''}|{plate}".lower()
    cutoff = utcnow() - timedelta(seconds=settings.anpr_dedupe_seconds)
    duplicate = (
        db.query(AnprEvent)
        .filter(AnprEvent.dedupe_key == dedupe_key, AnprEvent.created_at >= cutoff)
        .first()
    )
    if duplicate:
        return {"ok": True, "stored": False, "duplicate": True, "event": None, "auto_entry": False, "event_id": duplicate.id}
    captured_at = parsed.get("captured_at") or utcnow()
    if payload.get("captured_at"):
        try:
            moment = datetime.fromisoformat(str(payload["captured_at"]).replace("Z", "+00:00"))
            captured_at = moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment
        except ValueError:
            captured_at = parsed.get("captured_at") or utcnow()
    stored_payload = payload.get("payload") if isinstance(payload.get("payload"), dict) else (parsed.get("payload") or payload)
    if isinstance(stored_payload, dict):
        stored_payload = {key: value for key, value in stored_payload.items() if key != "snapshot_base64"}
    event = AnprEvent(
        plate_number=plate,
        lane=lane,
        direction=map_anpr_direction(lane),
        captured_at=captured_at,
        dedupe_key=dedupe_key,
        payload=stored_payload,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    snapshot_b64 = payload.get("snapshot_base64")
    if isinstance(snapshot_b64, str) and snapshot_b64:
        try:
            store_snapshot(db, event, snapshot_b64)
        except (AppError, OSError):
            logger.warning("ANPR snapshot rejected event_id=%s", event.id)
    passage = resolve_anpr_passage(lane)
    auto_entry = False
    ops = ParkingOps()
    if passage and passage["type"] == "exit":
        parked = parked_session_for_plate(db, plate)
        if parked:
            parked.exit_passage_id = passage["id"]
            db.commit()
        if parked and valid_subscription(db, plate) and auto_open_enabled(db, passage["id"]):
            ops.start_exit_from_anpr(db, parked, passage["id"])
            auto_entry = True
    if passage and passage["type"] == "entry":
        existing = parked_session_for_plate(db, plate)
        if existing is None:
            open_gate = auto_open_enabled(db, passage["id"])
            session = ops.create_parked(db, plate, None, "anpr", passage["id"], open_gate)
            event.payload = {**(event.payload or {}), "session_id": session.id}
            db.commit()
            auto_entry = open_gate
    return {
        "ok": True,
        "stored": True,
        "duplicate": False,
        "auto_entry": auto_entry,
        "event_id": event.id,
        "event": anpr_event_payload(event),
    }


def store_snapshot(db: Session, event: AnprEvent, snapshot_base64: str) -> AnprEvent:
    if len(snapshot_base64) > MAX_SNAPSHOT_BASE64:
        raise AppError("Snapshot exceeds the 8 MiB limit.", 413)
    try:
        binary = b64decode(snapshot_base64, validate=True)
    except (Base64Error, ValueError) as exc:
        raise AppError("Snapshot is not valid base64.") from exc
    if len(binary) > MAX_SNAPSHOT_BYTES:
        raise AppError("Snapshot exceeds the 8 MiB limit.", 413)
    if not binary.startswith(b"\xff\xd8") or not binary.endswith(b"\xff\xd9"):
        raise AppError("Snapshot must be a JPEG image.")
    folder = SNAPSHOT_ROOT / utcnow().strftime("%Y/%m/%d")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{event.id}-{new_token(12)}.jpg"
    with path.open("xb") as file:
        file.write(binary)
    event.snapshot_path = str(path)
    try:
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    db.refresh(event)
    return event
