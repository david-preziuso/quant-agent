"""FastAPI application entrypoint."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.config import get_settings
from app.logging_config import configure_logging, get_logger

configure_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    logger.info("app_starting", app=settings.app_name)
    from app.scheduler.jobs import start_scheduler, stop_scheduler

    start_scheduler()
    yield
    stop_scheduler()
    logger.info("app_shutdown")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Autonomous multi-agent quantitative research platform (research only — no trading).",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    app.include_router(health_root_router())
    return app


def health_root_router():
    from fastapi import APIRouter

    from app.schemas.agents import HealthResponse

    r = APIRouter()

    @r.get("/health", response_model=HealthResponse, include_in_schema=False)
    async def root_health() -> HealthResponse:
        settings = get_settings()
        return HealthResponse(status="ok", app=settings.app_name)

    return r


app = create_app()
