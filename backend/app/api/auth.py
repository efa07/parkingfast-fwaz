from collections import OrderedDict
from datetime import timedelta
from threading import Lock
from time import monotonic

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.access import load_user
from app.config import Settings, get_settings
from app.db import SessionLocal, get_db
from app.deps import client_ip, current_session, current_user, optional_user
from app.errors import http_error
from app.models import AuthSession, PasswordResetToken, User, utcnow
from app.reset_mail import send_password_reset
from app.security import PasswordValue, create_session, hash_password, new_token, sign_value, verify_password
from app.serializers import user_payload

router = APIRouter(prefix="/api/auth", tags=["auth"])
_login_attempts: OrderedDict[tuple[str, ...], list[float]] = OrderedDict()
_attempt_lock = Lock()
_attempt_capacity = 10_000
_dummy_password_hash = hash_password(new_token())


class LoginIn(BaseModel):
    email: EmailStr
    password: str
    remember: bool = False


class PasswordChangeIn(BaseModel):
    current_password: str
    password: PasswordValue = Field(min_length=8)
    password_confirmation: str


class ProfileIn(BaseModel):
    name: str
    email: EmailStr


class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str = Field(max_length=72)
    email: EmailStr
    password: PasswordValue = Field(min_length=8)
    password_confirmation: str


def _set_auth_cookies(response: Response, session: AuthSession, remember: bool = False) -> None:
    settings = get_settings()
    hours = settings.session_hours * 14 if remember else settings.session_hours
    max_age = hours * 3600
    response.set_cookie(
        settings.session_cookie,
        sign_value(session.id),
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        max_age=max_age,
    )
    response.set_cookie(
        settings.csrf_cookie,
        session.csrf_token,
        httponly=False,
        samesite="lax",
        secure=settings.is_production,
        max_age=max_age,
    )


def _throttle(key: tuple[str, ...], limit: int, seconds: int) -> None:
    now = monotonic()
    with _attempt_lock:
        window = [stamp for stamp in _login_attempts.get(key, ()) if now - stamp < seconds]
        if len(window) >= limit:
            remaining = max(1, int(seconds - (now - window[0])) + 1)
            raise http_error("Too many attempts. Try again later.", 429, headers={"Retry-After": str(remaining)})
        window.append(now)
        _login_attempts[key] = window
        _login_attempts.move_to_end(key)
        if len(_login_attempts) > _attempt_capacity:
            _login_attempts.popitem(last=False)


@router.get("/csrf")
def csrf(response: Response, session: AuthSession | None = Depends(current_session)) -> dict:
    settings = get_settings()
    token = session.csrf_token if session else new_token(24)
    response.set_cookie(settings.csrf_cookie, token, httponly=False, samesite="lax", secure=settings.is_production)
    response.headers["Cache-Control"] = "no-store"
    return {"csrf_token": token}


@router.post("/login")
def login(payload: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    ip = client_ip(request) or "unknown"
    _throttle(("login-ip", ip), limit=60, seconds=60)
    _throttle(("login", payload.email.lower(), ip), limit=5, seconds=60)
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    password_matches = verify_password(payload.password, user.password if user else _dummy_password_hash)
    if user is None or not password_matches:
        raise http_error("These credentials do not match our records.", 422)
    if not user.is_active:
        raise http_error("This account is inactive.", 422)
    session = create_session(db, user, remember=payload.remember)
    _set_auth_cookies(response, session, remember=payload.remember)
    response.headers["Cache-Control"] = "no-store"
    loaded = load_user(db, user.id)
    return {"user": user_payload(loaded), "csrf_token": session.csrf_token}


@router.post("/logout")
def logout(
    response: Response,
    db: Session = Depends(get_db),
    session: AuthSession | None = Depends(current_session),
    user: User = Depends(current_user),
) -> dict:
    settings = get_settings()
    if session:
        db.delete(session)
        db.commit()
    response.delete_cookie(settings.session_cookie)
    response.delete_cookie(settings.csrf_cookie)
    return {"ok": True}


@router.get("/me")
def me(response: Response, user: User | None = Depends(optional_user)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {"user": user_payload(user) if user else None}


@router.post("/password/change")
@router.put("/password")
def change_password(
    payload: PasswordChangeIn,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
    session: AuthSession = Depends(current_session),
) -> dict:
    if payload.password != payload.password_confirmation:
        raise http_error("Password confirmation does not match.", 422, {"password": ["Password confirmation does not match."]})
    if not verify_password(payload.current_password, user.password):
        raise http_error("The current password is incorrect.", 422)
    user.password = hash_password(payload.password)
    user.must_change_password = False
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.id != session.id))
    db.execute(delete(PasswordResetToken).where(PasswordResetToken.email == user.email))
    db.commit()
    return {"ok": True}


@router.patch("/profile")
def update_profile(payload: ProfileIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    existing = db.query(User).filter(User.email == payload.email.lower(), User.id != user.id).first()
    if existing:
        raise http_error("That email is already used.", 422)
    if user.email != payload.email.lower():
        db.execute(delete(PasswordResetToken).where(PasswordResetToken.email == user.email))
    user.name = payload.name
    user.email = payload.email.lower()
    db.commit()
    return {"user": user_payload(load_user(db, user.id))}


@router.post("/forgot-password")
def forgot_password(
    payload: ForgotIn, request: Request, tasks: BackgroundTasks
) -> dict:
    settings = get_settings()
    email = payload.email.lower()
    ip = client_ip(request) or "unknown"
    _throttle(("forgot-ip", ip), limit=25, seconds=900)
    _throttle(("forgot", email, ip), limit=5, seconds=900)
    if settings.smtp_host:
        tasks.add_task(_issue_reset, settings, email)
    return {"status": "If password reset is available for that account, a reset link will be sent."}


def _issue_reset(settings: Settings, email: str) -> None:
    # Own the session because background work runs after the request.
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
        if user is None:
            return
        token = new_token(24)
        values = {"token": hash_password(token), "created_at": utcnow()}
        statement = update(PasswordResetToken).where(PasswordResetToken.email == email).values(**values)
        if not db.execute(statement).rowcount:
            db.add(PasswordResetToken(email=email, **values))
        try:
            db.commit()
        except IntegrityError:
            # A simultaneous request may have inserted the row first.
            db.rollback()
            if db.execute(statement).rowcount != 1:
                raise
            db.commit()
    send_password_reset(settings, email, token)


@router.post("/reset-password")
def reset_password(payload: ResetIn, request: Request, db: Session = Depends(get_db)) -> dict:
    if payload.password != payload.password_confirmation:
        raise http_error("Password confirmation does not match.", 422)
    email = payload.email.lower()
    ip = client_ip(request) or "unknown"
    _throttle(("reset-ip", ip), limit=25, seconds=900)
    _throttle(("reset", email, ip), limit=8, seconds=900)
    row = db.get(PasswordResetToken, email)
    user = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
    cutoff = utcnow() - timedelta(minutes=get_settings().password_reset_minutes)
    if row is None or user is None or row.created_at <= cutoff or not verify_password(payload.token, row.token):
        raise http_error("This password reset token is invalid or expired.", 422)
    password_hash = hash_password(payload.password)
    consumed = db.execute(
        delete(PasswordResetToken).where(
            PasswordResetToken.email == email, PasswordResetToken.token == row.token,
            PasswordResetToken.created_at > utcnow() - timedelta(minutes=get_settings().password_reset_minutes),
        )
    )
    if consumed.rowcount != 1:
        raise http_error("This password reset token is invalid or expired.", 422)
    user.password = password_hash
    user.must_change_password = False
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    db.commit()
    return {"ok": True}
