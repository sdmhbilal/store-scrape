from datetime import time
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    """Settings read from environment variables. Secrets have no defaults."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5433

    typesense_url: str = "http://127.0.0.1:8108"
    typesense_api_key: SecretStr

    bigcommerce_store_hash: str = Field(default="", pattern=r"^[a-z0-9]*$")
    bigcommerce_access_token: SecretStr = SecretStr("")

    # The public demo: nothing can be changed through the API.
    read_only: bool = False
    cloud_database_url: SecretStr = SecretStr("")

    log_level: str = "INFO"
    topdawg_live_scraping: bool = False
    topdawg_permission_file: Path = Path(__file__).parents[3] / "docs" / "permission.txt"
    daily_update_time: time = time(3, 0)
    daily_update_timezone: ZoneInfo = ZoneInfo("UTC")
    topdawg_requests_per_second: float = Field(default=1.0, gt=0, le=2)

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
