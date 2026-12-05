"""Centralized logging configuration."""

import logging
import logging.config
from typing import Any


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
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "level": normalized_level,
                "formatter": "standard",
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
