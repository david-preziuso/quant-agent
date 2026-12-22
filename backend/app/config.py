"""Application settings."""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    database_url: str = "postgresql+asyncpg://quant:quant@localhost:5432/quant_agent"
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"
    log_level: str = "INFO"
    universe_config_path: str = "../config/universe.yaml"
    max_agent_retries: int = 2
    app_name: str = "AI Quant Research Agent"
    api_v1_prefix: str = "/api/v1"

    research_scheduler_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("RESEARCH_SCHEDULER_ENABLED", "SCHEDULER_ENABLED"),
    )
    research_schedule_hour: int = Field(
        default=17,
        validation_alias=AliasChoices("RESEARCH_SCHEDULE_HOUR", "DAILY_RESEARCH_CRON_HOUR"),
    )
    research_schedule_minute: int = Field(
        default=0,
        validation_alias=AliasChoices("RESEARCH_SCHEDULE_MINUTE", "DAILY_RESEARCH_CRON_MINUTE"),
    )
    research_schedule_timezone: str = Field(
        default="America/New_York",
        validation_alias=AliasChoices("RESEARCH_SCHEDULE_TIMEZONE"),
    )
    min_backtest_trades: int = Field(
        default=20,
        validation_alias=AliasChoices("MIN_BACKTEST_TRADES"),
    )
    export_dir: str = Field(
        default="./exports",
        validation_alias=AliasChoices("EXPORT_DIR"),
    )
    autonomous_followups_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("AUTONOMOUS_FOLLOWUPS_ENABLED"),
    )
    # Default backtest history. Long enough to span several market regimes
    # (2008, 2020, 2022) for most of the universe.
    backtest_lookback_years: int = Field(default=15, ge=1, le=30)
    max_followups_per_daily_run: int = Field(
        default=3,
        ge=0,
        le=20,
        validation_alias=AliasChoices("MAX_FOLLOWUPS_PER_DAILY_RUN"),
    )
    max_research_generation_depth: int = Field(
        default=3,
        ge=0,
        le=10,
        validation_alias=AliasChoices("MAX_RESEARCH_GENERATION_DEPTH"),
    )
    max_queued_research_items: int = Field(
        default=20,
        ge=0,
        le=200,
        validation_alias=AliasChoices("MAX_QUEUED_RESEARCH_ITEMS"),
    )
    # Autopilot (see app/services/autopilot.py).
    autopilot_enabled: bool = Field(
        default=True, validation_alias=AliasChoices("AUTOPILOT_ENABLED")
    )
    autopilot_retests_per_night: int = Field(
        default=3, ge=0, le=20, validation_alias=AliasChoices("AUTOPILOT_RETESTS_PER_NIGHT")
    )
    # The idea generator only proposes holds at least this long. Short-hold
    # price rules in S&P 500 names were tested heavily and found little that
    # survived (mostly the 2020 rebound); slower signals trade less and so
    # survive realistic costs. Lower it to bring the fast families back.
    idea_min_holding_days: int = Field(
        default=20, ge=1, le=60, validation_alias=AliasChoices("IDEA_MIN_HOLDING_DAYS")
    )
    # Notify (macOS notification + a FAILED note in exports/autopilot) when a
    # nightly run fails or the circuit breaker stops it.
    autopilot_notify: bool = Field(
        default=True, validation_alias=AliasChoices("AUTOPILOT_NOTIFY")
    )
    autopilot_max_consecutive_failures: int = Field(
        default=3, ge=1, le=20,
        validation_alias=AliasChoices("AUTOPILOT_MAX_CONSECUTIVE_FAILURES"),
    )
    min_followup_priority: str = Field(
        default="MEDIUM",
        validation_alias=AliasChoices("MIN_FOLLOWUP_PRIORITY"),
    )

    # Backward-compatible attribute aliases used by older call sites
    @property
    def scheduler_enabled(self) -> bool:
        return self.research_scheduler_enabled

    @property
    def daily_research_cron_hour(self) -> int:
        return self.research_schedule_hour

    @property
    def daily_research_cron_minute(self) -> int:
        return self.research_schedule_minute

    @property
    def universe_path(self) -> Path:
        return Path(self.universe_config_path).resolve()

    @property
    def export_path(self) -> Path:
        return Path(self.export_dir).expanduser().resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
