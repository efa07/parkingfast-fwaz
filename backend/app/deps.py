from hmac import compare_digest

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.access import allows, load_user
from app.config import get_settings
from app.db import get_db
from app.errors import http_error
from app.models import AuthSession, User, utcnow
from app.security import unsign_value

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def current_session(request: Request, db: Session = Depends(get_db)) -> AuthSession | None:
    settings = get_settings()
    raw = request.cookies.get(settings.session_cookie)
    if not raw:
        return None
    session_id = unsign_value(raw)
    if not session_id:
        return None
    session = db.get(AuthSession, session_id)
    if session is None or session.expires_at < utcnow():
        return None
    return session


def current_user(
    request: Request,
    db: Session = Depends(get_db),
    session: AuthSession | None = Depends(current_session),
) -> User:
    if session is None:
        raise http_error("Unauthenticated.", 401)
    user = load_user(db, session.user_id)
    if user is None or not user.is_active:
        raise http_error("Unauthenticated.", 401)
    if request.method not in SAFE_METHODS:
        settings = get_settings()
        header = request.headers.get("x-csrf-token")
        cookie = request.cookies.get(settings.csrf_cookie)
        expected = session.csrf_token.encode()
        if (
            not header
            or not cookie
            or not compare_digest(header.encode(), expected)
            or not compare_digest(cookie.encode(), expected)
        ):
            raise http_error("CSRF token mismatch.", 419)
    return user


def optional_user(
    db: Session = Depends(get_db),
    session: AuthSession | None = Depends(current_session),
) -> User | None:
    if session is None:
        return None
    user = load_user(db, session.user_id)
    if user is None or not user.is_active:
        return None
    return user


def require_password_changed(user: User = Depends(current_user)) -> User:
    if user.must_change_password:
        raise http_error("Password change required.", 403)
    return user


def require_permission(permission: str):
    def checker(user: User = Depends(require_password_changed)) -> User:
        if not allows(user, permission):
            raise http_error("Forbidden.", 403)
        return user

    return checker


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None
