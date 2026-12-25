from sqlalchemy.orm import Session

from app.catalog import MANAGER_PERMISSIONS, OPERATOR_PERMISSIONS, SYSTEM_ROLES, permission_names
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.models import (
    AnprCamera,
    ParkingRate,
    PassageAutoOpen,
    PaymentMethod,
    Permission,
    Role,
    SubscriptionPlan,
    User,
)
from app.passages import CAMERAS, PASSAGES
from app.security import hash_password


def seed_catalog(db: Session) -> None:
    for name in permission_names():
        if not db.query(Permission).filter(Permission.name == name).first():
            db.add(Permission(name=name))
    db.flush()

    permissions = {item.name: item for item in db.query(Permission).all()}

    def upsert_role(name: str, perm_names: list[str]) -> Role:
        role = db.query(Role).filter(Role.name == name).first()
        if role is None:
            role = Role(name=name, is_system=name in SYSTEM_ROLES)
            db.add(role)
            db.flush()
        role.is_system = name in SYSTEM_ROLES
        role.permissions = [permissions[item] for item in perm_names]
        return role

    upsert_role("super_admin", permission_names())
    upsert_role("manager", MANAGER_PERMISSIONS)
    upsert_role("operator", OPERATOR_PERMISSIONS)

    if db.query(ParkingRate).first() is None:
        settings = get_settings()
        db.add(
            ParkingRate(
                hourly_rate_cents=settings.parking_hourly_rate_cents,
                minimum_cents=settings.parking_minimum_cents,
                currency=settings.parking_currency,
            )
        )

    methods = [
        ("telebirr", "Telebirr", "telebirr", True, True, 1),
        ("cash", "Cash", "cash", True, False, 2),
        ("subscription", "Subscription", "subscription", True, False, 3),
    ]
    for code, name, driver, active, default, order in methods:
        method = db.query(PaymentMethod).filter(PaymentMethod.code == code).first()
        if method is None:
            db.add(
                PaymentMethod(
                    code=code,
                    name=name,
                    driver=driver,
                    is_active=active,
                    is_default=default,
                    sort_order=order,
                )
            )

    plans = [
        ("monthly", "Monthly", 30, 150000),
        ("yearly", "Yearly", 365, 1500000),
    ]
    for code, name, days, price in plans:
        plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.code == code).first()
        if plan is None:
            db.add(
                SubscriptionPlan(
                    code=code,
                    name=name,
                    duration_days=days,
                    price_cents=price,
                    currency="ETB",
                    is_active=True,
                )
            )

    for host, passage_id in CAMERAS.items():
        collision = (
            db.query(AnprCamera)
            .filter(AnprCamera.passage_id == passage_id, AnprCamera.host != host)
            .all()
        )
        for camera in collision:
            camera.passage_id = None
        camera = db.query(AnprCamera).filter(AnprCamera.host == host).first()
        if camera is None:
            db.add(AnprCamera(host=host, passage_id=passage_id))
        else:
            camera.passage_id = passage_id

    for passage in PASSAGES:
        if db.get(PassageAutoOpen, passage["id"]) is None:
            db.add(PassageAutoOpen(passage_id=passage["id"], enabled=False))

    db.commit()


def _assign_role(db: Session, user: User, role_name: str) -> None:
    role = db.query(Role).filter(Role.name == role_name).one()
    user.roles = [role]
    user.primary_role_id = role.id


def seed_local_staff(db: Session) -> None:
    staff = [
        ("admin@parking.com", "Abebe Tesfaye", "super_admin", []),
        ("manager1@parking.com", "Selamawit Girma", "manager", []),
        ("operator1@parking.com", "Hana Mekonnen", "operator", ["21", "23"]),
        ("operator2@parking.com", "Yonas Alemu", "operator", ["22", "24"]),
        ("operator3@parking.com", "Meron Tadesse", "operator", ["729", "731"]),
        ("operator4@parking.com", "Kidus Haile", "operator", ["730", "3175"]),
    ]
    from app.models import GatePassageAssignment

    for email, name, role_name, passages in staff:
        user = db.query(User).filter(User.email == email).first()
        if user is None:
            user = User(
                name=name,
                email=email,
                password=hash_password("password"),
                is_active=True,
                must_change_password=False,
            )
            db.add(user)
            db.flush()
        else:
            user.name = name
            user.is_active = True
        _assign_role(db, user, role_name)
        db.query(GatePassageAssignment).filter(GatePassageAssignment.user_id == user.id).delete()
        for passage_id in passages:
            db.add(GatePassageAssignment(user_id=user.id, passage_id=passage_id))
    db.commit()


def seed_production_admin(db: Session) -> None:
    settings = get_settings()
    if not settings.admin_email or not settings.admin_password:
        return
    user = db.query(User).filter(User.email == settings.admin_email).first()
    if user is None:
        user = User(
            name=settings.admin_name,
            email=settings.admin_email,
            password=hash_password(settings.admin_password),
            is_active=True,
            must_change_password=True,
        )
        db.add(user)
        db.flush()
        _assign_role(db, user, "super_admin")
        db.commit()


def run_seed(include_local_staff: bool = True) -> None:
    init_db()
    db = SessionLocal()
    try:
        seed_catalog(db)
        seed_production_admin(db)
        if include_local_staff and get_settings().app_env != "production":
            seed_local_staff(db)
    finally:
        db.close()


if __name__ == "__main__":
    run_seed()
    print("Seed complete")
