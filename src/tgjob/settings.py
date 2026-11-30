from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class CommonSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "test", "production", "demo"] = "development"
    log_level: str = "INFO"


class ReaderSettings(CommonSettings):
    telegram_phone: str | None = None
    telegram_api_id: int | None = Field(default=None, ge=1)
    telegram_api_hash: SecretStr | None = None
    telegram_session_path: Path = Path("data/telegram.session")
    database_url: str = "sqlite+aiosqlite:///data/telegram_jobs.db"
    reader_internal_token: SecretStr | None = None
    cursor_signing_secret: SecretStr | None = None
    telegram_flood_sleep_threshold: int = Field(default=60, ge=0, le=300)
    telegram_request_concurrency: int = Field(default=1, ge=1, le=2)
    max_channels_per_sync: int = Field(default=200, ge=1, le=200)
    max_messages_per_channel_per_sync: int = Field(default=2000, ge=1, le=10000)
    max_sync_days: int = Field(default=30, ge=1, le=90)
    # >= 1: the overlap is what absorbs clock skew and posts that land during a read.
    sync_overlap_hours: int = Field(default=6, ge=1, le=48)
    message_retention_days: int = Field(default=120, ge=1)
    mcp_max_search_results: int = Field(default=200, ge=1, le=200)
    mcp_max_batch_searches: int = Field(default=20, ge=1, le=20)
    max_message_response_chars: int = Field(default=12000, ge=1000, le=50000)
    sync_queue_max_size: int = Field(default=5, ge=1, le=20)
    reader_host: str = "127.0.0.1"
    reader_port: int = Field(default=8001, ge=1, le=65535)
    trusted_hosts: Annotated[list[str], NoDecode] = ["localhost", "127.0.0.1", "tg-reader"]

    @field_validator("trusted_hosts", mode="before")
    @classmethod
    def split_hosts(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @model_validator(mode="after")
    def require_production_secrets(self) -> "ReaderSettings":
        if self.mcp_max_search_results < self.mcp_max_batch_searches:
            raise ValueError("MCP_MAX_SEARCH_RESULTS must be at least MCP_MAX_BATCH_SEARCHES")
        if self.app_env == "production":
            missing = [
                name
                for name, value in (
                    ("TELEGRAM_API_ID", self.telegram_api_id),
                    ("TELEGRAM_API_HASH", self.telegram_api_hash),
                    ("READER_INTERNAL_TOKEN", self.reader_internal_token),
                    ("CURSOR_SIGNING_SECRET", self.cursor_signing_secret),
                )
                if value is None or (isinstance(value, SecretStr) and not value.get_secret_value())
            ]
            if missing:
                raise ValueError(f"Missing production secrets: {', '.join(missing)}")
        if self.app_env == "demo":
            # Synthetic data, but the HTTP surface is still authenticated (fail closed).
            missing = [
                name
                for name, value in (
                    ("READER_INTERNAL_TOKEN", self.reader_internal_token),
                    ("CURSOR_SIGNING_SECRET", self.cursor_signing_secret),
                )
                if value is None or not value.get_secret_value()
            ]
            if missing:
                raise ValueError(f"Missing demo secrets: {', '.join(missing)}")
        return self

    def cursor_secret(self) -> bytes:
        secret = self.cursor_signing_secret or self.reader_internal_token
        if secret is None or not secret.get_secret_value():
            if self.app_env in {"test", "development"}:
                return f"{self.app_env}-only-cursor-secret".encode()
            raise ValueError("CURSOR_SIGNING_SECRET or READER_INTERNAL_TOKEN is required")
        return secret.get_secret_value().encode()


class GatewaySettings(CommonSettings):
    """Gateway-only config. Intentionally contains no Telegram credential fields."""

    reader_base_url: str = "http://tg-reader:8001"
    reader_internal_token: SecretStr | None = None
    mcp_auth_token: SecretStr | None = None
    http_client_timeout_seconds: float = Field(default=30, gt=0, le=120)
    mcp_max_search_results: int = Field(default=200, ge=1, le=200)
    mcp_max_batch_searches: int = Field(default=20, ge=1, le=20)
    mcp_host: str = "127.0.0.1"
    mcp_port: int = Field(default=8000, ge=1, le=65535)
    mcp_trusted_hosts: Annotated[list[str], NoDecode] = [
        "localhost",
        "127.0.0.1",
        "testserver",
        "mcp-gateway",
    ]

    @field_validator("mcp_trusted_hosts", mode="before")
    @classmethod
    def split_hosts(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @model_validator(mode="after")
    def require_production_secrets(self) -> "GatewaySettings":
        if self.mcp_max_search_results < self.mcp_max_batch_searches:
            raise ValueError("MCP_MAX_SEARCH_RESULTS must be at least MCP_MAX_BATCH_SEARCHES")
        if self.app_env == "production":
            missing = [
                name
                for name, value in (
                    ("READER_INTERNAL_TOKEN", self.reader_internal_token),
                    ("MCP_AUTH_TOKEN", self.mcp_auth_token),
                )
                if value is None or not value.get_secret_value()
            ]
            if missing:
                raise ValueError(f"Missing production secrets: {', '.join(missing)}")
        if self.app_env == "demo":
            missing = [
                name
                for name, value in (
                    ("READER_INTERNAL_TOKEN", self.reader_internal_token),
                    ("MCP_AUTH_TOKEN", self.mcp_auth_token),
                )
                if value is None or not value.get_secret_value()
            ]
            if missing:
                raise ValueError(f"Missing demo secrets: {', '.join(missing)}")
        return self


@lru_cache
def get_reader_settings() -> ReaderSettings:
    return ReaderSettings()


@lru_cache
def get_gateway_settings() -> GatewaySettings:
    return GatewaySettings()
