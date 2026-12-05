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
    expose_api_docs: bool = True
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
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    redis_url: str = "redis://localhost:6379/0"
    redis_password: SecretStr | None = None

    # Celery background processing configuration
    celery_broker_url: SecretStr | None = None
    celery_result_backend: SecretStr | None = None
    celery_task_always_eager: bool = False
    celery_task_soft_time_limit_seconds: int = Field(default=300, ge=10, le=3600)
    celery_task_time_limit_seconds: int = Field(default=360, ge=15, le=3900)
    celery_worker_concurrency: int = Field(default=2, ge=1, le=32)
    celery_max_retries: int = Field(default=3, ge=0, le=10)
    celery_retry_backoff_seconds: int = Field(default=5, ge=1, le=300)
    celery_broker_connect_timeout_seconds: float = Field(default=3.0, ge=0.5, le=30.0)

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

    # Media constraints and local / S3-compatible object storage
    max_upload_size_mb: int = Field(default=100, ge=1, le=2048)
    max_video_duration_seconds: int = Field(default=600, ge=1, le=7200)
    max_media_duration_seconds: int = Field(default=600, ge=1, le=7200)
    temp_storage_dir: str = "./storage/tmp"
    storage_backend: Literal["local", "s3"] = "local"
    media_storage_dir: str = "./storage/uploads"
    upload_chunk_size_bytes: int = Field(default=1048576, ge=4096, le=16777216)
    s3_bucket_name: str | None = None
    s3_endpoint_url: str | None = None
    s3_region: str = "auto"
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_key_prefix: str = "umf"
    s3_force_path_style: bool = True
    allow_local_storage_in_production: bool = False

    # FFmpeg media processing settings
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffmpeg_timeout_seconds: int = Field(default=60, ge=5, le=600)
    max_processed_audio_size_mb: int = Field(default=50, ge=1, le=1024)
    max_concurrent_processing_tasks: int = Field(default=2, ge=1, le=32)
    target_audio_sample_rate: int = Field(default=16000, ge=8000, le=48000)
    target_audio_channels: int = Field(default=1, ge=1, le=2)
    target_audio_codec: str = "pcm_s16le"

    # Advanced audio preprocessing configuration (Step 9)
    preprocessing_enabled: bool = True
    preprocessing_target_sample_rate: int = Field(default=16000, ge=8000, le=48000)
    preprocessing_target_channels: int = Field(default=1, ge=1, le=2)
    preprocessing_peak_normalize: bool = True
    preprocessing_target_peak_dbfs: float = Field(default=-1.0, ge=-12.0, le=-0.1)
    preprocessing_trim_silence: bool = True
    preprocessing_silence_threshold_db: float = Field(default=-45.0, ge=-80.0, le=-10.0)
    preprocessing_min_remaining_duration_seconds: float = Field(default=1.0, ge=0.2, le=30.0)
    preprocessing_highpass_hz: float | None = Field(default=None, ge=20.0, le=500.0)
    preprocessing_lowpass_hz: float | None = Field(default=None, ge=2000.0, le=20000.0)

    # AI/ML Music & Speech Detection + Audio Embeddings (Steps 10 & 11)
    ml_classification_enabled: bool = True
    ml_classifier_backend: Literal["auto", "panns_cnn14", "sklearn_acoustic", "acoustic_rules"] = "auto"
    ml_device: Literal["auto", "cpu", "cuda"] = "auto"
    ml_classifier_weights_path: str | None = None
    ml_sklearn_model_path: str | None = None
    ml_allow_heuristic_fallback: bool = True
    ml_filter_recognition_with_heuristics: bool = False
    ml_silence_rms_threshold_db: float = Field(default=-45.0, ge=-80.0, le=-10.0)
    ml_music_threshold: float = Field(default=0.45, ge=0.05, le=0.95)
    ml_speech_threshold: float = Field(default=0.45, ge=0.05, le=0.95)
    ml_mixed_music_threshold: float = Field(default=0.30, ge=0.05, le=0.90)
    ml_mixed_speech_threshold: float = Field(default=0.30, ge=0.05, le=0.90)
    ml_skip_speech_only_segments: bool = True
    ml_skip_silent_segments: bool = True
    ml_keep_mixed_segments: bool = True
    ml_embedding_backend: Literal["auto", "panns_cnn14", "torchaudio_mel"] = "auto"
    ml_embedding_weights_path: str | None = None
    ml_analysis_segment_seconds: float = Field(default=10.0, gt=0, le=60.0)
    ml_analysis_overlap_seconds: float = Field(default=2.0, ge=0.0, le=30.0)
    ml_max_analysis_segments: int = Field(default=120, ge=1, le=500)
    ml_similarity_default_threshold: float = Field(default=0.70, ge=-1.0, le=1.0)
    ml_similarity_max_limit: int = Field(default=50, ge=1, le=200)

    # API Rate Limiting, Caching & Security Hardening (Steps 14 & 15)
    rate_limit_enabled: bool = True
    rate_limit_key_prefix: str = "umf:rl:v1"
    rate_limit_window_seconds: int = Field(default=60, ge=10, le=3600)
    rate_limit_auth_login_limit: int = Field(default=10, ge=1, le=1000)
    rate_limit_auth_register_limit: int = Field(default=10, ge=1, le=1000)
    rate_limit_auth_refresh_limit: int = Field(default=20, ge=1, le=2000)
    rate_limit_upload_limit: int = Field(default=15, ge=1, le=2000)
    rate_limit_recognition_limit: int = Field(default=20, ge=1, le=2000)
    rate_limit_analysis_limit: int = Field(default=20, ge=1, le=2000)
    rate_limit_default_limit: int = Field(default=120, ge=1, le=10000)
    trusted_proxy_ips: list[str] = Field(default_factory=list)
    cache_enabled: bool = True
    cache_key_prefix: str = "umf"
    cache_song_ttl_seconds: int = Field(default=300, ge=10, le=86400)
    cache_recognition_ttl_seconds: int = Field(default=120, ge=10, le=3600)
    cache_history_ttl_seconds: int = Field(default=60, ge=10, le=3600)
    cache_favorites_ttl_seconds: int = Field(default=60, ge=10, le=3600)
    security_hsts_enabled: bool = False

    # Song Metadata Enrichment (Step 12)
    metadata_enrichment_enabled: bool = True
    metadata_async_enrichment_on_recognition: bool = True
    metadata_request_timeout_seconds: float = Field(default=8.0, ge=1.0, le=60.0)
    metadata_cache_ttl_seconds: int = Field(default=86400, ge=60, le=2592000)
    metadata_providers_order: list[str] = Field(
        default_factory=lambda: ["spotify", "musicbrainz", "apple_music"]
    )
    musicbrainz_enabled: bool = True
    musicbrainz_api_url: str = "https://musicbrainz.org/ws/2"
    musicbrainz_cover_art_url: str = "https://coverartarchive.org"
    musicbrainz_user_agent: str = (
        "UniversalMusicFinder/0.1.0 (https://github.com/buildwithneel/Universal-Music-Finder)"
    )
    musicbrainz_min_interval_seconds: float = Field(default=1.1, ge=0.0, le=10.0)
    spotify_client_id: str | None = None
    spotify_client_secret: SecretStr | None = None
    spotify_api_url: str = "https://api.spotify.com/v1"
    spotify_accounts_url: str = "https://accounts.spotify.com/api/token"
    apple_music_enabled: bool = True
    apple_music_storefront: str = "us"
    apple_music_search_url: str = "https://itunes.apple.com"

    @field_validator("cors_origins", "trusted_proxy_ips", mode="before")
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
        "redis_password",
        "celery_broker_url",
        "celery_result_backend",
        "preprocessing_highpass_hz",
        "preprocessing_lowpass_hz",
        "ml_classifier_weights_path",
        "ml_sklearn_model_path",
        "ml_embedding_weights_path",
        "spotify_client_id",
        "spotify_client_secret",
        "s3_bucket_name",
        "s3_endpoint_url",
        "s3_access_key_id",
        "s3_secret_access_key",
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
    def resolved_redis_url(self) -> str:
        """Return Redis URL injecting REDIS_PASSWORD when configured without embedded auth."""
        if self.redis_password is not None and "@" not in self.redis_url:
            scheme, rest = self.redis_url.split("://", 1)
            encoded_pw = quote_plus(self.redis_password.get_secret_value())
            return f"{scheme}://:{encoded_pw}@{rest}"
        return self.redis_url

    @property
    def resolved_celery_broker_url(self) -> str:
        """Return Celery broker URL, defaulting to resolved_redis_url."""
        if self.celery_broker_url is not None:
            return self.celery_broker_url.get_secret_value().strip()
        return self.resolved_redis_url

    @property
    def resolved_celery_result_backend(self) -> str:
        """Return Celery result backend URL, defaulting to resolved_redis_url."""
        if self.celery_result_backend is not None:
            return self.celery_result_backend.get_secret_value().strip()
        return self.resolved_redis_url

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


