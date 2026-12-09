from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(min_length=1)
    jwt_secret: SecretStr = Field(min_length=32)
    access_token_ttl_minutes: int = Field(default=15, gt=0)
    refresh_token_ttl_days: int = Field(default=30, gt=0)
    inbound_email_domain: str = Field(default="in.landed.local", min_length=1)
    inbound_webhook_secret: SecretStr = Field(min_length=32)
    inbound_max_bytes: int = Field(default=5 * 1024 * 1024, gt=0)
    job_boards_file: str = Field(default="config/job_boards.toml", min_length=1)

    @field_validator("inbound_email_domain")
    @classmethod
    def _normalize_inbound_email_domain(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("inbound_email_domain must not be empty")
        return normalized

    @field_validator("job_boards_file")
    @classmethod
    def _normalize_job_boards_file(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("job_boards_file must not be empty")
        return normalized

    @field_validator("inbound_webhook_secret")
    @classmethod
    def _validate_inbound_webhook_secret(cls, value: SecretStr) -> SecretStr:
        min_secret_length = 32
        if len(value.get_secret_value().strip()) < min_secret_length:
            raise ValueError(
                f"inbound_webhook_secret must be at least {min_secret_length} characters"
            )
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and cache application settings once at startup."""
    return Settings()
