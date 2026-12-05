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
    return create_engine(
        get_database_url(),
        pool_pre_ping=True,
        echo=settings.db_echo,
    )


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
