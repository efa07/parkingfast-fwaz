import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import optional_user
from app.domain import RefreshPendingFee
from app.errors import AppError, http_error
from app.models import ParkingSession, PaymentMethod, User
from app.operations import ParkingOps
from app.serializers import session_payload
from app.telebirr import TelebirrPaymentService

router = APIRouter(tags=["pay"])
api_router = APIRouter(prefix="/api", tags=["pay"])
ops = ParkingOps()
refresh = RefreshPendingFee()
telebirr = TelebirrPaymentService()


def _session_by_token(db: Session, token: str) -> ParkingSession:
    session = db.query(ParkingSession).filter(ParkingSession.public_token == token).first()
    if session is None:
        raise http_error("Payment session not found.", 404)
    return session


@router.get("/pay/{token}")
@api_router.get("/pay/{token}")
def show_pay(token: str, db: Session = Depends(get_db), user: User | None = Depends(optional_user)) -> dict:
    session = refresh.handle(db, _session_by_token(db, token))
    telebirr_method = db.query(PaymentMethod).filter(PaymentMethod.code == "telebirr", PaymentMethod.is_active.is_(True)).first()
    cash = db.query(PaymentMethod).filter(PaymentMethod.driver == "cash", PaymentMethod.is_active.is_(True)).first()
    return {
        "session": session_payload(session),
        "telebirrAvailable": telebirr_method is not None,
        "cashAvailable": cash is not None,
        "staff": user is not None,
    }


@router.post("/pay/{token}/checkout")
@api_router.post("/pay/{token}/checkout")
def checkout(token: str, db: Session = Depends(get_db)) -> dict:
    session = refresh.handle(db, _session_by_token(db, token))
    if session.status != "pending_payment":
        raise http_error("This visit is not waiting for payment.")
    telebirr_method = db.query(PaymentMethod).filter(PaymentMethod.code == "telebirr", PaymentMethod.is_active.is_(True)).first()
    if telebirr_method is None:
        raise http_error("Pay cash at the booth.")
    try:
        session = ops.prepare_telebirr(db, session, qr=False, force_new_reference=True)
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    return {"checkout_url": session.checkout_url, "session": session_payload(session)}


@router.get("/pay/{token}/return")
def returned(token: str, request: Request, db: Session = Depends(get_db)):
    session = _session_by_token(db, token)
    settings = get_settings()
    reference = (
        request.query_params.get("merch_order_id")
        or request.query_params.get("merchOrderId")
        or session.merchant_reference
        or request.query_params.get("prepay_id")
        or session.prepay_id
        or session.chapa_reference
    )
    try:
        if settings.telebirr_mock and session.status == "pending_payment":
            session = ops.fulfill_telebirr(db, session)
        elif session.status == "pending_payment":
            session = ops.fulfill_telebirr(db, session, reference)
    except AppError:
        pass
    return RedirectResponse(url=f"{settings.public_app_url.rstrip('/')}/pay/{token}/success")


@router.get("/pay/{token}/success")
@api_router.get("/pay/{token}/success")
def success(token: str, db: Session = Depends(get_db)) -> dict:
    session = refresh.handle(db, _session_by_token(db, token))
    session = ops.try_fulfill_telebirr(db, session)
    return {"session": session_payload(session), "gateMode": get_settings().gate_mode}


@router.get("/pay/{token}/poll")
@api_router.get("/pay/{token}/poll")
def poll(token: str, db: Session = Depends(get_db)) -> dict:
    session = refresh.handle(db, _session_by_token(db, token))
    session = ops.try_fulfill_telebirr(db, session)
    return {"session": session_payload(session)}


@router.post("/pay/{token}/retry-gate")
@api_router.post("/pay/{token}/retry-gate")
def retry_gate(token: str, db: Session = Depends(get_db)) -> dict:
    session = _session_by_token(db, token)
    actor = db.get(User, session.exit_opened_by) if session.exit_open_source and session.exit_opened_by else None
    source = session.exit_open_source or "telebirr"
    try:
        session = ops.retry_gate(db, session, actor, source)
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    return {"session": session_payload(session)}


@router.post("/telebirr/notify")
async def telebirr_notify(request: Request, db: Session = Depends(get_db)):
    settings = get_settings()
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        payload = await request.json()
    else:
        form = await request.form()
        payload = dict(form)
        raw_biz = payload.get("biz_content")
        if isinstance(raw_biz, str):
            try:
                payload["biz_content"] = json.loads(raw_biz)
            except json.JSONDecodeError:
                pass
    if not isinstance(payload, dict):
        payload = {}
    if not settings.telebirr_mock and not telebirr.is_valid_notify_signature(payload):
        return PlainTextResponse("Invalid signature", status_code=401)

    biz = payload.get("biz_content") if isinstance(payload.get("biz_content"), dict) else payload
    merchant_reference = str(biz.get("merch_order_id") or payload.get("merch_order_id") or payload.get("merchant_reference") or "")
    trade_status = str(
        biz.get("trade_status") or biz.get("order_status") or payload.get("trade_status") or ""
    ).upper()
    paid = trade_status in {"COMPLETED", "SUCCESS", "PAY_SUCCESS", "2"} or str(payload.get("payment_status") or "").lower() == "success"
    if not paid and merchant_reference == "":
        return PlainTextResponse("Ignored", status_code=200)

    session = None
    if merchant_reference:
        session = db.query(ParkingSession).filter(ParkingSession.merchant_reference == merchant_reference).first()
    if session is None:
        return PlainTextResponse("Not found", status_code=404)

    try:
        if settings.telebirr_mock:
            ops.fulfill_telebirr(db, session)
        else:
            ops.fulfill_telebirr(db, session, merchant_reference or None)
    except AppError:
        pass
    return PlainTextResponse("OK", status_code=200)
