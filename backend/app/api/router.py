"""API router aggregation."""

from fastapi import APIRouter

from app.api.routes import (
    anomalies,
    experiments,
    health,
    hypotheses,
    market_bars,
    opportunities,
    reports,
    research_queue,
    research_runs,
    scheduler,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(research_runs.router)
api_router.include_router(anomalies.router)
api_router.include_router(opportunities.router)
api_router.include_router(hypotheses.router)
api_router.include_router(reports.router)
api_router.include_router(scheduler.router)
api_router.include_router(research_queue.router)
api_router.include_router(market_bars.router)
api_router.include_router(experiments.router)
