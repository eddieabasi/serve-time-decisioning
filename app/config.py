"""Runtime configuration loaded from environment variables.

Secrets are never hardcoded. Cloud Run should inject Secret Manager values
as environment variables. An optional startup-only Secret Manager fetch is
available when SECRET_MANAGER_ENABLED=true; it is never called on /decide.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "serve-time-decisioning"
    environment: str = "local"
    log_level: str = "INFO"
    latency_budget_ms: int = 80

    rules_path: Path = ROOT / "app" / "decision" / "default_rules.json"
    context_path: Path = ROOT / "app" / "cache" / "default_context.json"

    gemini_mode: Literal["off", "mock", "live"] = "off"
    gemini_model: str = "gemini-2.0-flash"
    gemini_timeout_ms: int = 15
    gemini_api_key: str | None = None

    pubsub_enabled: bool = False
    pubsub_topic: str = "serve-decisions"
    gcp_project: str | None = None

    admin_token: str | None = Field(default=None)

    secret_manager_enabled: bool = False
    gemini_api_key_secret: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()


def clear_settings_cache() -> None:
    get_settings.cache_clear()
