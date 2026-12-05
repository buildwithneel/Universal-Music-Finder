"""Pytest fixtures providing non-destructive PostgreSQL sessions and FastAPI TestClient."""

from collections.abc import Generator
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.cache import clear_shared_caches
from app.core.rate_limit import clear_rate_limiter_state
from app.database.connection import get_engine
from app.database.session import get_db
from app.dependencies import get_app_settings
from app.main import create_application


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    """Return application settings loaded from backend/.env."""
    return get_settings()


@pytest.fixture()
def db_session(test_settings: Settings) -> Generator[Session, None, None]:
    """Provide a transactional PostgreSQL session that rolls back after each test."""
    engine = get_engine()
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


@pytest.fixture()
def media_tmp_dir(tmp_path: Path) -> Path:
    """Provide an isolated temporary directory for uploaded media during tests."""
    upload_dir = tmp_path / "media_uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    return upload_dir


@pytest.fixture()
def processing_tmp_dir(tmp_path: Path) -> Path:
    """Provide an isolated temporary directory for FFmpeg processing during tests."""
    proc_dir = tmp_path / "media_processing"
    proc_dir.mkdir(parents=True, exist_ok=True)
    return proc_dir


@pytest.fixture()
def isolated_settings(
    test_settings: Settings,
    media_tmp_dir: Path,
    processing_tmp_dir: Path,
) -> Settings:
    """Provide settings pointed at per-test temporary storage, processing, and rate-limit namespaces."""
    clear_rate_limiter_state()
    clear_shared_caches()
    test_ns = uuid.uuid4().hex[:10]
    return test_settings.model_copy(
        update={
            "media_storage_dir": str(media_tmp_dir),
            "temp_storage_dir": str(processing_tmp_dir),
            "rate_limit_key_prefix": f"umf:rl:test:{test_ns}",
            "cache_key_prefix": f"umf:test:{test_ns}",
        }
    )


@pytest.fixture()
def client(
    db_session: Session,
    isolated_settings: Settings,
) -> Generator[TestClient, None, None]:
    """Provide a FastAPI TestClient backed by rollback DB and temp storage."""
    app = create_application()

    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = lambda: isolated_settings
    app.dependency_overrides[get_app_settings] = lambda: isolated_settings

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
