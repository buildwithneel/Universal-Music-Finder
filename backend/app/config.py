"""Application configuration managed via Pydantic Settings."""

from functools import lru_cache
import json
from typing import Any, Literal
from urllib.parse import quote_plus

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application metadata
    app_name: str = "Universal Music Finder"
    app_version: str = "0.1.0"
    environment: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"

    # CORS settings for local frontend development
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://localhost:5173",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:5173",
        ]
    )

    # Database and cache connections
    database_url: SecretStr | None = None
    postgres_host: str = "localhost"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = "music_finder"
    postgres_user: str | None = None
    postgres_password: SecretStr | None = None
    db_echo: bool = False
    redis_url: str = "redis://localhost:6379/0"

    # Music recognition providers & fallback configuration
    audd_api_token: SecretStr | None = None
    audd_api_url: str = "https://api.audd.io/"
    audd_max_clip_seconds: float = Field(default=15.0, gt=0, le=30.0)
    acrcloud_host: str | None = None
    acrcloud_access_key: SecretStr | None = None
    acrcloud_access_secret: SecretStr | None = None
    acrcloud_endpoint: str = "/v1/identify"
    acrcloud_max_clip_seconds: float = Field(default=15.0, gt=0, le=30.0)
    recognition_timeout_seconds: float = Field(default=15.0, ge=1.0, le=120.0)
    recognition_sample_duration_seconds: int = Field(default=15, ge=5, le=60)
    primary_recognition_provider: Literal["audd", "acrcloud"] = "audd"
    secondary_recognition_provider: Literal["audd", "acrcloud"] | None = "acrcloud"
    recognition_fallback_enabled: bool = True

    # Multi-segment recognition pipeline configuration
    segment_window_seconds: float = Field(default=15.0, gt=0, le=60.0)
    segment_overlap_seconds: float = Field(default=3.0, ge=0.0, le=30.0)
    segment_interval_seconds: float | None = Field(default=None, gt=0, le=300.0)
    min_segment_duration_seconds: float = Field(default=1.0, gt=0, le=15.0)
    max_recognition_segments: int = Field(default=60, ge=1, le=240)
    max_concurrent_recognition_requests: int = Field(default=3, ge=1, le=16)
    recognition_dedup_gap_seconds: float = Field(default=5.0, ge=0.0, le=60.0)

    # Authentication / JWT
    jwt_secret_key: SecretStr | None = None
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    access_token_expire_minutes: int = Field(default=15, ge=1, le=1440)
    refresh_token_expire_days: int = Field(default=7, ge=1, le=90)

    # Media constraints and local storage
    max_upload_size_mb: int = Field(default=100, ge=1, le=2048)
    max_video_duration_seconds: int = Field(default=600, ge=1, le=7200)
    max_media_duration_seconds: int = Field(default=600, ge=1, le=7200)
    temp_storage_dir: str = "./storage/tmp"
    storage_backend: Literal["local"] = "local"
    media_storage_dir: str = "./storage/uploads"
    upload_chunk_size_bytes: int = Field(default=1048576, ge=4096, le=16777216)

    # FFmpeg media processing settings
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffmpeg_timeout_seconds: int = Field(default=60, ge=5, le=600)
    max_processed_audio_size_mb: int = Field(default=50, ge=1, le=1024)
    max_concurrent_processing_tasks: int = Field(default=2, ge=1, le=32)
    target_audio_sample_rate: int = Field(default=16000, ge=8000, le=48000)
    target_audio_channels: int = Field(default=1, ge=1, le=2)
    target_audio_codec: str = "pcm_s16le"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        """Accept either a JSON array string, comma-separated string, or list."""
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON value must be a list of strings")
                return [str(origin).strip() for origin in parsed if str(origin).strip()]
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        if isinstance(value, list):
            return [str(origin).strip() for origin in value if str(origin).strip()]
        raise ValueError("Invalid CORS_ORIGINS format")

    @field_validator(
        "audd_api_token",
        "acrcloud_host",
        "acrcloud_access_key",
        "acrcloud_access_secret",
        "secondary_recognition_provider",
        "database_url",
        "postgres_password",
        "jwt_secret_key",
        mode="before",
    )
    @classmethod
    def normalize_optional_secret(cls, value: Any) -> Any:
        """Treat empty string secret values as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        """Normalize and validate standard logging level names."""
        normalized = value.strip().upper()
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        if normalized not in allowed:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(allowed)}")
        return normalized

    @property
    def sqlalchemy_database_url(self) -> str | None:
        """Return a SQLAlchemy Psycopg 3 PostgreSQL URL from settings, if configured."""
        if self.database_url is not None:
            raw_url = self.database_url.get_secret_value().strip()
            if raw_url.startswith("postgres://"):
                return "postgresql+psycopg://" + raw_url[len("postgres://") :]
            if raw_url.startswith("postgresql://"):
                return "postgresql+psycopg://" + raw_url[len("postgresql://") :]
            return raw_url

        if self.postgres_user and self.postgres_password is not None:
            encoded_user = quote_plus(self.postgres_user)
            encoded_password = quote_plus(self.postgres_password.get_secret_value())
            return (
                f"postgresql+psycopg://{encoded_user}:{encoded_password}"
                f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
            )

        return None

    def get_jwt_secret(self) -> str:
        """Return the configured JWT secret key or raise an informative error."""
        if self.jwt_secret_key is None:
            raise ValueError(
                "JWT_SECRET_KEY is not configured. Set a strong random secret in backend/.env."
            )
        secret = self.jwt_secret_key.get_secret_value().strip()
        if len(secret) < 32:
            raise ValueError(
                "JWT_SECRET_KEY must be at least 32 characters long for secure signing."
            )
        return secret

    @property
    def max_upload_size_bytes(self) -> int:
        """Maximum allowed upload size in bytes."""
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def max_processed_audio_size_bytes(self) -> int:
        """Maximum allowed processed audio output size in bytes."""
        return self.max_processed_audio_size_mb * 1024 * 1024

    @property
    def is_development(self) -> bool:
        """Return True when running in the development environment."""
        return self.environment == "development"


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
