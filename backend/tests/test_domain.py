from datetime import datetime, timedelta

from app.domain import FeeCalculator, RateService, normalize_plate
from app.models import ParkingRate, ParkingSession, User
from app.seed import seed_catalog


def test_normalize_plate_strips_spaces_and_uppercases() -> None:
    assert normalize_plate(" aa 1 23456 ") == "AA123456"


def test_fee_calculator_ceils_hours_and_applies_minimum(db) -> None:
    db.query(ParkingRate).delete()
    db.add(ParkingRate(hourly_rate_cents=500, minimum_cents=1000, currency="ETB"))
    db.commit()
    fees = FeeCalculator()
    entered = datetime(2026, 3, 6, 10, 0, 0)
    assert fees.calculate(db, entered, datetime(2026, 3, 6, 12, 15, 0)) == 1500
    assert fees.calculate(db, entered, datetime(2026, 3, 6, 10, 20, 0)) == 1000
    assert fees.preview(db, 90) == 1000
    assert fees.preview(db, 150) == 1500


def test_rate_update_writes_history(db) -> None:
    actor = db.query(User).filter(User.email == "admin@parking.com").one()
    service = RateService()
    rate = service.update(db, 4500, 9000, actor)
    assert rate.hourly_rate_cents == 4500
    assert len(rate.histories) == 1


def test_duplicate_parked_plate_is_rejected_by_unique_index(db) -> None:
    now = datetime.utcnow()
    db.add(
        ParkingSession(
            public_token="token-one",
            plate_number="AA12345",
            entered_at=now,
            status="parked",
        )
    )
    db.commit()
    db.add(
        ParkingSession(
            public_token="token-two",
            plate_number="AA12345",
            entered_at=now + timedelta(minutes=1),
            status="parked",
        )
    )
    try:
        db.commit()
        raised = False
    except Exception:
        db.rollback()
        raised = True
    assert raised


def test_seed_is_idempotent(db) -> None:
    seed_catalog(db)
    seed_catalog(db)
    from app.models import Permission, Role

    assert db.query(Role).filter(Role.name == "operator").count() == 1
    assert db.query(Permission).count() > 10
