import ipaddress
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session, joinedload, selectinload

from app.access import (
    assigned_passage_ids,
    effective_permissions,
    is_super_admin,
    last_active_super_admin_ids,
    load_user,
    sync_user_access,
    user_access_options,
)
from app.catalog import PERMISSION_MODULES, SYSTEM_ROLES, permission_names
from app.db import get_db
from app.deps import client_ip, require_password_changed, require_permission
from app.config import get_settings
from app.domain import (
    ENTRY_OPEN_LABELS,
    EXIT_OPEN_LABELS,
    FeeCalculator,
    RateService,
    compact_open_label,
    format_amount,
    iso_utc,
    normalize_plate,
)
from app.errors import AppError, http_error
from app.models import (
    ActivityLog,
    AnprCamera,
    AnprEvent,
    AuthSession,
    GateOpenCommand,
    GatePassageAssignment,
    ParkingRateHistory,
    ParkingSession,
    PasswordResetToken,
    PassageAutoOpen,
    PaymentMethod,
    Permission,
    Role,
    SubscriptionPlan,
    User,
    VehicleSubscription,
    utcnow,
)
from app.operations import (
    ParkingOps,
    addis_day_bounds,
    auto_open_enabled,
    exit_passage_id_from_lane,
    today_bounds,
    user_may_open_recorded_exit,
    valid_subscription,
    visible_entry_passages,
    visible_exit_passages,
)
from app.passages import PASSAGES, passage_by_id, passage_name
from app.security import PasswordValue, hash_password
from app.serializers import session_payload, user_payload
from app.audit import log_activity
from app.camera_still import download_camera_still

router = APIRouter(prefix="/api/admin", tags=["admin"])
ops = ParkingOps()
fees = FeeCalculator()
rates = RateService()


def paginate(query, page: int = 1, per_page: int = 20) -> dict:
    page = max(1, page)
    total = query.count()
    offset = (page - 1) * per_page
    items = query.offset(offset).limit(per_page).all() if offset < total else []
    return {"items": items, "page": page, "per_page": per_page, "total": total}


class EntryIn(BaseModel):
    plate_number: str
    passage_id: str


class StartExitIn(BaseModel):
    passage_id: str


class CashIn(BaseModel):
    cash_note: str | None = None
    payment_method_id: int | None = None


class GatesIn(BaseModel):
    entry_passage_id: str | None = None
    exit_passage_id: str | None = None


class RateIn(BaseModel):
    hourly_rate_cents: int = Field(gt=0)
    minimum_cents: int = Field(gt=0)


class PassageOpenIn(BaseModel):
    passage_id: str
    action: str = "open"
    remarks: str | None = None


class AutoOpenIn(BaseModel):
    passage_id: str
    enabled: bool


class CameraIn(BaseModel):
    host: str
    passage_id: str | None = None


class PaymentMethodIn(BaseModel):
    name: str
    is_active: bool | None = None
    is_default: bool | None = None


class PlanIn(BaseModel):
    name: str
    duration_days: int
    price_cents: int
    is_active: bool = True


class SubscriptionIn(BaseModel):
    plate_number: str
    subscription_plan_id: int
    holder_name: str | None = None
    holder_phone: str | None = None
    starts_at: datetime
    ends_at: datetime


class UserIn(BaseModel):
    name: str
    email: EmailStr
    password: PasswordValue | None = None
    is_active: bool = True
    role: str


class AccessIn(BaseModel):
    roles: list[str]
    primary_role: str
    permissions: list[str]


class RoleIn(BaseModel):
    name: str
    permissions: list[str]


class OperatorIn(BaseModel):
    name: str
    email: EmailStr
    password: PasswordValue | None = None
    is_active: bool = True
    passages: list[str]


def _paid_statuses() -> list[str]:
    return ["paid", "gate_opened", "gate_failed"]


def _camera_host(host: str) -> str:
    try:
        return str(ipaddress.IPv4Address(host.strip()))
    except ValueError:
        raise http_error("Enter a valid camera IP address.") from None


def _subscription_bound(value: datetime, end: bool) -> datetime:
    tz = ZoneInfo(get_settings().parking_timezone)
    naive = value.replace(tzinfo=None)
    if naive.hour == 0 and naive.minute == 0 and naive.second == 0 and naive.microsecond == 0:
        local = datetime(naive.year, naive.month, naive.day, 23, 59, 59) if end else datetime(naive.year, naive.month, naive.day)
        return local.replace(tzinfo=tz).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    if value.tzinfo is not None:
        return value.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return naive


def _day_range(start: str | None, end: str | None) -> tuple[datetime, datetime]:
    today = datetime.now(ZoneInfo(get_settings().parking_timezone)).date()
    from_day = datetime.fromisoformat(start).date() if start else today - timedelta(days=7)
    to_day = datetime.fromisoformat(end).date() if end else today
    if from_day > to_day:
        from_day, to_day = to_day, from_day
    range_start = datetime.combine(from_day, datetime.min.time())
    range_end = datetime.combine(to_day + timedelta(days=1), datetime.min.time())
    return range_start, range_end


def _user_names(db: Session, user_ids: set[int | None]) -> dict[int, str]:
    ids = {item for item in user_ids if item}
    if not ids:
        return {}
    return {item.id: item.name for item in db.query(User).filter(User.id.in_(ids)).all()}


def _session_open_labels(session: ParkingSession, names: dict[int, str]) -> dict:
    entry_actor = names.get(session.entry_opened_by) if session.entry_opened_by else None
    exit_actor = names.get(session.exit_opened_by) if session.exit_opened_by else None
    return {
        "entry_open_actor": entry_actor,
        "exit_open_actor": exit_actor,
        "entry_open_label": compact_open_label(entry_actor, session.entry_open_source, ENTRY_OPEN_LABELS),
        "exit_open_label": compact_open_label(exit_actor, session.exit_open_source, EXIT_OPEN_LABELS),
    }


