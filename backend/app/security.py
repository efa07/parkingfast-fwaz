import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Annotated

import bcrypt
from pydantic import AfterValidator
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuthSession, User, utcnow


def _validate_password_size(value: str) -> str:
    if len(value.encode("utf-8")) > 72:
        raise ValueError("The password must be at most 72 UTF-8 bytes.")
    return value


PasswordValue = Annotated[str, AfterValidator(_validate_password_size)]


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    normalized = hashed.replace("$2y$", "$2b$", 1)
    try:
        return bcrypt.checkpw(password.encode("utf-8"), normalized.encode("utf-8"))
    except ValueError:
        return False


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def create_session(db: Session, user: User, remember: bool = False) -> AuthSession:
    settings = get_settings()
    hours = settings.session_hours * 14 if remember else settings.session_hours
    session = AuthSession(
        id=new_token(32),
        user_id=user.id,
        csrf_token=new_token(24),
        expires_at=utcnow() + timedelta(hours=hours),
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def sign_value(value: str) -> str:
    secret = get_settings().secret_key.encode("utf-8")
    digest = hmac.new(secret, value.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{value}.{digest}"


def unsign_value(signed: str) -> str | None:
    if "." not in signed:
        return None
    value, digest = signed.rsplit(".", 1)
    expected = hmac.new(
        get_settings().secret_key.encode("utf-8"),
        value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(digest.encode("utf-8"), expected.encode("ascii")):
        return None
    return value
