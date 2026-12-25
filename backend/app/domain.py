import math
import re
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import ParkingRate, ParkingRateHistory, ParkingSession, User


def normalize_plate(plate: str) -> str:
    return re.sub(r"\s+", "", plate or "").strip().upper()


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.isoformat().replace("+00:00", "Z")


def duration_minutes(entered_at: datetime, exited_at: datetime) -> int:
    seconds = (exited_at - entered_at).total_seconds()
    return max(1, int(seconds // 60))


def duration_label(minutes: int | None) -> str | None:
    if minutes is None:
        return None
    hours, remaining = divmod(minutes, 60)
    if hours == 0:
        return f"{remaining} min"
    if remaining == 0:
        return "1 hr" if hours == 1 else f"{hours} hrs"
    return f"{hours} hr {remaining} min"


class RateService:
    def current(self, db: Session) -> ParkingRate:
        rate = db.query(ParkingRate).order_by(ParkingRate.id.desc()).first()
        if rate:
            return rate
        settings = get_settings()
        rate = ParkingRate(
            hourly_rate_cents=settings.parking_hourly_rate_cents,
            minimum_cents=settings.parking_minimum_cents,
            currency=settings.parking_currency,
        )
        db.add(rate)
        db.commit()
        db.refresh(rate)
        return rate

    def update(
        self,
        db: Session,
        hourly_rate_cents: int,
        minimum_cents: int,
        actor: User,
    ) -> ParkingRate:
        rate = self.current(db)
        db.add(
            ParkingRateHistory(
                parking_rate_id=rate.id,
                hourly_rate_cents=rate.hourly_rate_cents,
                minimum_cents=rate.minimum_cents,
                currency=rate.currency,
                changed_by=actor.id,
            )
        )
        rate.hourly_rate_cents = hourly_rate_cents
        rate.minimum_cents = minimum_cents
        rate.updated_by = actor.id
        db.commit()
        db.refresh(rate)
        return rate


class FeeCalculator:
    def __init__(self, rates: RateService | None = None) -> None:
        self.rates = rates or RateService()

    def calculate(self, db: Session, entered_at: datetime, exited_at: datetime) -> int:
        return self.preview(db, duration_minutes(entered_at, exited_at))

    def preview(self, db: Session, minutes: int) -> int:
        rate = self.rates.current(db)
        hours = math.ceil(max(1, minutes) / 60)
        return max(rate.minimum_cents, hours * rate.hourly_rate_cents)


class RefreshPendingFee:
    def __init__(self, fees: FeeCalculator | None = None) -> None:
        self.fees = fees or FeeCalculator()

    def handle(self, db: Session, session: ParkingSession | None) -> ParkingSession | None:
        if session is None or session.status != "pending_payment":
            return session
        if session.entered_at is None or session.exited_at is None:
            return session
        amount = self.fees.calculate(db, session.entered_at, session.exited_at)
        if session.amount_cents == amount:
            return session
        session.amount_cents = amount
        session.receive_code = None
        db.commit()
        db.refresh(session)
        return session


def format_amount(cents: int | None, currency: str = "ETB") -> str | None:
    if cents is None:
        return None
    return f"{cents / 100:.2f} {currency}"


def pay_url(token: str) -> str:
    return f"{get_settings().public_app_url.rstrip('/')}/pay/{token}"


ENTRY_OPEN_LABELS = {"manual": "Manual", "anpr": "ANPR"}
EXIT_OPEN_LABELS = {
    "telebirr": "Payment",
    "cash": "Cash",
    "subscription": "Subscription",
    "anpr": "ANPR",
    "retry": "Retry",
}


def compact_open_label(actor: str | None, source: str | None, labels: dict[str, str]) -> str:
    if not actor and not source:
        return "—"
    return f"{actor or 'System'} · {labels.get(source or '', source or '—')}"