def _exit_desk_items(db: Session, user: User, limit: int | None = None, include_unmatched: bool = True) -> list[dict]:
    window = utcnow() - timedelta(minutes=30)
    recent_exit = (AnprEvent.direction == "exit") & (
        (AnprEvent.captured_at >= window) | (AnprEvent.captured_at.is_(None) & (AnprEvent.created_at >= window))
    )
    exit_plates = select(AnprEvent.plate_number).where(recent_exit)
    events = (
        db.query(AnprEvent)
        .filter(recent_exit)
        .order_by(AnprEvent.captured_at.desc(), AnprEvent.id.desc())
        .all()
    )
    latest_by_plate: dict[str, AnprEvent] = {}
    for event in events:
        latest_by_plate.setdefault(event.plate_number, event)
    sessions = (
        db.query(ParkingSession)
        .options(joinedload(ParkingSession.payment_method))
        .filter(
            or_(
                ParkingSession.status.in_(["pending_payment", "gate_failed"]),
                (ParkingSession.status == "paid") & ParkingSession.gate_opened_at.is_(None),
                (ParkingSession.status == "parked") & ParkingSession.plate_number.in_(exit_plates),
            )
        )
        .order_by(ParkingSession.id.desc())
        .all()
    )
    items: list[dict] = []
    allowed_exits = {item["id"] for item in visible_exit_passages(user)}
    matched_plates: set[str] = set()
    can_collect = user_payload(user)["can"].get("payments.collect", False)
    control_all = user_payload(user)["can"].get("gate.control_all", False)
    for session in sessions:
        event = latest_by_plate.get(session.plate_number)
        detected_passage_id = exit_passage_id_from_lane(event.lane if event else None)
        passage_id = session.exit_passage_id or detected_passage_id
        group_passage_id = detected_passage_id or session.exit_passage_id
        if not control_all:
            if group_passage_id:
                if group_passage_id not in allowed_exits:
                    continue
            elif not allowed_exits:
                continue
        preview = session.amount_cents
        if session.status == "parked":
            preview = 0 if valid_subscription(db, session.plate_number) else fees.calculate(db, session.entered_at, utcnow())
        payload = session_payload(session)
        payload["preview_amount_cents"] = preview
        payload["preview_amount_formatted"] = format_amount(preview, session.currency)
        may_pay = can_collect and user_may_open_recorded_exit(user, session)
        payload["can_start_exit"] = session.status == "parked" and can_collect and bool(allowed_exits)
        payload["can_collect_cash"] = session.status == "pending_payment" and may_pay
        payload["can_pay"] = session.status == "pending_payment" and may_pay
        payload["suggested_exit_passage_id"] = passage_id
        payload["default_exit_passage_id"] = (
            passage_id
            if passage_id and (control_all or passage_id in allowed_exits)
            else next(iter(allowed_exits), None)
        )
        payload["group_passage_id"] = group_passage_id
        payload["detected_exit_gate_name"] = passage_name(detected_passage_id)
        payload["exit_auto_open"] = auto_open_enabled(db, session.exit_passage_id or (event.lane if event else None))
        payload["is_subscriber"] = bool(valid_subscription(db, session.plate_number) or session.vehicle_subscription_id)
        payload["snapshot_event_id"] = event.id if event and event.snapshot_path else None
        payload["has_snapshot"] = bool(event and event.snapshot_path)
        payload["captured_at"] = iso_utc(event.captured_at or event.created_at) if event else None
        payload["key"] = f"session-{session.id}"
        matched_plates.add(session.plate_number)
        items.append(payload)
    if include_unmatched:
        from app.api.kiosk import has_current_entrance, unmatched_payload

        for plate, event in latest_by_plate.items():
            if plate in matched_plates or has_current_entrance(db, plate):
                continue
            detected_passage_id = exit_passage_id_from_lane(event.lane)
            if not control_all and (not detected_passage_id or detected_passage_id not in allowed_exits):
                continue
            payload = unmatched_payload(event, detected_passage_id)
            payload["key"] = f"anpr-{event.id}"
            payload["can_start_exit"] = False
            payload["can_collect_cash"] = False
            payload["can_pay"] = False
            payload["snapshot_event_id"] = event.id if event.snapshot_path else None
            payload["has_snapshot"] = bool(event.snapshot_path)
            payload["captured_at"] = iso_utc(event.captured_at or event.created_at)
            payload["preview_amount_formatted"] = "—"
            payload["group_passage_id"] = detected_passage_id
            payload["detected_exit_gate_name"] = passage_name(detected_passage_id)
            payload["default_exit_passage_id"] = detected_passage_id
            payload["exit_auto_open"] = False
            items.append(payload)
    rank = {"pending_payment": 0, "gate_failed": 1, "paid": 2, "parked": 3, "unmatched": 4}
    items.sort(key=lambda item: (rank.get(item["status"], 5), item.get("captured_at") or item.get("exited_at") or item.get("entered_at") or ""))
    if limit is not None:
        items = items[:limit]
    return items


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), user: User = Depends(require_permission("dashboard.view"))) -> dict:
    start, _end = today_bounds()
    stats: dict = {}
    payload_user = user_payload(user)
    if "sessions.view" in payload_user["permissions"] or is_super_admin(user):
        stats["parked"] = db.query(ParkingSession).filter(ParkingSession.status == "parked").count()
        stats["pending_payment"] = db.query(ParkingSession).filter(ParkingSession.status == "pending_payment").count()
        stats["entries_today"] = db.query(ParkingSession).filter(ParkingSession.entered_at >= start).count()
        stats["subscribers_inside"] = (
            db.query(ParkingSession)
            .filter(ParkingSession.status == "parked", ParkingSession.vehicle_subscription_id.isnot(None))
            .count()
        )
    if payload_user["can"].get("gate.view"):
        stats["gate_failed_today"] = (
            db.query(ParkingSession)
            .filter(ParkingSession.status == "gate_failed", ParkingSession.updated_at >= start)
            .count()
        )
    if payload_user["can"].get("reports.view"):
        revenue_rows = db.execute(
            select(PaymentMethod.driver, func.sum(ParkingSession.amount_cents))
            .select_from(ParkingSession)
            .outerjoin(PaymentMethod, ParkingSession.payment_method_id == PaymentMethod.id)
            .where(
                ParkingSession.status.in_(_paid_statuses()),
                ParkingSession.paid_at >= start,
                ParkingSession.amount_cents.isnot(None),
            )
            .group_by(PaymentMethod.driver)
        ).all()
        totals = {driver: amount for driver, amount in revenue_rows}
        stats["revenue_today_cents"] = sum(totals.values())
        stats["cash_today_cents"] = totals.get("cash", 0)
        stats["telebirr_today_cents"] = totals.get("telebirr", 0)
        stats["currency"] = rates.current(db).currency
    parked = (
        db.query(ParkingSession)
        .options(joinedload(ParkingSession.payment_method))
        .filter(ParkingSession.status == "parked")
        .order_by(ParkingSession.entered_at.desc())
        .limit(6)
        .all()
        if payload_user["can"].get("sessions.view")
        else []
    )
    recent = (
        db.query(ParkingSession)
        .options(joinedload(ParkingSession.payment_method))
        .filter(ParkingSession.entered_at >= start)
        .order_by(ParkingSession.entered_at.desc())
        .limit(6)
        .all()
        if payload_user["can"].get("sessions.view")
        else []
    )
    exits = visible_exit_passages(user)
    today = datetime.now(ZoneInfo(get_settings().parking_timezone)).strftime("%b %d, %Y")
    return {
        "greeting": {
            "name": user.name,
            "role": user.primary_role.name if user.primary_role else "staff",
            "today": today,
        },
        "stats": stats,
        "parkedQueue": [session_payload(item) for item in parked],
        "exitQueue": _exit_desk_items(db, user, limit=6, include_unmatched=False) if payload_user["can"].get("sessions.view") else [],
        "recentEntries": [session_payload(item) for item in recent],
        "kioskGate": exits[0]["id"] if exits else None,
    }


@router.post("/entry")
def manual_entry(
    payload: EntryIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("gate.open_entry")),
) -> dict:
    try:
        session = ops.manual_entry(db, payload.plate_number, user, payload.passage_id)
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    return {"session": session_payload(session)}


@router.get("/parked-vehicles")
def parked_vehicles(
    search: str | None = None,
    page: int = 1,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("sessions.view")),
) -> dict:
    query = db.query(ParkingSession).filter(ParkingSession.status == "parked")
    if search:
        query = query.filter(ParkingSession.plate_number.ilike(f"%{normalize_plate(search)}%"))
    query = query.order_by(ParkingSession.entered_at.desc())
    data = paginate(query, page)
    data["items"] = [session_payload(item) for item in data["items"]]
    return data


