import os
import platform
from pathlib import Path as _Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings


# Per-user data directory. Must match agentmetrics/daemon.py so that a server started by
# hand and the installed service open the same database.
def _data_dir() -> _Path:
    system = platform.system()
    if system == "Windows":
        d = _Path(os.environ.get("APPDATA", _Path.home())) / "AgentMetrics"
    elif system == "Darwin":
        d = _Path.home() / "Library" / "Application Support" / "AgentMetrics"
    else:
        xdg = os.environ.get("XDG_DATA_HOME", "")
        d = (_Path(xdg) if xdg else _Path.home() / ".local" / "share") / "agentmetrics"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _default_db_url() -> str:
    return f"sqlite:///{_data_dir() / 'agentmetrics.db'}"


class Settings(BaseSettings):
    DATABASE_URL: str = Field(default_factory=_default_db_url)
    ENVIRONMENT: str = "production"
    FRONTEND_URL: str = "http://localhost:3099"
    APP_URL: str = "http://localhost:3099"
    API_URL: str = "http://localhost:8099"
    bind_host: str = "127.0.0.1"
    MAX_REQUEST_BYTES: int = 10 * 1024 * 1024
    # Days to keep events; 0 keeps everything. Set AGENTMETRICS_RETENTION_DAYS to enable expiry.
    # Outgoing mail for email alert channels. Email channels are unavailable until SMTP_HOST is set.
    SMTP_HOST: str | None = Field(default=None, validation_alias="AGENTMETRICS_SMTP_HOST")
    SMTP_PORT: int = Field(default=587, validation_alias="AGENTMETRICS_SMTP_PORT")
    SMTP_USER: str | None = Field(default=None, validation_alias="AGENTMETRICS_SMTP_USER")
    SMTP_PASSWORD: str | None = Field(default=None, validation_alias="AGENTMETRICS_SMTP_PASSWORD")
    SMTP_FROM: str | None = Field(default=None, validation_alias="AGENTMETRICS_SMTP_FROM")
    # Port 465 always uses implicit TLS; otherwise STARTTLS is used unless turned off.
    SMTP_STARTTLS: bool = Field(default=True, validation_alias="AGENTMETRICS_SMTP_STARTTLS")
    RETENTION_DAYS: int = Field(default=0, ge=0, validation_alias="AGENTMETRICS_RETENTION_DAYS")

    # SQLAlchemy 2.1 made psycopg 3 the driver for a plain postgresql:// URL, but this package
    # ships psycopg2, so name it. Some hosts hand out the postgres:// spelling instead.
    @field_validator("DATABASE_URL")
    @classmethod
    def _use_the_shipped_postgres_driver(cls, url: str) -> str:
        for plain in ("postgresql://", "postgres://"):
            if url.startswith(plain):
                return "postgresql+psycopg2://" + url[len(plain) :]
        return url

    # FRONTEND_URL is the one origin allowed to call the API with credentials. A wildcard there
    # would let any website do so, so it is only accepted on a developer machine.
    @model_validator(mode="after")
    def _no_wildcard_origin_outside_development(self) -> "Settings":
        if self.ENVIRONMENT != "development" and "*" in self.FRONTEND_URL:
            raise ValueError(
                "FRONTEND_URL must be one address, not *, unless ENVIRONMENT=development"
            )
        return self

    class Config:
        env_file = (".env.local", ".env")
        extra = "ignore"


settings = Settings()
