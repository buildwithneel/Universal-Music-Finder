"""FastAPI application entrypoint."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.api.router import api_router
from app.config import get_settings, validate_production_configuration
from app.core.exceptions import register_exception_handlers
from app.core.logging import get_logger, setup_logging
from app.core.middleware import SecurityHeadersMiddleware
from app.dependencies import SettingsDep


class RootResponse(BaseModel):
    """Root endpoint response payload."""

    app: str
    version: str
    environment: str
    status: str
    docs_url: str
    health_url: str


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and shutdown lifecycle events."""
    settings = get_settings()
    logger = get_logger("main")
    for warning in validate_production_configuration(settings):
        logger.warning(warning)
    logger.info(
        "Starting %s v%s in %s environment",
        settings.app_name,
        settings.app_version,
        settings.environment,
    )
    yield
    logger.info("Shutting down %s", settings.app_name)


def create_application() -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    settings = get_settings()
    setup_logging(log_level=settings.log_level)

    docs_enabled = settings.expose_api_docs
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )

    application.add_middleware(SecurityHeadersMiddleware, settings=settings)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept", "Origin"],
        expose_headers=[
            "Retry-After",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
            "X-RateLimit-Backend",
        ],
    )

    register_exception_handlers(application, debug=settings.debug)
    application.include_router(api_router, prefix=settings.api_v1_prefix)

    @application.get(
        "/",
        response_model=RootResponse,
        status_code=status.HTTP_200_OK,
        tags=["Root"],
        summary="Application root",
    )
    async def root(app_settings: SettingsDep) -> RootResponse:
        """Return basic application metadata and key URLs."""
        return RootResponse(
            app=app_settings.app_name,
            version=app_settings.app_version,
            environment=app_settings.environment,
            status="running",
            docs_url="/docs",
            health_url=f"{app_settings.api_v1_prefix}/health",
        )

    return application


app = create_application()