@router.get("/recent-entries")
def recent_entries(
    search: str | None = None,
    date: str | None = None,
    page: int = 1,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("sessions.view")),
) -> dict:
    start, end, selected = addis_day_bounds(date)
    today = addis_day_bounds(None)[2]
    query = db.query(ParkingSession).filter(ParkingSession.entered_at >= start, ParkingSession.entered_at < end)
    if search:
        query = query.filter(ParkingSession.plate_number.ilike(f"%{normalize_plate(search)}%"))
    data = paginate(query.order_by(ParkingSession.entered_at.desc(), ParkingSession.id.desc()), page)
    data["items"] = [session_payload(item) for item in data["items"]]
    data["filters"] = {"search": search, "date": selected, "today": today}
    return data


@router.get("/exit-desk")
def exit_desk(db: Session = Depends(get_db), user: User = Depends(require_permission("sessions.view"))) -> dict:
    cash_methods = db.query(PaymentMethod).filter(PaymentMethod.driver == "cash", PaymentMethod.is_active.is_(True)).all()
    can = user_payload(user)["can"]
    return {
        "vehicles": _exit_desk_items(db, user),
        "entryGates": visible_entry_passages(user) if can.get("gate.open_entry") else [],
        "exitGates": visible_exit_passages(user),
        "canSwitchGates": can.get("gate.control_all", False),
        "canCollectCash": can.get("payments.collect", False) and bool(cash_methods),
        "canPay": can.get("payments.collect", False)
        and (bool(cash_methods) or db.query(PaymentMethod).filter(PaymentMethod.code == "telebirr", PaymentMethod.is_active.is_(True)).first() is not None),
        "cashMethods": [{"id": item.id, "name": item.name} for item in cash_methods],
        "telebirrAvailable": db.query(PaymentMethod).filter(PaymentMethod.code == "telebirr", PaymentMethod.is_active.is_(True)).first() is not None,
        "cashAvailable": bool(cash_methods),
    }


@router.get("/parking-sessions")
def sessions_index(
    search: str | None = None,
    tab: str = "inside",
    status: str | None = None,
    page: int = 1,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("sessions.view")),
) -> dict:
    query = db.query(ParkingSession).options(joinedload(ParkingSession.payment_method))
    statuses = [item for item in (status or "").split(",") if item]
    allowed_statuses = {"parked", "pending_payment", "paid", "gate_opened", "gate_failed", "voided", "expired"}
    statuses = [item for item in statuses if item in allowed_statuses]
    if statuses:
        query = query.filter(ParkingSession.status.in_(statuses))
    elif tab == "inside":
        query = query.filter(ParkingSession.status == "parked")
    elif tab == "exit":
        query = query.filter(ParkingSession.status.in_(["pending_payment", "paid", "gate_failed"]))
    elif tab == "history":
        query = query.filter(ParkingSession.status.in_(["gate_opened", "voided", "expired"]))
    if search:
        query = query.filter(ParkingSession.plate_number.ilike(f"%{normalize_plate(search)}%"))
    data = paginate(query.order_by(ParkingSession.id.desc()), page)
    can_collect = user_payload(user)["can"].get("payments.collect", False)
    names = _user_names(db, {item.entry_opened_by for item in data["items"]} | {item.exit_opened_by for item in data["items"]})
    rows = []
    for item in data["items"]:
        payload = session_payload(item)
        payload.update(_session_open_labels(item, names))
        payload["is_subscriber"] = bool(item.vehicle_subscription_id or valid_subscription(db, item.plate_number))
        payload["can_collect_cash"] = item.status == "pending_payment" and can_collect and user_may_open_recorded_exit(user, item)
        rows.append(payload)
    data["items"] = rows
    data["statuses"] = sorted(allowed_statuses)
    entry_gates = visible_entry_passages(user)
    data["canManualEntry"] = user_payload(user)["can"].get("gate.open_entry", False) and bool(entry_gates)
    data["canCollectCash"] = can_collect
    data["entryGates"] = entry_gates
    data["defaultEntryPassageId"] = entry_gates[0]["id"] if entry_gates else None
    data["cashMethods"] = [
        {"id": item.id, "name": item.name}
        for item in db.query(PaymentMethod).filter(PaymentMethod.driver == "cash", PaymentMethod.is_active.is_(True)).all()
    ]
    data["filters"] = {"search": search, "tab": tab, "status": status}
    return data


@router.get("/parking-sessions/{session_id}")
def session_show(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("sessions.view")),
) -> dict:
    session = (
        db.query(ParkingSession)
        .options(
            joinedload(ParkingSession.payment_method),
            joinedload(ParkingSession.vehicle_subscription).joinedload(VehicleSubscription.plan),
        )
        .filter(ParkingSession.id == session_id)
        .first()
    )
    if session is None:
        raise http_error("Session not found.", 404)
    history = (
        db.query(ParkingSession)
        .filter(ParkingSession.plate_number == session.plate_number, ParkingSession.id != session.id)
        .order_by(ParkingSession.id.desc())
        .limit(10)
        .all()
    )
    events = (
        db.query(AnprEvent)
        .filter(AnprEvent.plate_number == session.plate_number)
        .order_by(AnprEvent.captured_at.desc(), AnprEvent.id.desc())
        .limit(8)
        .all()
    )
    collector = db.get(User, session.collected_by) if session.collected_by else None
    names = _user_names(db, {session.entry_opened_by, session.exit_opened_by, session.collected_by})
    payload = session_payload(session)
    payload.update(_session_open_labels(session, names))
    payload["collected_by_name"] = collector.name if collector else None
    pass_record = session.vehicle_subscription or valid_subscription(db, session.plate_number)
    payload["is_subscriber"] = bool(pass_record or session.vehicle_subscription_id)
    payload["subscription_plan"] = pass_record.plan.name if pass_record and pass_record.plan else None
    payload["subscription_holder"] = pass_record.holder_name if pass_record else None
    payload["subscription_starts_at"] = iso_utc(pass_record.starts_at) if pass_record else None
    payload["subscription_ends_at"] = iso_utc(pass_record.ends_at) if pass_record else None
    return {
        "session": payload,
        "history": [session_payload(item) for item in history],
        "anpr": [
            {
                "id": item.id,
                "lane": item.lane,
                "direction": item.direction,
                "captured_at": iso_utc(item.captured_at),
                "has_snapshot": bool(item.snapshot_path),
            }
            for item in events
        ],
        "canManage": user_payload(user)["can"].get("sessions.manage", False),
        "canCollectCash": (
            user_payload(user)["can"].get("payments.collect", False)
            and session.status == "pending_payment"
            and user_may_open_recorded_exit(user, session)
            and db.query(PaymentMethod).filter(PaymentMethod.driver == "cash", PaymentMethod.is_active.is_(True)).first() is not None
        ),
        "passages": PASSAGES,
        "cashMethods": [
            {"id": item.id, "name": item.name}
            for item in db.query(PaymentMethod).filter(PaymentMethod.driver == "cash", PaymentMethod.is_active.is_(True)).order_by(PaymentMethod.sort_order).all()
        ],
    }


@router.post("/parking-sessions/{session_id}/start-exit")
def start_exit(
    session_id: int,
    payload: StartExitIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_password_changed),
) -> dict:
    session = db.get(ParkingSession, session_id)
    if session is None:
        raise http_error("Session not found.", 404)
    try:
        session = ops.start_exit(db, session, user, payload.passage_id)
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    return {"session": session_payload(session)}