def validate_production_configuration(settings: Settings) -> list[str]:
    """Validate mandatory security and persistence settings for production deployments."""
    warnings: list[str] = []
    if settings.environment != "production":
        return warnings

    if settings.debug:
        raise ValueError("DEBUG must be false when ENVIRONMENT=production.")

    jwt_secret = settings.get_jwt_secret()
    if "replace_with" in jwt_secret.lower() or "dev" in jwt_secret.lower() and len(set(jwt_secret)) < 8:
        raise ValueError("JWT_SECRET_KEY appears to be a placeholder; set a strong random secret.")

    db_url = settings.sqlalchemy_database_url
    if not db_url:
        raise ValueError("DATABASE_URL (or POSTGRES_* credentials) must be configured in production.")
    if db_url.startswith("sqlite"):
        raise ValueError("SQLite is not supported in production; configure managed PostgreSQL.")

    if "*" in settings.cors_origins:
        raise ValueError("CORS_ORIGINS must list explicit frontend origins in production, never '*'.")

    if settings.storage_backend == "s3":
        missing = [
            name
            for name, val in (
                ("S3_BUCKET_NAME", settings.s3_bucket_name),
                (
                    "S3_ACCESS_KEY_ID",
                    settings.s3_access_key_id.get_secret_value()
                    if settings.s3_access_key_id
                    else None,
                ),
                (
                    "S3_SECRET_ACCESS_KEY",
                    settings.s3_secret_access_key.get_secret_value()
                    if settings.s3_secret_access_key
                    else None,
                ),
            )
            if not val or not val.strip()
        ]
        if missing:
            raise ValueError(
                f"STORAGE_BACKEND=s3 requires: {', '.join(missing)}"
            )
    elif not settings.allow_local_storage_in_production:
        raise ValueError(
            "Local filesystem storage is ephemeral on cloud containers; configure STORAGE_BACKEND=s3 "
            "or set ALLOW_LOCAL_STORAGE_IN_PRODUCTION=true for single-node testing."
        )
    else:
        warnings.append(
            "ALLOW_LOCAL_STORAGE_IN_PRODUCTION=true is active; uploaded media is ephemeral across restarts."
        )

    return warnings
