from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.catalog import SYSTEM_ROLES, permission_names
from app.models import Permission, Role, User


def user_access_options():
    return (
        selectinload(User.roles).selectinload(Role.permissions),
        selectinload(User.direct_permissions),
        selectinload(User.denied_permissions),
        selectinload(User.passage_assignments),
        joinedload(User.primary_role),
    )


def load_user(db: Session, user_id: int) -> User | None:
    return db.scalar(select(User).where(User.id == user_id).options(*user_access_options()))


def is_super_admin(user: User) -> bool:
    return any(role.name == "super_admin" for role in user.roles)


def denied_names(user: User) -> list[str]:
    if is_super_admin(user):
        return []
    return [permission.name for permission in user.denied_permissions]


def role_permission_names(user: User) -> list[str]:
    names: set[str] = set()
    for role in user.roles:
        for permission in role.permissions:
            names.add(permission.name)
    return sorted(names)


def direct_permission_names(user: User) -> list[str]:
    return [permission.name for permission in user.direct_permissions]


def effective_permissions(user: User) -> list[str]:
    if is_super_admin(user):
        return permission_names()
    denied = set(denied_names(user))
    names = set(role_permission_names(user)) | set(direct_permission_names(user))
    return sorted(name for name in names if name not in denied)


def allows(user: User, permission: str) -> bool:
    if permission not in permission_names():
        return False
    if is_super_admin(user):
        return True
    if permission in denied_names(user):
        return False
    return permission in effective_permissions(user)


def assigned_passage_ids(user: User) -> list[str]:
    return [assignment.passage_id for assignment in user.passage_assignments]


def can_control_passage(user: User, passage_id: str) -> bool:
    if allows(user, "gate.control_all"):
        return True
    if allows(user, "gate.control_booth"):
        return passage_id in assigned_passage_ids(user)
    return False


def can_map(user: User) -> dict[str, bool]:
    allowed = set(effective_permissions(user))
    return {name: name in allowed for name in permission_names()}


def permission_by_name(db: Session, name: str) -> Permission:
    permission = db.query(Permission).filter(Permission.name == name).one()
    return permission


def sync_user_access(
    db: Session,
    user: User,
    role_names: list[str],
    primary_role: str,
    checked_permissions: list[str],
) -> None:
    catalog = set(permission_names())
    checked = [name for name in dict.fromkeys(checked_permissions) if name in catalog]
    roles = db.query(Role).filter(Role.name.in_(role_names)).all()
    user.roles = roles
    primary = db.query(Role).filter(Role.name == primary_role).first()
    user.primary_role_id = primary.id if primary else None
    db.flush()
    db.refresh(user)

    if is_super_admin(user):
        user.direct_permissions = []
        user.denied_permissions = []
        db.commit()
        return

    role_perms = set(role_permission_names(user))
    grants = [name for name in checked if name not in role_perms]
    denials = [name for name in role_perms if name not in checked]
    user.direct_permissions = db.query(Permission).filter(Permission.name.in_(grants)).all() if grants else []
    user.denied_permissions = db.query(Permission).filter(Permission.name.in_(denials)).all() if denials else []
    db.commit()


def last_active_super_admin_ids(db: Session) -> list[int]:
    users = (
        db.query(User)
        .options(joinedload(User.roles))
        .filter(User.is_active.is_(True))
        .all()
    )
    return [user.id for user in users if is_super_admin(user)]


def is_system_role(name: str) -> bool:
    return name in SYSTEM_ROLES
