from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/settings.py -> parents[2] is the repo root, where .env lives.
REPO_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT_ENV,
        env_file_encoding="utf-8",
        extra="ignore",  # .env also holds POSTGRES_* for docker compose
    )

    database_url: str
    # Signs the login cookies. Empty = a random one, so a restart logs everybody out.
    jwt_secret: str = ""
    demo_login: bool = False  # one-click login without a password, for the public demo
    osrm_url: str = "https://router.project-osrm.org"
    sim_company_slug: str | None = None  # the world to simulate; None = no simulator
    # Any OpenAI-compatible provider (ADR 0008). Empty = the agent is off.
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = ""
    llm_api_key: str = ""
    # Used when the first provider is busy or down (ADR 0023). Empty = no backup.
    llm_fallback_base_url: str = ""
    llm_fallback_model: str = ""
    llm_fallback_api_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()  # pyright: ignore[reportCallIssue]  # values come from env / .env
