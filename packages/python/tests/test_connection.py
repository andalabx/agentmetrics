# How an SDK learns the server address and key when the code does not say.

import json
import os
import stat
import sys

import pytest

from agentmetrics import connection
from agentmetrics.tracker import Tracker


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    for name in ("AGENTMETRICS_URL", "AGENTMETRICS_API_KEY", "AGENTMETRICS_CONNECTION_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENTMETRICS_CONNECTION_FILE", str(tmp_path / "connection.json"))
    return tmp_path


def test_the_file_lives_in_the_users_config_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTMETRICS_CONNECTION_FILE")
    monkeypatch.setattr(sys, "platform", "linux")
    assert (
        connection.connection_path({}, tmp_path)
        == tmp_path / ".config" / "agentmetrics" / "connection.json"
    )
    assert connection.connection_path({"XDG_CONFIG_HOME": str(tmp_path / "x")}, tmp_path) == (
        tmp_path / "x" / "agentmetrics" / "connection.json"
    )
    monkeypatch.setattr(sys, "platform", "win32")
    assert connection.connection_path({"APPDATA": str(tmp_path / "ad")}, tmp_path) == (
        tmp_path / "ad" / "agentmetrics" / "connection.json"
    )


def test_the_environment_can_name_the_file(tmp_path):
    assert connection.connection_path() == tmp_path / "connection.json"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_the_file_is_private_and_replaced_whole(clean):
    path = connection.save_connection("http://localhost:8099", "am_ingest_x")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert json.loads(path.read_text()) == {
        "url": "http://localhost:8099",
        "api_key": "am_ingest_x",
    }
    connection.save_connection("http://other:1", "am_ingest_y")
    assert connection.load_connection()["api_key"] == "am_ingest_y"
    assert not list(clean.glob("*.tmp"))


def test_a_missing_or_broken_file_says_nothing(clean):
    assert connection.load_connection() == {}
    (clean / "connection.json").write_text("not json")
    assert connection.load_connection() == {}
    (clean / "connection.json").write_text(json.dumps({"url": 5, "api_key": "k", "other": "x"}))
    assert connection.load_connection() == {"api_key": "k"}


def test_the_order_is_arguments_then_environment_then_file(monkeypatch):
    assert connection.resolve() == ("", "http://localhost:8099")
    connection.save_connection("http://file:1", "from-file")
    assert connection.resolve() == ("from-file", "http://file:1")
    monkeypatch.setenv("AGENTMETRICS_API_KEY", "from-env")
    monkeypatch.setenv("AGENTMETRICS_URL", "http://env:2")
    assert connection.resolve() == ("from-env", "http://env:2")
    assert connection.resolve("from-code", "http://code:3") == ("from-code", "http://code:3")
    assert connection.resolve("from-code") == ("from-code", "http://env:2")


def test_configure_with_nothing_uses_the_connection():
    connection.save_connection("http://file:1", "from-file")
    t = Tracker()
    t.configure(allow_insecure=True)
    assert t._api_key == "from-file" and t._client is not None
    assert t._client.base_url.rstrip("/") == "http://file:1"


def test_configure_with_arguments_still_wins():
    connection.save_connection("http://file:1", "from-file")
    t = Tracker()
    t.configure(api_key="mine", base_url="http://localhost:9", allow_insecure=True)
    assert t._client is not None
    assert t._api_key == "mine" and t._client.base_url.rstrip("/") == "http://localhost:9"


def test_a_program_that_never_configures_reports_when_a_key_exists(monkeypatch):
    monkeypatch.setenv("AGENTMETRICS_API_KEY", "from-env")
    t = Tracker()
    assert t.is_configured is True and t._api_key == "from-env"


def test_with_no_key_anywhere_it_stays_unconfigured():
    t = Tracker()
    assert t.is_configured is False and t._client is None
    # asking again does not try again
    assert t.is_configured is False
