from functools import lru_cache

from pydantic import Field, SecretStr, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Annotated

Slug = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]{1,100}$")]
StartNumber = Annotated[int, Field(ge=0, le=2_147_483_647)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: SecretStr = SecretStr("")
    api_id: int = 0
    api_hash: SecretStr = SecretStr("")
    telegram_session: SecretStr = SecretStr("")
    database_url: str = "sqlite+aiosqlite:///./tracker.db"
    collections: dict[Slug, StartNumber] = Field(default_factory=dict)
    popular_collections: list[Slug] = Field(default_factory=list)
    discover_collections: bool = True
    discovery_interval: float = Field(1800, ge=10)
    popular_interval: float = Field(30, ge=1)
    regular_interval: float = Field(120, ge=1)
    empty_limit: int = Field(4, ge=1, le=100)
    lookahead: int = Field(24, ge=1, le=1000)
    scan_batch: int = Field(12, ge=1, le=100)
    gap_retry_interval: float = Field(3600, ge=1)
    mtproto_rps: float = Field(1, gt=0, le=10)
    web_rps: float = Field(0.5, gt=0, le=10)
    web_fallback: bool = True
    request_attempts: int = Field(3, ge=1, le=8)
    card_font: str | None = None
    log_level: str = "INFO"


@lru_cache
def settings() -> Settings:
    return Settings()
