"""SQLAlchemy engine and session factory configuration."""

from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def get_database_url() -> str:
    """Resolve the configured SQLAlchemy database URL or raise an informative error."""
    settings = get_settings()
    database_url = settings.sqlalchemy_database_url
    if not database_url:
        raise ValueError(
            "Database URL is not configured. Set DATABASE_URL or "
            "POSTGRES_USER and POSTGRES_PASSWORD in the environment."
        )
    return database_url


@lru_cache
def get_engine() -> Engine:
    """Create and cache a reusable SQLAlchemy engine without connecting at import time."""
    settings = get_settings()
    db_url = get_database_url()
    engine_kwargs: dict[str, object] = {
        "pool_pre_ping": True,
        "echo": settings.db_echo,
    }
    if not db_url.startswith("sqlite"):
        engine_kwargs.update(
            {
                "pool_size": settings.db_pool_size,
                "max_overflow": settings.db_max_overflow,
                "pool_recycle": 300,
            }
        )
    return create_engine(db_url, **engine_kwargs)


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    """Create and cache a reusable SQLAlchemy session factory."""
    return sessionmaker(
        bind=get_engine(),
        class_=Session,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
