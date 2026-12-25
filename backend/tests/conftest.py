import os
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["APP_ENV"] = "testing"
os.environ["SECRET_KEY"] = "test-secret-key-for-parking"
os.environ["TELEBIRR_MOCK"] = "true"
os.environ["GATE_MODE"] = "mock"
os.environ["ANPR_ENABLED"] = "false"

from app.config import get_settings
from app.db import Base, get_db
from app.main import app
from app.models import *  # noqa: F401,F403
from app.seed import seed_catalog, seed_local_staff

get_settings.cache_clear()


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = TestingSession()
    seed_catalog(session)
    seed_local_staff(session)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db: Session) -> Generator[TestClient, None, None]:
    def override_db() -> Generator[Session, None, None]:
        yield db

    from app.api.auth import _login_attempts

    _login_attempts.clear()
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    _login_attempts.clear()
