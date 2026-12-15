from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """Central application configuration."""

    app_name: str = "Cadence"
    app_env: str = "development"
    debug: bool = False

    # Authentication
    jwt_secret: SecretStr = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7

    # CORS (comma-separated explicit origins; never wildcard with credentials)
    cors_origins: str = (
        "http://localhost:8000,http://127.0.0.1:8000,http://localhost:3000,http://127.0.0.1:3000"
    )

    def get_cors_origins(self) -> list[str]:
        """Return explicit trusted CORS origins configured via environment."""
        origins = [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
        return [origin for origin in origins if origin != "*"]

    # Database
    database_url: str = "sqlite:///./cadence.db"

    # Email configuration
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    mail_from: str | None = None

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


settings = Settings()
