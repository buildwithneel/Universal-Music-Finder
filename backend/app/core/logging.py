"""Centralized logging configuration."""

import logging
import logging.config
import re
from typing import Any


_SECRET_PATTERN = re.compile(
    r"(Bearer\s+)[A-Za-z0-9\-_\.=]+|((?:password|api_token|secret|refresh_token|access_secret)\s*[=:]\s*)[^\s,;]+",
    re.IGNORECASE,
)


class SensitiveDataRedactionFilter(logging.Filter):
    """Scrub accidental credentials or bearer tokens before log records hit stdout."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = _SECRET_PATTERN.sub(r"\1\2[REDACTED]", rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


def setup_logging(log_level: str = "INFO") -> logging.Logger:
    """Configure application and Uvicorn logging with a consistent format."""
    normalized_level = log_level.upper()

    logging_config: dict[str, Any] = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "standard": {
                "format": "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
                "datefmt": "%Y-%m-%d %H:%M:%S",
            },
        },
        "filters": {
            "redact_secrets": {
                "()": "app.core.logging.SensitiveDataRedactionFilter",
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "level": normalized_level,
                "formatter": "standard",
                "filters": ["redact_secrets"],
                "stream": "ext://sys.stdout",
            },
        },
        "root": {
            "level": normalized_level,
            "handlers": ["console"],
        },
        "loggers": {
            "app": {
                "level": normalized_level,
                "handlers": ["console"],
                "propagate": False,
            },
            "uvicorn": {
                "level": normalized_level,
                "handlers": ["console"],
                "propagate": False,
            },
            "uvicorn.error": {
                "level": normalized_level,
                "handlers": ["console"],
                "propagate": False,
            },
            "uvicorn.access": {
                "level": normalized_level,
                "handlers": ["console"],
                "propagate": False,
            },
        },
    }

    logging.config.dictConfig(logging_config)
    return logging.getLogger("app")


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger under the application hierarchy."""
    if name.startswith("app.") or name == "app":
        return logging.getLogger(name)
    return logging.getLogger(f"app.{name}")
