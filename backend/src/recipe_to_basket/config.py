from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    app_env: str = "local"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    # "agent": the model picks products through the bounded agent loop when a key is set.
    # "fixed": the deterministic pipeline only. The demo can switch back without code changes.
    agent_mode: str = "agent"
    database_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/recipe_to_basket"

    model_config = SettingsConfigDict(
        env_file=REPOSITORY_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )


settings = Settings()
