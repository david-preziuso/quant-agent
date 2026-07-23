"""Application settings."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+asyncpg://quant:quant@localhost:5432/quant_agent"
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"
    log_level: str = "INFO"
    universe_config_path: str = "../config/universe.yaml"
    max_agent_retries: int = 2
    app_name: str = "AI Quant Research Agent"
    api_v1_prefix: str = "/api/v1"
    scheduler_enabled: bool = True
    daily_research_cron_hour: int = 14  # 14:00 UTC ≈ after US market open data settles
    daily_research_cron_minute: int = 30

    @property
    def universe_path(self) -> Path:
        return Path(self.universe_config_path).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