@router.put("/parking-sessions/{session_id}/gates")
def update_gates(
    session_id: int,
    payload: GatesIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("sessions.manage")),
) -> dict:
    session = db.get(ParkingSession, session_id)
    if session is None:
        raise http_error("Session not found.", 404)
    entry_id = payload.entry_passage_id or None
    exit_id = payload.exit_passage_id or None
    if entry_id:
        entry = passage_by_id(entry_id)
        if entry is None or entry["type"] != "entry":
            raise http_error("Choose a configured entry gate.", 422)
    if exit_id:
        exit_passage = passage_by_id(exit_id)
        if exit_passage is None or exit_passage["type"] != "exit":
            raise http_error("Choose a configured exit gate.", 422)
    before_entry = passage_name(session.entry_passage_id)
    before_exit = passage_name(session.exit_passage_id)
    session.entry_passage_id = entry_id
    session.exit_passage_id = exit_id
    db.commit()
    db.refresh(session)
    log_activity(
        db,
        user,
        "session.gates_corrected",
        "parking_session",
        session.id,
        {
            "plate_number": session.plate_number,
            "entry_gate_from": before_entry,
            "entry_gate_to": passage_name(session.entry_passage_id),
            "exit_gate_from": before_exit,
            "exit_gate_to": passage_name(session.exit_passage_id),
        },
        client_ip(request),
    )
    return {"session": session_payload(session)}


@router.post("/parking-sessions/{session_id}/void")
def void_session(
    session_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("sessions.manage")),
) -> dict:
    session = db.get(ParkingSession, session_id)
    if session is None:
        raise http_error("Session not found.", 404)
    try:
        session = ops.void_session(db, session, user, client_ip(request))
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    return {"session": session_payload(session)}


@router.post("/parking-sessions/{session_id}/retry-gate")
def retry_gate(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("sessions.manage")),
) -> dict:
    session = db.get(ParkingSession, session_id)
    if session is None:
        raise http_error("Session not found.", 404)
    try:
        session = ops.retry_gate(db, session, user)
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    return {"session": session_payload(session)}


@router.post("/parking-sessions/{session_id}/collect-cash")
def collect_cash(
    session_id: int,
    payload: CashIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("payments.collect")),
) -> dict:
    session = db.get(ParkingSession, session_id)
    if session is None:
        raise http_error("Session not found.", 404)
    try:
        session = ops.collect_cash(db, session, user, payload.cash_note, payload.payment_method_id)
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    return {"session": session_payload(session)}


@router.post("/parking-sessions/{session_id}/prepare-telebirr")
def prepare_telebirr(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("payments.collect")),
) -> dict:
    session = db.get(ParkingSession, session_id)
    if session is None:
        raise http_error("Session not found.", 404)
    if not user_may_open_recorded_exit(user, session):
        raise http_error("Forbidden.", 403)
    try:
        session = ops.prepare_telebirr(db, session, qr=True)
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    return {"session": session_payload(session)}


@router.get("/rates")
def rates_index(page: int = 1, db: Session = Depends(get_db), user: User = Depends(require_permission("rates.manage"))) -> dict:
    rate = rates.current(db)
    history = paginate(db.query(ParkingRateHistory).order_by(ParkingRateHistory.id.desc()), page)
    history["items"] = [
        {
            "id": item.id,
            "hourly_rate_cents": item.hourly_rate_cents,
            "minimum_cents": item.minimum_cents,
            "created_at": iso_utc(item.created_at),
        }
        for item in history["items"]
    ]
    return {
        "rate": {
            "hourly_rate_cents": rate.hourly_rate_cents,
            "minimum_cents": rate.minimum_cents,
            "currency": rate.currency,
        },
        "history": history,
        "previews": {str(minutes): fees.preview(db, minutes) for minutes in (30, 60, 90, 150)},
    }


@router.post("/rates")
def rates_update(payload: RateIn, db: Session = Depends(get_db), user: User = Depends(require_permission("rates.manage"))) -> dict:
    rate = rates.update(db, payload.hourly_rate_cents, payload.minimum_cents, user)
    log_activity(db, user, "parking_rate.updated", "parking_rate", rate.id, payload.model_dump())
    return {"rate": {"hourly_rate_cents": rate.hourly_rate_cents, "minimum_cents": rate.minimum_cents}}


@router.get("/payments")
def payments_index(db: Session = Depends(get_db), user: User = Depends(require_permission("payments.manage"))) -> dict:
    methods = db.query(PaymentMethod).order_by(PaymentMethod.sort_order).all()
    return {
        "methods": [
            {
                "id": item.id,
                "code": item.code,
                "name": item.name,
                "driver": item.driver,
                "is_active": item.is_active,
                "is_default": item.is_default,
                "locked": item.driver == "subscription",
                "can_rename": item.driver != "subscription",
            }
            for item in methods
        ]
    }


@router.post("/payments")
def payments_store(payload: PaymentMethodIn, db: Session = Depends(get_db), user: User = Depends(require_permission("payments.manage"))) -> dict:
    code = payload.name.lower().replace(" ", "-")[:32]
    if db.query(PaymentMethod).filter(PaymentMethod.code == code).first():
        raise http_error("That payment method already exists.")
    method = PaymentMethod(code=code, name=payload.name, driver="cash", is_active=True, is_default=False, sort_order=10)
    db.add(method)
    db.commit()
    return {"ok": True}


@router.post("/payments/{method_id}")
def payments_update(
    method_id: int,
    payload: PaymentMethodIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("payments.manage")),
) -> dict:
    method = db.get(PaymentMethod, method_id)
    if method is None:
        raise http_error("Payment method not found.", 404)
    if method.driver == "subscription":
        raise http_error("The subscription method is locked.")
    if payload.is_active is False and method.driver in {"telebirr", "cash"}:
        others = (
            db.query(PaymentMethod)
            .filter(
                PaymentMethod.id != method.id,
                PaymentMethod.is_active.is_(True),
                PaymentMethod.driver.in_(["telebirr", "cash"]),
            )
            .count()
        )
        if others == 0:
            raise http_error("Keep at least one checkout method active.")
    method.name = payload.name
    if payload.is_active is not None:
        method.is_active = payload.is_active
    if payload.is_default:
        db.query(PaymentMethod).update({PaymentMethod.is_default: False})
        method.is_default = True
    db.commit()
    return {"ok": True}


@router.get("/barrier-control")
def barrier_index(db: Session = Depends(get_db), user: User = Depends(require_permission("gate.view"))) -> dict:
    control_all = user_payload(user)["can"].get("gate.control_all")
    assigned = set(assigned_passage_ids(user))
    passages = PASSAGES if control_all else [item for item in PASSAGES if item["id"] in assigned]
    command_query = db.query(GateOpenCommand)
    if not control_all:
        command_query = command_query.filter(GateOpenCommand.passage_id.in_(assigned))
    commands = command_query.order_by(GateOpenCommand.id.desc()).limit(30).all()
    cameras = {camera.passage_id: camera.id for camera in db.query(AnprCamera).all() if camera.passage_id}
    return {
        "passages": [{**item, "camera_id": cameras.get(item["id"]), "auto_open": auto_open_enabled(db, item["id"])} for item in passages],
        "commands": [
            {
                "id": item.id,
                "passage_id": item.passage_id,
                "passage_name": passage_name(item.passage_id),
                "status": item.status,
                "lane": item.lane,
                "remarks": item.remarks,
            }
            for item in commands
        ],
        "canManage": user_payload(user)["can"].get("gate.manage", False),
    }


