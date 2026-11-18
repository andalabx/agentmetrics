import os
import platform
from pathlib import Path as _Path

from pydantic import Field
from pydantic_settings import BaseSettings


def _data_dir() -> _Path:
    """Per-user data directory. Must match agentmetrics/daemon.py so that a server started by
    hand and the installed service open the same database."""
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

    class Config:
        env_file = (".env.local", ".env")
        extra = "ignore"


settings = Settings()
