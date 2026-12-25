from datetime import timedelta

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_permission
from app.domain import RefreshPendingFee, iso_utc, normalize_plate
from app.errors import AppError, http_error
from app.models import AnprEvent, ParkingSession, PaymentMethod, User, utcnow
from app.operations import ParkingOps, exit_passage_id_from_lane, visible_exit_passages
from app.passages import passage_name
from app.qr import qr_svg
from app.serializers import session_payload
from app.telebirr import TelebirrPaymentService

router = APIRouter(tags=["kiosk"])
refresh = RefreshPendingFee()
ops = ParkingOps()
telebirr = TelebirrPaymentService()
UNMATCHED_WINDOW_MINUTES = 30


def prepare_kiosk_session(db, session: ParkingSession | None) -> ParkingSession | None:
    if session is None:
        return None
    session = ops.try_fulfill_telebirr(db, session)
    session = refresh.handle(db, session) or session
    if session.status != "pending_payment":
        return session
    method = db.query(PaymentMethod).filter(PaymentMethod.code == "telebirr", PaymentMethod.is_active.is_(True)).first()
    if method is None:
        return session
    if telebirr.is_pay_by_qr_code(session.receive_code):
        return session
    try:
        return ops.prepare_telebirr(db, session, qr=True)
    except AppError:
        db.refresh(session)
        return session


def constrain_kiosk_exit_gate(query, selected_gate_id: str | None, fallback_gate_id: str | None):
    if selected_gate_id is None:
        return query
    match = ParkingSession.exit_passage_id == selected_gate_id
    if fallback_gate_id is not None and selected_gate_id == fallback_gate_id:
        match = match | ParkingSession.exit_passage_id.is_(None) | (ParkingSession.exit_passage_id == "")
    return query.filter(match)


def _current_query(db: Session, gate_id: str | None, fallback_gate_id: str | None = None):
    cutoff = utcnow() - timedelta(minutes=2)
    query = db.query(ParkingSession).filter(
        (ParkingSession.status == "pending_payment")
        | ((ParkingSession.status == "paid") & ParkingSession.gate_opened_at.is_(None))
        | (
            ParkingSession.vehicle_subscription_id.isnot(None)
            & ParkingSession.status.in_(["paid", "gate_opened"])
            & (ParkingSession.exited_at >= cutoff)
        )
    )
    query = constrain_kiosk_exit_gate(query, gate_id, fallback_gate_id)
    return query.order_by(ParkingSession.exited_at.desc(), ParkingSession.id.desc())


def latest_unmatched_gate_id(db: Session, allowed_gate_ids: list[str]) -> str | None:
    if not allowed_gate_ids:
        return None
    since = utcnow() - timedelta(minutes=UNMATCHED_WINDOW_MINUTES)
    events = (
        db.query(AnprEvent)
        .filter(AnprEvent.direction == "exit")
        .filter((AnprEvent.captured_at >= since) | ((AnprEvent.captured_at.is_(None)) & (AnprEvent.created_at >= since)))
        .order_by(AnprEvent.captured_at.desc(), AnprEvent.id.desc())
        .all()
    )
    for event in events:
        gate_id = exit_passage_id_from_lane(event.lane)
        if gate_id is None or gate_id not in allowed_gate_ids or has_current_entrance(db, event.plate_number):
            continue
        return gate_id
    return None


def default_kiosk_gate_id(
    db: Session,
    latest_exit: ParkingSession | None,
    allowed_gate_ids: list[str],
    fallback_gate_id: str | None,
) -> str | None:
    latest_gate_id = latest_exit.exit_passage_id if latest_exit else None
    if latest_gate_id and latest_gate_id in allowed_gate_ids:
        return latest_gate_id
    if latest_exit is not None:
        return fallback_gate_id
    return latest_unmatched_gate_id(db, allowed_gate_ids) or fallback_gate_id


def has_current_entrance(db: Session, plate: str) -> bool:
    normalized = normalize_plate(plate)
    sessions = (
        db.query(ParkingSession)
        .filter(
            (ParkingSession.status.in_(["parked", "pending_payment", "gate_failed"]))
            | ((ParkingSession.status == "paid") & ParkingSession.gate_opened_at.is_(None))
        )
        .all()
    )
    return any(normalize_plate(item.plate_number) == normalized for item in sessions)