@router.post("/barrier-control/passage")
def barrier_open(
    payload: PassageOpenIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("gate.view")),
) -> dict:
    if payload.action != "open":
        raise http_error("Only open commands are supported.")
    if not user_payload(user)["can"].get("gate.control_all") and payload.passage_id not in assigned_passage_ids(user):
        raise http_error("Forbidden.", 403)
    try:
        result = ops.gates.control_passage(db, payload.passage_id, payload.action, payload.remarks or f"Staff {user.name}")
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    log_activity(db, user, "gate.passage_opened", "gate", None, {"passage_id": payload.passage_id, "passage_name": passage_name(payload.passage_id)})
    return result


@router.post("/barrier-control/{command_id}/requeue")
def barrier_requeue(
    command_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("gate.manage")),
) -> dict:
    command = db.get(GateOpenCommand, command_id)
    if command is None:
        raise http_error("Command not found.", 404)
    if not user_payload(user)["can"].get("gate.control_all") and command.passage_id not in assigned_passage_ids(user):
        raise http_error("Forbidden.", 403)
    requeued = db.execute(
        update(GateOpenCommand)
        .where(GateOpenCommand.id == command_id, GateOpenCommand.status.in_(["done", "failed"]))
        .values(status="pending", claimed_at=None, finished_at=None)
    )
    if requeued.rowcount != 1:
        raise http_error("Only completed or failed commands can be requeued.", 409)
    db.commit()
    return {"ok": True}


@router.get("/settings")
def settings_index(db: Session = Depends(get_db), user: User = Depends(require_permission("settings.manage"))) -> dict:
    cameras = db.query(AnprCamera).order_by(AnprCamera.id).all()
    flags = {item.passage_id: item.enabled for item in db.query(PassageAutoOpen).all()}
    settings = get_settings()
    return {
        "gateMode": settings.gate_mode,
        "anprEnabled": settings.anpr_enabled,
        "cameras": [
            {"id": item.id, "host": item.host, "passage_id": item.passage_id, "passage_name": passage_name(item.passage_id)}
            for item in cameras
        ],
        "passages": [{**item, "auto_open": flags.get(item["id"], False)} for item in PASSAGES],
    }


@router.post("/settings/anpr-auto-entry")
def settings_auto_open(
    payload: AutoOpenIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings.manage")),
) -> dict:
    if passage_by_id(payload.passage_id) is None:
        raise http_error("Unknown passage.")
    row = db.get(PassageAutoOpen, payload.passage_id)
    if row is None:
        row = PassageAutoOpen(passage_id=payload.passage_id, enabled=payload.enabled)
        db.add(row)
    else:
        row.enabled = payload.enabled
    db.commit()
    return {"ok": True}


@router.post("/settings/cameras")
def cameras_store(payload: CameraIn, db: Session = Depends(get_db), user: User = Depends(require_permission("settings.manage"))) -> dict:
    host = _camera_host(payload.host)
    if db.query(AnprCamera).filter(AnprCamera.host == host).first():
        raise http_error("That camera IP is already saved.")
    if payload.passage_id and db.query(AnprCamera).filter(AnprCamera.passage_id == payload.passage_id).first():
        raise http_error("That gate already has a camera.")
    db.add(AnprCamera(host=host, passage_id=payload.passage_id))
    db.commit()
    return {"ok": True}


@router.put("/settings/cameras/{camera_id}")
def cameras_update(
    camera_id: int,
    payload: CameraIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings.manage")),
) -> dict:
    camera = db.get(AnprCamera, camera_id)
    if camera is None:
        raise http_error("Camera not found.", 404)
    host = _camera_host(payload.host)
    if db.query(AnprCamera).filter(AnprCamera.host == host, AnprCamera.id != camera.id).first():
        raise http_error("That camera IP is already saved.")
    if payload.passage_id and db.query(AnprCamera).filter(AnprCamera.passage_id == payload.passage_id, AnprCamera.id != camera.id).first():
        raise http_error("That gate already has a camera.")
    camera.host = host
    camera.passage_id = payload.passage_id
    db.commit()
    return {"ok": True}


def _jpeg_still(jpeg: bytes | None) -> Response:
    if jpeg is None:
        raise http_error("Camera still is unavailable.", 503)
    return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store, private"})


@router.get("/settings/cameras/{camera_id}/snapshot")
def camera_snapshot(
    camera_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings.manage")),
) -> Response:
    camera = db.get(AnprCamera, camera_id)
    if camera is None:
        raise http_error("Camera not found.", 404)
    return _jpeg_still(download_camera_still(camera.host))


@router.get("/barrier-control/cameras/{passage_id}/snapshot")
def gate_camera_snapshot(
    passage_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("gate.view")),
) -> Response:
    camera = db.query(AnprCamera).filter(AnprCamera.passage_id == passage_id).first()
    if camera is None:
        raise http_error("Camera not found.", 404)
    return _jpeg_still(download_camera_still(camera.host))


@router.delete("/settings/cameras/{camera_id}")
def cameras_destroy(
    camera_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings.manage")),
) -> dict:
    camera = db.get(AnprCamera, camera_id)
    if camera is None:
        raise http_error("Camera not found.", 404)
    db.delete(camera)
    db.commit()
    return {"ok": True}


@router.get("/anpr-captures")
def anpr_index(
    search: str | None = None,
    lane: str | None = None,
    page: int = 1,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("anpr.view")),
) -> dict:
    query = db.query(AnprEvent)
    if search:
        query = query.filter(AnprEvent.plate_number.ilike(f"%{normalize_plate(search)}%"))
    if lane:
        query = query.filter(AnprEvent.lane.ilike(f"%{lane}%"))
    data = paginate(query.order_by(AnprEvent.id.desc()), page, 24)
    data["items"] = [
        {
            "id": item.id,
            "plate_number": item.plate_number,
            "lane": item.lane,
            "direction": item.direction,
            "captured_at": iso_utc(item.captured_at),
            "has_snapshot": bool(item.snapshot_path),
        }
        for item in data["items"]
    ]
    data["canManage"] = user_payload(user)["can"].get("anpr.manage", False)
    data["lanes"] = sorted(row[0] for row in db.query(AnprEvent.lane).filter(AnprEvent.lane.isnot(None), AnprEvent.lane != "").distinct().all() if row[0])
    data["filters"] = {"search": search, "lane": lane}
    return data


@router.get("/anpr-captures/{event_id}/snapshot")
def anpr_snapshot(
    event_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_password_changed),
):
    if not (user_payload(user)["can"].get("anpr.view") or user_payload(user)["can"].get("sessions.view")):
        raise http_error("Forbidden.", 403)
    event = db.get(AnprEvent, event_id)
    if event is None or not event.snapshot_path:
        raise http_error("Snapshot not found.", 404)
    return FileResponse(event.snapshot_path, media_type="image/jpeg")


