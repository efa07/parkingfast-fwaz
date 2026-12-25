from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def _engine():
    settings = get_settings()
    sqlite = settings.database_url.startswith("sqlite")
    engine = create_engine(
        settings.database_url,
        connect_args={"check_same_thread": False} if sqlite else {},
        hide_parameters=True,
        pool_pre_ping=not sqlite,
    )

    if sqlite:

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


engine = _engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from app import models  # noqa: F401

    settings = get_settings()
    if settings.app_env == "testing":
        Base.metadata.create_all(bind=engine)
        return

    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    alembic_cfg.attributes["configure_logger"] = False
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "users" in tables and ("alembic_version" not in tables or not _has_revision()):
        command.stamp(alembic_cfg, "1c1898fdbb15")
    command.upgrade(alembic_cfg, "head")


def _has_revision() -> bool:
    with engine.connect() as connection:
        return connection.exec_driver_sql("SELECT version_num FROM alembic_version").first() is not None
