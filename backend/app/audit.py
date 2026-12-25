from sqlalchemy.orm import Session

from app.models import ActivityLog, User


def log_activity(
    db: Session,
    actor: User | None,
    action: str,
    subject_type: str | None = None,
    subject_id: int | None = None,
    properties: dict | None = None,
    ip_address: str | None = None,
) -> None:
    db.add(
        ActivityLog(
            user_id=actor.id if actor else None,
            action=action,
            subject_type=subject_type,
            subject_id=subject_id,
            properties=properties,
            ip_address=ip_address,
        )
    )
    db.commit()