@router.delete("/anpr-captures/{event_id}")
def anpr_destroy(
    event_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("anpr.manage")),
) -> dict:
    event = db.get(AnprEvent, event_id)
    if event is None:
        raise http_error("Capture not found.", 404)
    db.delete(event)
    db.commit()
    return {"ok": True}


@router.get("/subscriptions")
def subscriptions_index(
    search: str | None = None,
    page: int = 1,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("subscriptions.view")),
) -> dict:
    query = db.query(VehicleSubscription).options(joinedload(VehicleSubscription.plan))
    if search:
        query = query.filter(VehicleSubscription.plate_number.ilike(f"%{normalize_plate(search)}%"))
    data = paginate(query.order_by(VehicleSubscription.id.desc()), page)
    issuer_ids = {item.issued_by for item in data["items"]}
    issuers = _user_names(db, issuer_ids)
    plans = db.query(SubscriptionPlan).filter(SubscriptionPlan.is_active.is_(True)).order_by(SubscriptionPlan.duration_days).all()
    rows = [
        {
            "id": item.id,
            "plate_number": item.plate_number,
            "plan": item.plan.name if item.plan else None,
            "status": item.status,
            "holder_name": item.holder_name,
            "holder_phone": item.holder_phone,
            "starts_at": iso_utc(item.starts_at),
            "ends_at": iso_utc(item.ends_at),
            "price_cents": item.price_cents,
            "price_formatted": format_amount(item.price_cents, item.currency),
            "issued_by": issuers.get(item.issued_by) if item.issued_by else None,
        }
        for item in data["items"]
    ]
    return {
        "subscriptions": rows,
        "items": rows,
        "page": data["page"],
        "per_page": data["per_page"],
        "total": data["total"],
        "plans": [{"id": item.id, "name": item.name, "duration_days": item.duration_days, "price_cents": item.price_cents} for item in plans],
        "canManage": user_payload(user)["can"].get("subscriptions.manage", False),
    }


@router.post("/subscriptions")
def subscriptions_store(
    payload: SubscriptionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("subscriptions.manage")),
) -> dict:
    plate = normalize_plate(payload.plate_number)
    valid_subscription(db, plate)
    if db.query(VehicleSubscription).filter(VehicleSubscription.plate_number == plate, VehicleSubscription.status == "active").first():
        raise http_error("This plate already has an active pass.")
    plan = db.get(SubscriptionPlan, payload.subscription_plan_id)
    if plan is None or not plan.is_active:
        raise http_error("Choose an active plan.")
    starts = _subscription_bound(payload.starts_at, False)
    ends = _subscription_bound(payload.ends_at, True)
    if ends < starts:
        raise http_error("The end date must be after the start date.")
    today = datetime.now(ZoneInfo(get_settings().parking_timezone)).date()
    if ends.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(get_settings().parking_timezone)).date() < today:
        raise http_error("The end date has already passed.")
    item = VehicleSubscription(
        plate_number=plate,
        subscription_plan_id=plan.id,
        starts_at=starts,
        ends_at=ends,
        status="active",
        holder_name=payload.holder_name,
        holder_phone=payload.holder_phone,
        price_cents=plan.price_cents,
        issued_by=user.id,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    log_activity(db, user, "subscription.issued", "vehicle_subscription", item.id, {"plate_number": plate, "price_cents": plan.price_cents})
    return {"ok": True}


@router.post("/subscriptions/{subscription_id}/renew")
def subscriptions_renew(
    subscription_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("subscriptions.manage")),
) -> dict:
    item = db.get(VehicleSubscription, subscription_id)
    if item is None:
        raise http_error("Subscription not found.", 404)
    if item.status == "cancelled":
        raise http_error("Cancelled passes cannot be renewed.")
    plan = item.plan
    now = utcnow()
    currently_valid = item.status == "active" and item.starts_at <= now <= item.ends_at
    if currently_valid:
        item.ends_at = item.ends_at + timedelta(days=plan.duration_days)
    else:
        item.starts_at = now
        item.ends_at = now + timedelta(days=plan.duration_days)
    item.status = "active"
    item.price_cents = plan.price_cents
    item.issued_by = user.id
    db.commit()
    log_activity(db, user, "subscription.renewed", "vehicle_subscription", item.id, {"plate_number": item.plate_number, "price_cents": plan.price_cents})
    return {"ok": True}


@router.post("/subscriptions/{subscription_id}/cancel")
def subscriptions_cancel(
    subscription_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("subscriptions.manage")),
) -> dict:
    item = db.get(VehicleSubscription, subscription_id)
    if item is None:
        raise http_error("Subscription not found.", 404)
    item.status = "cancelled"
    db.commit()
    return {"ok": True}


@router.get("/subscription-plans")
def plans_index(db: Session = Depends(get_db), user: User = Depends(require_permission("subscriptions.manage"))) -> dict:
    plans = db.query(SubscriptionPlan).order_by(SubscriptionPlan.id).all()
    return {
        "plans": [
            {
                "id": item.id,
                "code": item.code,
                "name": item.name,
                "duration_days": item.duration_days,
                "price_cents": item.price_cents,
                "is_active": item.is_active,
            }
            for item in plans
        ]
    }


@router.post("/subscription-plans")
def plans_store(payload: PlanIn, db: Session = Depends(get_db), user: User = Depends(require_permission("subscriptions.manage"))) -> dict:
    code = payload.name.lower().replace(" ", "-")[:32]
    db.add(SubscriptionPlan(code=code, name=payload.name, duration_days=payload.duration_days, price_cents=payload.price_cents, is_active=payload.is_active))
    db.commit()
    return {"ok": True}


@router.post("/subscription-plans/{plan_id}")
def plans_update(
    plan_id: int,
    payload: PlanIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("subscriptions.manage")),
) -> dict:
    plan = db.get(SubscriptionPlan, plan_id)
    if plan is None:
        raise http_error("Plan not found.", 404)
    plan.name = payload.name
    plan.duration_days = payload.duration_days
    plan.price_cents = payload.price_cents
    plan.is_active = payload.is_active
    db.commit()
    return {"ok": True}


def _audit_action_label(action: str) -> str:
    parts = action.split(".")
    verb = parts[-1] if parts else action
    if len(parts) >= 2 and verb in {"created", "updated", "deleted"}:
        return f"{parts[-2].replace('_', ' ')} {verb}".capitalize()
    suffix = " ".join(parts[1:]) if len(parts) > 1 else action
    return suffix.replace("_", " ").capitalize()


def _audit_subject(item: ActivityLog) -> str:
    properties = item.properties or {}
    plate = properties.get("plate_number")
    if plate:
        return f"Session {plate}"
    if item.subject_type == "parking_rate":
        return "Parking rate"
    if properties.get("name") and str(item.action).startswith("role."):
        return f"Role {properties['name']}"
    if properties.get("email"):
        return str(properties["email"])
    if item.subject_type == "vehicle_subscription" and plate:
        return f"Pass {plate}"
    if item.subject_type:
        return item.subject_type.replace("_", " ")
    return "—"


