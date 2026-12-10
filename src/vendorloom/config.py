"""Configuration for VendorLoom."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment settings for VendorLoom procurement & Make integration."""

    model_config = SettingsConfigDict(env_prefix="VENDORLOOM_", env_file=".env", extra="ignore")

    db_path: str = "data/vendorloom.db"
    api_key: str = "dev-vendorloom-key-change-me"
    host: str = "127.0.0.1"
    port: int = 8000
    auto_approve_limit_usd: float = 2500.0
    max_erp_retries: int = 3
    retry_backoff_seconds: float = 0.01


def get_settings() -> Settings:
    """Return configured Settings instance."""
    return Settings()
