from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


_APP_DIR = Path(__file__).resolve().parent        # .../app
_API_DIR = _APP_DIR.parent                      # .../api (or /app in Docker)
_ROOT_DIR = _API_DIR.parent if len(_API_DIR.parents) >= 2 else _API_DIR

_ENV_FILES = tuple(p for p in (_ROOT_DIR / ".env", _API_DIR / ".env") if p.exists())


class Settings(BaseSettings):
    """All settings come from environment variables, repo-root .env or apps/api/.env (later wins)."""

    model_config = SettingsConfigDict(env_file=_ENV_FILES or None,
        extra="ignore",)

    database_url: str = "postgresql+psycopg://twiggy:twiggy@localhost:5432/twiggy"
    auto_create_tables: bool = True

    # Auth
    eval_token_enabled: bool = True
    eval_token_ttl_hours: int = 24
    login_token_ttl_hours: int = 168
    eval_rate_limit_per_min: int = 120

    # Checkout rules (used from Day 2)
    preview_ttl_min: int = 5
    high_value_limit: int = 2000

    # ETA model (calibrate against the dataset: see TRACKER.md)
    min_per_km: float = 2.0
    handoff_min: int = 5
    default_travel_min: int = 15  # used only when no user location can be derived

    # Order simulator: whole lifecycle takes about eta_minutes * 3 seconds / sim_speed
    simulator_enabled: bool = True
    sim_speed: float = 1.0

    # Web
    cors_origins: str = "http://localhost:3000"


@lru_cache
def get_settings() -> Settings:
    return Settings()