def _audit_summary(item: ActivityLog) -> str | None:
    properties = item.properties or {}
    parts: list[str] = []
    if properties.get("plate_number"):
        parts.append(f"Plate {properties['plate_number']}")
    if properties.get("passage_name"):
        parts.append(str(properties["passage_name"]))
    elif properties.get("passage_id"):
        parts.append(str(properties["passage_id"]))
    if properties.get("hourly_rate_cents") is not None:
        parts.append(f"{int(properties['hourly_rate_cents']) / 100:.2f} ETB / hour")
    if properties.get("amount_cents") is not None:
        parts.append(f"{int(properties['amount_cents']) / 100:.2f} ETB")
    if properties.get("status"):
        parts.append(str(properties["status"]).replace("_", " "))
    if properties.get("name") and not properties.get("plate_number"):
        parts.append(str(properties["name"]))
    return " · ".join(parts) if parts else None


@router.get("/reports")
def reports_index(
    start: str | None = None,
    end: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("reports.view")),
) -> dict:
    range_start, range_end = _day_range(start, end)
    sessions = (
        db.query(ParkingSession)
        .options(joinedload(ParkingSession.payment_method))
        .filter(ParkingSession.created_at >= range_start, ParkingSession.created_at < range_end)
        .all()
    )
    by_status: dict[str, dict[str, int]] = {}
    revenue = 0
    paid_statuses = set(_paid_statuses())
    for item in sessions:
        row = by_status.setdefault(item.status, {"count": 0, "revenue_cents": 0})
        row["count"] += 1
        if item.status in paid_statuses and item.paid_at and item.amount_cents:
            row["revenue_cents"] += item.amount_cents
            revenue += item.amount_cents
    methods = db.query(PaymentMethod).order_by(PaymentMethod.sort_order).all()
    by_method = []
    for method in methods:
        matched = [
            item
            for item in sessions
            if item.payment_method_id == method.id and item.status in paid_statuses and item.paid_at
        ]
        by_method.append({
            "code": method.code,
            "name": method.name,
            "count": len(matched),
            "revenue_cents": sum(item.amount_cents or 0 for item in matched),
        })
    issued = (
        db.query(VehicleSubscription)
        .filter(VehicleSubscription.created_at >= range_start, VehicleSubscription.created_at < range_end)
        .all()
    )
    renewals = (
        db.query(ActivityLog)
        .filter(
            ActivityLog.action == "subscription.renewed",
            ActivityLog.created_at >= range_start,
            ActivityLog.created_at < range_end,
        )
        .all()
    )
    subscription_revenue = sum(item.price_cents for item in issued) + sum(int((item.properties or {}).get("price_cents") or 0) for item in renewals)
    return {
        "from": range_start.date().isoformat(),
        "to": (range_end - timedelta(days=1)).date().isoformat(),
        "total": len(sessions),
        "revenue_cents": revenue,
        "subscription_revenue_cents": subscription_revenue,
        "subscription_issues": len(issued) + len(renewals),
        "currency": rates.current(db).currency,
        "by_status": {status: row["count"] for status, row in by_status.items()},
        "by_status_rows": [{"status": status, "count": row["count"], "revenue_cents": row["revenue_cents"]} for status, row in by_status.items()],
        "by_method": by_method,
        "canExport": user_payload(user)["can"].get("reports.export", False),
    }


@router.get("/reports/export")
def reports_export(
    start: str | None = None,
    end: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("reports.export")),
):
    range_start, range_end = _day_range(start, end)
    sessions = (
        db.query(ParkingSession)
        .options(joinedload(ParkingSession.payment_method))
        .filter(ParkingSession.created_at >= range_start, ParkingSession.created_at < range_end)
        .order_by(ParkingSession.id)
        .all()
    )
    lines = ["id,plate,status,amount_cents,entered_at,exited_at,payment_method,subscription"]
    for item in sessions:
        lines.append(
            f"{item.id},{item.plate_number},{item.status},{item.amount_cents or ''},{item.entered_at.isoformat()},{item.exited_at.isoformat() if item.exited_at else ''},{item.payment_method.code if item.payment_method else ''},{'yes' if item.vehicle_subscription_id else 'no'}"
        )
    content = "\n".join(lines)
    filename = f"parking-sessions-{range_start.date().isoformat()}-{(range_end - timedelta(days=1)).date().isoformat()}.csv"
    return StreamingResponse(iter([content]), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={filename}"})


@router.get("/audit")
def audit_index(page: int = 1, db: Session = Depends(get_db), user: User = Depends(require_permission("audit.view"))) -> dict:
    data = paginate(db.query(ActivityLog).options(joinedload(ActivityLog.user)).order_by(ActivityLog.id.desc()), page, 40)
    data["items"] = [
        {
            "id": item.id,
            "action": item.action,
            "action_label": _audit_action_label(item.action),
            "user": item.user.name if item.user else "System",
            "subject": _audit_subject(item),
            "summary": _audit_summary(item),
            "ip_address": item.ip_address,
            "created_at": iso_utc(item.created_at),
        }
        for item in data["items"]
    ]
    return data


@router.get("/users")
def users_index(db: Session = Depends(get_db), user: User = Depends(require_permission("users.manage"))) -> dict:
    users = db.scalars(select(User).options(*user_access_options()).order_by(User.id)).all()
    roles = db.query(Role).order_by(Role.is_system.desc(), Role.name).all()
    if not is_super_admin(user):
        roles = [role for role in roles if role.name != "super_admin"]
    return {
        "users": [user_payload(item) for item in users],
        "roles": [role.name for role in roles],
    }


def _require_permission_authority(actor: User, permissions: set[str]) -> None:
    if is_super_admin(actor):
        return
    authorized = set(effective_permissions(actor))
    if "gate.control_all" in authorized:
        authorized.add("gate.control_booth")
    if not permissions.issubset(authorized):
        raise http_error("You cannot administer permissions outside your own access.", 403)


def _require_account_authority(actor: User, target: User) -> None:
    if is_super_admin(target) and not is_super_admin(actor):
        raise http_error("Only a super admin can change another super admin's account.", 403)
    _require_permission_authority(actor, set(effective_permissions(target)))


def _require_role_authority(actor: User, role: Role) -> None:
    if role.name == "super_admin" and not is_super_admin(actor):
        raise http_error("Only a super admin can administer the super admin role.", 403)
    _require_permission_authority(actor, {permission.name for permission in role.permissions})


@router.post("/users")
def users_store(payload: UserIn, db: Session = Depends(get_db), actor: User = Depends(require_permission("users.manage"))) -> dict:
    role = db.scalar(select(Role).where(Role.name == payload.role))
    if role is None:
        raise http_error("Unknown role.")
    _require_role_authority(actor, role)
    if db.query(User).filter(User.email == payload.email.lower()).first():
        raise http_error("That email is already used.")
    if not payload.password or len(payload.password) < 8:
        raise http_error("The password field is required.")
    user = User(
        name=payload.name,
        email=payload.email.lower(),
        password=hash_password(payload.password),
        is_active=payload.is_active,
        must_change_password=True,
    )
    db.add(user)
    db.flush()
    user.roles = [role]
    user.primary_role_id = role.id
    db.commit()
    return {"ok": True}


@router.put("/users/{user_id}")
def users_update(
    user_id: int,
    payload: UserIn,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("users.manage")),
) -> dict:
    user = load_user(db, user_id)
    if user is None:
        raise http_error("User not found.", 404)
    _require_account_authority(actor, user)
    if is_super_admin(user) and not payload.is_active:
        if last_active_super_admin_ids(db) == [user.id]:
            raise http_error("The last super admin cannot be deactivated.")
    if db.query(User).filter(User.email == payload.email.lower(), User.id != user.id).first():
        raise http_error("That email is already used.")
    user.name = payload.name
    user.email = payload.email.lower()
    user.is_active = payload.is_active
    if payload.password:
        if len(payload.password) < 8:
            raise http_error("The password must be at least 8 characters.")
        user.password = hash_password(payload.password)
        user.must_change_password = False
    if payload.password or not payload.is_active:
        db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
        db.execute(delete(PasswordResetToken).where(PasswordResetToken.email == user.email))
    db.commit()
    return {"ok": True}


