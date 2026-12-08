from pathlib import Path

import pytest
from app import config
from pydantic import ValidationError


def test_a_wildcard_frontend_origin_is_refused_outside_development():
    with pytest.raises(ValidationError, match="not \\*"):
        config.Settings(FRONTEND_URL="*", ENVIRONMENT="production")
    assert config.Settings(FRONTEND_URL="*", ENVIRONMENT="development").FRONTEND_URL == "*"
    assert config.Settings(FRONTEND_URL="https://metrics.example.com").FRONTEND_URL


@pytest.mark.parametrize(
    ("system", "env", "expected_tail"),
    [
        ("Linux", {"XDG_DATA_HOME": "{tmp}/xdg"}, "xdg/agentmetrics"),
        ("Linux", {}, ".local/share/agentmetrics"),
        ("Darwin", {}, "Library/Application Support/AgentMetrics"),
        ("Windows", {"APPDATA": "{tmp}/appdata"}, "appdata/AgentMetrics"),
    ],
)
def test_default_database_lives_in_the_per_user_data_directory(
    monkeypatch, tmp_path, system, env, expected_tail
):
    monkeypatch.setattr(config.platform, "system", lambda: system)
    monkeypatch.setattr(config._Path, "home", classmethod(lambda cls: tmp_path))
    for var in ("XDG_DATA_HOME", "APPDATA"):
        monkeypatch.delenv(var, raising=False)
    for var, value in env.items():
        monkeypatch.setenv(var, value.format(tmp=tmp_path.as_posix()))

    url = config._default_db_url()
    assert url.startswith("sqlite:///")
    path = Path(url.removeprefix("sqlite:///"))
    assert path.name == "agentmetrics.db"
    assert path.parent.as_posix().endswith(expected_tail)
    assert path.parent.is_dir()


# api/app/config.py and the installed-service module must open the same database.
def test_server_and_service_agree_on_the_data_directory():
    daemon_src = (
        Path(__file__).parents[2] / "packages" / "python" / "agentmetrics" / "daemon.py"
    ).read_text()
    for fragment in (
        '"AgentMetrics"',
        '"Application Support"',
        '"agentmetrics"',
        "XDG_DATA_HOME",
        "APPDATA",
    ):
        assert fragment in daemon_src
        assert fragment in Path(config.__file__).read_text()


def test_a_plain_postgres_url_names_the_driver_that_is_shipped():
    from app.config import Settings

    for given in ("postgresql://u:p@db.example.com:5432/m", "postgres://u:p@db.example.com:5432/m"):
        assert Settings(DATABASE_URL=given).DATABASE_URL == (
            "postgresql+psycopg2://u:p@db.example.com:5432/m"
        )
    explicit = "postgresql+psycopg://u:p@db.example.com/m"
    assert Settings(DATABASE_URL=explicit).DATABASE_URL == explicit
    assert Settings(DATABASE_URL="sqlite:///x.db").DATABASE_URL == "sqlite:///x.db"
