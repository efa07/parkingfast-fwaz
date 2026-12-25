from app.access import assigned_passage_ids, can_map, effective_permissions
from app.domain import duration_label, duration_minutes, format_amount, iso_utc, pay_url
from app.models import ParkingSession, User, utcnow
from app.passages import passage_name


def user_payload(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "is_active": user.is_active,
        "must_change_password": user.must_change_password,
        "roles": [role.name for role in user.roles],
        "primary_role": user.primary_role.name if user.primary_role else None,
        "passages": assigned_passage_ids(user),
        "permissions": effective_permissions(user),
        "can": can_map(user),
    }


def session_payload(session: ParkingSession) -> dict:
    minutes = None
    if session.entered_at:
        end = session.exited_at or utcnow()
        minutes = duration_minutes(session.entered_at, end)
    return {
        "id": session.id,
        "public_token": session.public_token,
        "plate_number": session.plate_number,
        "entered_at": iso_utc(session.entered_at),
        "exited_at": iso_utc(session.exited_at),
        "amount_cents": session.amount_cents,
        "amount_formatted": format_amount(session.amount_cents, session.currency),
        "currency": session.currency,
        "status": session.status,
        "match_status": "in_payment" if session.status == "pending_payment" else ("parked" if session.status == "parked" else session.status),
        "duration_minutes": minutes,
        "duration_label": duration_label(minutes),
        "pay_url": pay_url(session.public_token),
        "receive_code": session.receive_code,
        "paid_at": iso_utc(session.paid_at),
        "entry_passage_id": session.entry_passage_id,
        "entry_passage_name": passage_name(session.entry_passage_id),
        "exit_passage_id": session.exit_passage_id,
        "exit_passage_name": passage_name(session.exit_passage_id),
        "entry_open_source": session.entry_open_source,
        "exit_open_source": session.exit_open_source,
        "payment_method": session.payment_method.name if session.payment_method else None,
        "payment_method_name": session.payment_method.name if session.payment_method else None,
        "cash_note": session.cash_note,
        "merchant_reference": session.merchant_reference,
        "prepay_id": session.prepay_id,
        "uses_subscription": session.vehicle_subscription_id is not None,
        "is_subscriber": session.vehicle_subscription_id is not None,
        "gate_opened_at": iso_utc(session.gate_opened_at),
        "entry_gate_opened_at": iso_utc(session.entry_gate_opened_at),
    }