@router.get("/users/{user_id}/access")
def users_access(user_id: int, db: Session = Depends(get_db), actor: User = Depends(require_permission("users.manage"))) -> dict:
    user = load_user(db, user_id)
    if user is None:
        raise http_error("User not found.", 404)
    roles = db.query(Role).order_by(Role.is_system.desc(), Role.name).all()
    if not is_super_admin(actor):
        roles = [role for role in roles if role.name != "super_admin"]
    return {
        "user": user_payload(user),
        "roles": [{"id": role.id, "name": role.name, "is_system": role.is_system} for role in roles],
        "modules": PERMISSION_MODULES,
        "role_permissions": [permission.name for role in user.roles for permission in role.permissions],
        "direct": [permission.name for permission in user.direct_permissions],
        "denied": [permission.name for permission in user.denied_permissions],
    }


@router.put("/users/{user_id}/access")
def users_access_update(
    user_id: int,
    payload: AccessIn,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("users.manage")),
) -> dict:
    user = load_user(db, user_id)
    if user is None:
        raise http_error("User not found.", 404)
    _require_account_authority(actor, user)
    requested_roles = db.scalars(select(Role).where(Role.name.in_(payload.roles))).all()
    if payload.primary_role not in payload.roles or len(requested_roles) != len(set(payload.roles)):
        raise http_error("Select valid roles and choose a primary role from them.")
    # Direct grants cannot exceed the actor's own authority.
    _require_permission_authority(actor, set(payload.permissions))
    for role in requested_roles:
        _require_role_authority(actor, role)
    if is_super_admin(user) and "super_admin" not in payload.roles:
        if last_active_super_admin_ids(db) == [user.id]:
            raise http_error("The last super admin cannot be demoted.")
    sync_user_access(db, user, payload.roles, payload.primary_role, payload.permissions)
    return {"ok": True}


@router.get("/roles")
def roles_index(db: Session = Depends(get_db), user: User = Depends(require_permission("roles.manage"))) -> dict:
    roles = db.query(Role).options(selectinload(Role.permissions), selectinload(Role.users)).all()
    return {
        "roles": [
            {
                "id": role.id,
                "name": role.name,
                "is_system": role.is_system,
                "users": len(role.users),
                "permissions": [permission.name for permission in role.permissions],
            }
            for role in roles
        ],
        "modules": PERMISSION_MODULES,
    }


@router.post("/roles")
def roles_store(payload: RoleIn, db: Session = Depends(get_db), user: User = Depends(require_permission("roles.manage"))) -> dict:
    if payload.name in SYSTEM_ROLES or db.query(Role).filter(Role.name == payload.name).first():
        raise http_error("That role name cannot be used.")
    allowed = [name for name in payload.permissions if name in permission_names()]
    _require_permission_authority(user, set(allowed))
    role = Role(name=payload.name, is_system=False)
    role.permissions = db.query(Permission).filter(Permission.name.in_(allowed)).all()
    db.add(role)
    db.commit()
    return {"ok": True}


@router.put("/roles/{role_id}")
def roles_update(
    role_id: int,
    payload: RoleIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("roles.manage")),
) -> dict:
    role = db.get(Role, role_id)
    if role is None:
        raise http_error("Role not found.", 404)
    _require_role_authority(user, role)
    if not role.is_system:
        role.name = payload.name
    allowed = permission_names() if role.name == "super_admin" else [name for name in payload.permissions if name in permission_names()]
    _require_permission_authority(user, set(allowed))
    role.permissions = db.query(Permission).filter(Permission.name.in_(allowed)).all()
    db.commit()
    return {"ok": True}


@router.delete("/roles/{role_id}")
def roles_destroy(role_id: int, db: Session = Depends(get_db), user: User = Depends(require_permission("roles.manage"))) -> dict:
    role = db.query(Role).options(joinedload(Role.users)).filter(Role.id == role_id).first()
    if role is None:
        raise http_error("Role not found.", 404)
    _require_role_authority(user, role)
    if role.is_system:
        raise http_error("System roles cannot be deleted.")
    if role.users:
        raise http_error("Assigned roles cannot be deleted.")
    db.delete(role)
    db.commit()
    return {"ok": True}


@router.get("/operators")
def operators_index(db: Session = Depends(get_db), user: User = Depends(require_permission("users.manage"))) -> dict:
    operators = db.scalars(
        select(User).where(User.roles.any(Role.name == "operator")).options(*user_access_options()).order_by(User.id)
    ).all()
    return {
        "operators": [user_payload(item) for item in operators],
        "passages": PASSAGES,
    }


@router.post("/operators")
def operators_store(payload: OperatorIn, db: Session = Depends(get_db), actor: User = Depends(require_permission("users.manage"))) -> dict:
    role = db.scalar(select(Role).where(Role.name == "operator"))
    if role is None:
        raise http_error("Operator role not found.", 404)
    _require_role_authority(actor, role)
    if db.query(User).filter(User.email == payload.email.lower()).first():
        raise http_error("That email is already used.")
    if not payload.password or len(payload.password) < 8:
        raise http_error("The password field is required.")
    for passage_id in payload.passages:
        if passage_by_id(passage_id) is None:
            raise http_error("Unknown passage.")
    user = User(
        name=payload.name,
        email=payload.email.lower(),
        password=hash_password(payload.password),
        is_active=payload.is_active,
        must_change_password=True,
    )
    db.add(user)
    db.flush()
    user.roles = [role]
    user.primary_role_id = role.id
    for passage_id in payload.passages:
        db.add(GatePassageAssignment(user_id=user.id, passage_id=passage_id))
    db.commit()
    return {"ok": True}


@router.put("/operators/{user_id}")
def operators_update(
    user_id: int,
    payload: OperatorIn,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("users.manage")),
) -> dict:
    user = load_user(db, user_id)
    if user is None or not any(role.name == "operator" for role in user.roles):
        raise http_error("Operator not found.", 404)
    _require_account_authority(actor, user)
    if db.query(User).filter(User.email == payload.email.lower(), User.id != user.id).first():
        raise http_error("That email is already used.")
    user.name = payload.name
    user.email = payload.email.lower()
    user.is_active = payload.is_active
    if payload.password:
        if len(payload.password) < 8:
            raise http_error("The password must be at least 8 characters.")
        user.password = hash_password(payload.password)
        user.must_change_password = False
    if payload.password or not payload.is_active:
        db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
        db.execute(delete(PasswordResetToken).where(PasswordResetToken.email == user.email))
    db.query(GatePassageAssignment).filter(GatePassageAssignment.user_id == user.id).delete()
    for passage_id in payload.passages:
        if passage_by_id(passage_id) is None:
            raise http_error("Unknown passage.")
        db.add(GatePassageAssignment(user_id=user.id, passage_id=passage_id))
    db.commit()
    return {"ok": True}