def unmatched_payload(event: AnprEvent, gate_id: str | None) -> dict:
    captured = event.captured_at or event.created_at
    return {
        "id": None,
        "public_token": None,
        "plate_number": event.plate_number,
        "entered_at": None,
        "exited_at": iso_utc(captured),
        "duration_minutes": None,
        "duration_label": None,
        "amount_cents": None,
        "amount_formatted": None,
        "currency": "ETB",
        "status": "unmatched",
        "match_status": "unmatched",
        "pay_url": None,
        "receive_code": None,
        "paid_at": None,
        "is_subscriber": False,
        "uses_subscription": False,
        "exit_passage_id": gate_id,
        "exit_passage_name": passage_name(gate_id),
        "lane": event.lane,
    }


def latest_unmatched(db: Session, gate_id: str | None) -> dict | None:
    if not gate_id:
        return None
    since = utcnow() - timedelta(minutes=UNMATCHED_WINDOW_MINUTES)
    events = (
        db.query(AnprEvent)
        .filter(AnprEvent.direction == "exit")
        .filter((AnprEvent.captured_at >= since) | ((AnprEvent.captured_at.is_(None)) & (AnprEvent.created_at >= since)))
        .order_by(AnprEvent.captured_at.desc(), AnprEvent.id.desc())
        .all()
    )
    event = next((item for item in events if exit_passage_id_from_lane(item.lane) == gate_id), None)
    if event is None or has_current_entrance(db, event.plate_number):
        return None
    return unmatched_payload(event, gate_id)


@router.get("/api/qr.svg")
def qr_image(data: str = "") -> Response:
    if not data or len(data) > 512:
        raise http_error("QR payload is required.", 422)
    try:
        svg = qr_svg(data)
    except ValueError as exc:
        raise http_error(str(exc), 422) from exc
    return Response(content=svg, media_type="image/svg+xml")


@router.get("/api/kiosk")
def kiosk(
    gate: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("sessions.view")),
) -> dict:
    exit_gates = visible_exit_passages(user)
    allowed = [item["id"] for item in exit_gates]
    if gate and gate not in allowed:
        raise http_error("Forbidden.", 403)
    fallback = allowed[0] if allowed else None
    latest_query = _current_query(db, None)
    if allowed:
        latest_query = latest_query.filter(
            ParkingSession.exit_passage_id.in_(allowed)
            | ParkingSession.exit_passage_id.is_(None)
            | (ParkingSession.exit_passage_id == "")
        )
    latest_exit = latest_query.first()
    default_gate = default_kiosk_gate_id(db, latest_exit, allowed, fallback)
    selected = gate if gate and gate in allowed else default_gate
    current = _current_query(db, selected, fallback).first()
    if current:
        current = prepare_kiosk_session(db, current)
    unpaid_query = db.query(ParkingSession).filter(ParkingSession.status == "pending_payment")
    unpaid_query = constrain_kiosk_exit_gate(unpaid_query, selected, fallback)
    unpaid = unpaid_query.order_by(ParkingSession.exited_at.desc(), ParkingSession.id.desc()).all()
    unpaid = [
        prepared
        for item in unpaid
        if current is None or item.id != current.id
        for prepared in [prepare_kiosk_session(db, item)]
        if prepared is not None and prepared.status == "pending_payment"
    ]
    unmatched = latest_unmatched(db, selected) if current is None else None
    current_payload = session_payload(current) if current else unmatched
    telebirr_method = db.query(PaymentMethod).filter(PaymentMethod.code == "telebirr", PaymentMethod.is_active.is_(True)).first()
    cash = db.query(PaymentMethod).filter(PaymentMethod.driver == "cash", PaymentMethod.is_active.is_(True)).first()
    selected_gate = next((item for item in exit_gates if item["id"] == selected), None)
    return {
        "current": current_payload,
        "unpaidQueue": [session_payload(item) for item in unpaid],
        "unmatched": unmatched,
        "exitGates": exit_gates,
        "selectedGate": selected,
        "selectedGateName": selected_gate["name"] if selected_gate else None,
        "telebirrAvailable": telebirr_method is not None,
        "cashAvailable": cash is not None,
        "parkingTimezone": "Africa/Addis_Ababa",
    }
