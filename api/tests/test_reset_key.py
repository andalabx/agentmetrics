# Replacing a lost main key from the machine that hosts the server.

import hashlib
import os
import stat
import sys

import cli
import pytest
from app.main import app
from app.services import key_file, key_reset
from fastapi.testclient import TestClient

from tests.conftest import TEST_API_KEY, TestingSessionLocal


def as_key(raw):
    return TestClient(app, headers={"X-API-Key": raw})


def make_key(client, scope):
    res = client.post("/v1/keys", json={"name": "k", "scope": scope})
    assert res.status_code == 201, res.text
    return res.json()["api_key"]


@pytest.fixture
def key_path(tmp_path, monkeypatch):
    path = tmp_path / "keys" / "initial_api_key"
    monkeypatch.setenv("AGENTMETRICS_KEY_FILE", str(path))
    return path


# The command opens the application's own session, so point it at the test database.
@pytest.fixture
def on_test_db(monkeypatch):
    monkeypatch.setattr("app.database.SessionLocal", TestingSessionLocal)


class TestResetMainKey:
    def test_the_old_key_stops_working_and_the_new_one_works(self, client, db):
        new_key, revoked = key_reset.reset_main_key(db)

        assert new_key.startswith("am_") and new_key != TEST_API_KEY and revoked == 0
        assert client.get("/v1/auth/me").status_code == 401
        assert as_key(new_key).get("/v1/auth/me").status_code == 200

    def test_only_a_hash_is_kept(self, client, db, org):
        new_key, _ = key_reset.reset_main_key(db)
        db.refresh(org)

        assert org.sdk_key_hash == hashlib.sha256(new_key.encode()).hexdigest()
        assert new_key not in org.sdk_key_hash

    def test_access_keys_keep_working_by_default(self, client, db):
        admin = make_key(client, "admin")
        key_reset.reset_main_key(db)

        assert as_key(admin).get("/v1/auth/me").status_code == 200

    def test_access_keys_can_be_revoked_with_the_reset(self, client, db):
        admin = make_key(client, "admin")
        make_key(client, "read")
        _, revoked = key_reset.reset_main_key(db, revoke_access_keys=True)

        assert revoked == 2
        assert as_key(admin).get("/v1/auth/me").status_code == 401

    def test_it_is_recorded_in_the_audit_log(self, client, db):
        new_key, _ = key_reset.reset_main_key(db, revoke_access_keys=True)

        entries = as_key(new_key).get("/v1/audit-log").json()["entries"]
        entry = next(e for e in entries if e["action"] == "api_key.reset")
        assert entry["details"] == {"via": "local command", "access_keys_revoked": 0}

    def test_a_database_without_a_workspace_is_reported(self, db):
        with pytest.raises(key_reset.NoWorkspaceError):
            key_reset.reset_main_key(db)

    def test_an_admin_access_key_can_also_rotate_a_lost_main_key(self, client):
        admin = make_key(client, "admin")
        res = as_key(admin).post("/v1/auth/rotate-key")

        assert res.status_code == 200
        assert as_key(res.json()["api_key"]).get("/v1/auth/me").status_code == 200


class TestCommand:
    def test_it_will_not_guess_without_a_terminal(self, client, on_test_db, monkeypatch, capsys):
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

        assert cli._do_reset_key(None, False, False) == 2
        assert "Add --yes" in capsys.readouterr().err
        assert client.get("/v1/auth/me").status_code == 200

    def test_declining_changes_nothing(self, client, on_test_db, monkeypatch, capsys):
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr("builtins.input", lambda _: "n")

        assert cli._do_reset_key(None, False, False) == 1
        assert "Nothing was changed" in capsys.readouterr().err
        assert client.get("/v1/auth/me").status_code == 200

    def test_no_answer_counts_as_no(self, client, on_test_db, monkeypatch, capsys):
        def closed_input(_prompt):
            raise EOFError

        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr("builtins.input", closed_input)

        assert cli._do_reset_key(None, False, False) == 1
        assert "Nothing was changed" in capsys.readouterr().err
        assert client.get("/v1/auth/me").status_code == 200

    def test_confirming_replaces_the_key_and_saves_it(
        self, client, on_test_db, key_path, monkeypatch, capsys
    ):
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr("builtins.input", lambda _: "y")

        assert cli._do_reset_key(None, False, False) == 0

        saved = key_path.read_text().strip()
        err = capsys.readouterr().err
        assert "The main key was reset" in err and saved in err
        assert client.get("/v1/auth/me").status_code == 401
        assert as_key(saved).get("/v1/auth/me").status_code == 200

    def test_yes_skips_the_question(self, client, on_test_db, key_path, capsys):
        assert cli._do_reset_key(None, True, False) == 0
        assert as_key(key_path.read_text().strip()).get("/v1/auth/me").status_code == 200

    def test_revoking_access_keys_is_reported(self, client, on_test_db, key_path, capsys):
        make_key(client, "ingest")

        assert cli._do_reset_key(None, True, True) == 0
        assert "Revoked   : 1 access key(s)" in capsys.readouterr().err

    def test_a_database_without_a_workspace_is_explained(self, db, on_test_db, key_path, capsys):
        assert cli._do_reset_key(None, True, False) == 1
        assert "no workspace" in capsys.readouterr().err

    def test_the_server_still_starts_with_no_command(self, monkeypatch):
        started = []
        monkeypatch.setattr(cli, "_do_serve", lambda *args: started.append(args))
        monkeypatch.setattr(sys, "argv", ["agentmetrics-server", "--port", "9001"])

        cli.serve()

        assert started == [("127.0.0.1", 9001, None, False)]


class TestRotationKeepsTheFileCurrent:
    def test_a_saved_file_gets_the_new_key(self, client, key_path):
        key_file.write_key_file("am_old")
        res = client.post("/v1/auth/rotate-key")

        assert key_path.read_text().strip() == res.json()["api_key"]

    def test_a_missing_file_is_not_brought_back(self, client, key_path):
        client.post("/v1/auth/rotate-key")

        assert not key_path.exists()


class TestKeyFile:
    def test_it_is_private_to_the_owner(self, key_path):
        assert key_file.write_key_file("am_secret") == key_path
        assert key_path.read_text() == "am_secret" + chr(10)
        if os.name == "posix":
            assert stat.S_IMODE(key_path.stat().st_mode) == 0o600

    def test_an_empty_setting_turns_the_file_off(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTMETRICS_KEY_FILE", "")

        assert key_file.write_key_file("am_secret") is None
        assert key_file.key_file_path() is None

    def test_a_new_key_replaces_the_old_one_in_the_file(self, key_path):
        key_file.write_key_file("am_old")
        key_file.write_key_file("am_new")

        assert key_path.read_text().strip() == "am_new"
