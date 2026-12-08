import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentmetrics import daemon

PG = "postgresql://metrics:s3cr3t-pw@db.internal:5432/agentmetrics"
posix_only = pytest.mark.skipif(os.name == "nt", reason="these write POSIX-private files")


class Machine:
    # A pretend operating system: every command is recorded and nothing outside tmp_path is touched.
    def __init__(self, monkeypatch, tmp_path, system, root=False, results=None):
        self.calls = []
        self.results = results or {}
        self.home = tmp_path
        monkeypatch.setattr("agentmetrics.daemon.platform.system", lambda: system)
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        monkeypatch.setattr(os, "geteuid", lambda: 0 if root else 1000, raising=False)
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        monkeypatch.setattr(daemon, "server_exe", lambda: "/opt/am/agentmetrics-server")
        monkeypatch.setattr(daemon, "_systemd_system_path", lambda: tmp_path / "etc" / "am.service")
        monkeypatch.setattr("agentmetrics.daemon.subprocess.run", self.run)

    def run(self, argv, **kwargs):
        self.calls.append(list(argv))
        for prefix, result in self.results.items():
            if argv[: len(prefix)] == list(prefix):
                return result
        return SimpleNamespace(returncode=0, stdout="active\n", stderr="")

    def commands(self):
        return [" ".join(c) for c in self.calls]


@pytest.fixture
def machine(monkeypatch, tmp_path):
    return lambda system, **kw: Machine(monkeypatch, tmp_path, system, **kw)


@posix_only
class TestLinux:
    def test_installing_writes_a_private_env_file_a_unit_and_starts_it(
        self, machine, tmp_path, capsys
    ):
        m = machine("Linux")
        daemon.install(port=9000, db_url=PG)
        env_file = tmp_path / "data" / "agentmetrics" / "server.env"
        assert env_file.read_text() == f"DATABASE_URL={PG}\n"
        assert (env_file.stat().st_mode & 0o777) == 0o600
        unit = (tmp_path / ".config" / "systemd" / "user" / "agentmetrics.service").read_text()
        assert '"/opt/am/agentmetrics-server" --port 9000' in unit and "s3cr3t" not in unit
        assert m.commands() == [
            "systemctl --user daemon-reload",
            "systemctl --user enable agentmetrics",
            "systemctl --user start agentmetrics",
        ]
        shown = capsys.readouterr().out
        assert "user systemd service" in shown and "s3cr3t" not in shown and "***" in shown

    def test_root_installs_the_system_service(self, machine, tmp_path):
        m = machine("Linux", root=True)
        daemon.install()
        assert (tmp_path / "etc" / "am.service").exists()
        assert m.commands()[0] == "systemctl daemon-reload"

    def test_the_default_database_is_sqlite_in_the_data_folder(self, machine, tmp_path):
        machine("Linux")
        daemon.install()
        env = (tmp_path / "data" / "agentmetrics" / "server.env").read_text()
        assert (
            env
            == f"DATABASE_URL=sqlite:///{tmp_path / 'data' / 'agentmetrics' / 'agentmetrics.db'}\n"
        )

    def test_start_stop_restart_and_uninstall(self, machine, tmp_path, capsys):
        m = machine("Linux")
        daemon.install()
        m.calls.clear()
        daemon.start()
        daemon.stop()
        daemon.restart()
        daemon.uninstall()
        assert m.commands()[:3] == [
            "systemctl --user start agentmetrics",
            "systemctl --user stop agentmetrics",
            "systemctl --user restart agentmetrics",
        ]
        assert "systemctl --user disable agentmetrics" in m.commands()
        assert not (tmp_path / ".config" / "systemd" / "user" / "agentmetrics.service").exists()
        out = capsys.readouterr().out
        assert "started" in out and "stopped" in out and "restarted" in out and "removed" in out

    def test_status_reports_the_service_and_the_health(self, machine, monkeypatch, capsys):
        machine("Linux")
        daemon.install()

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"{}"

        monkeypatch.setattr(
            "agentmetrics.daemon.urllib.request.urlopen", lambda url, timeout: Reply()
        )
        daemon.status(port=8123)
        out = capsys.readouterr().out
        assert "installed" in out and "active" in out and "OK (http://localhost:8123/health)" in out

    def test_status_when_nothing_is_installed_or_running(self, machine, monkeypatch, capsys):
        machine("Linux")

        def down(url, timeout):
            raise OSError("refused")

        monkeypatch.setattr("agentmetrics.daemon.urllib.request.urlopen", down)
        daemon.status()
        out = capsys.readouterr().out
        assert "not installed" in out and "UNREACHABLE" in out and "refused" in out


@posix_only
class TestMac:
    def test_installing_writes_a_plist_and_loads_it(self, machine, tmp_path, capsys):
        m = machine("Darwin")
        daemon.install(port=9001, db_url=PG)
        plist = tmp_path / "Library" / "LaunchAgents" / "com.agentmetrics.server.plist"
        text = plist.read_text()
        assert "com.agentmetrics.server" in text and "--port 9001" in text and "s3cr3t" not in text
        assert (
            m.commands()[0].startswith("launchctl unload")
            and "launchctl load -w" in m.commands()[1]
        )
        assert "launchd agent" in capsys.readouterr().out

    def test_lifecycle_commands_and_status(self, machine, tmp_path, monkeypatch, capsys):
        m = machine("Darwin")
        daemon.install()
        m.calls.clear()
        daemon.start()
        daemon.stop()
        daemon.restart()
        daemon.status()
        daemon.uninstall()
        commands = m.commands()
        assert any(c.startswith("launchctl load -w") for c in commands)
        assert any(c.startswith("launchctl unload") for c in commands)
        assert "launchctl list com.agentmetrics.server" in commands
        assert not (
            tmp_path / "Library" / "LaunchAgents" / "com.agentmetrics.server.plist"
        ).exists()
        assert "removed" in capsys.readouterr().out


@posix_only
class TestWindows:
    def test_installing_writes_a_script_and_a_scheduled_task(self, machine, tmp_path, capsys):
        m = machine("Windows")
        daemon.install(port=9002)
        script = (tmp_path / "appdata" / "AgentMetrics" / "run.bat").read_text()
        assert (
            '"/opt/am/agentmetrics-server" --port 9002' in script and "set DATABASE_URL=" in script
        )
        assert m.commands()[0].startswith("schtasks /create /tn AgentMetrics")
        assert m.commands()[1] == "schtasks /run /tn AgentMetrics"
        assert "Scheduled Task" in capsys.readouterr().out

    def test_a_refused_task_says_to_try_as_administrator(self, machine, capsys):
        machine(
            "Windows",
            results={
                ("schtasks", "/create"): SimpleNamespace(returncode=1, stdout="", stderr="denied")
            },
        )
        with pytest.raises(SystemExit) as stopped:
            daemon.install()
        assert stopped.value.code == 1
        err = capsys.readouterr().err
        assert "denied" in err and "Administrator" in err

    def test_lifecycle_commands_and_status(self, machine, capsys):
        m = machine("Windows")
        daemon.start()
        daemon.stop()
        daemon.restart()
        daemon.status()
        daemon.uninstall()
        commands = m.commands()
        assert (
            "schtasks /run /tn AgentMetrics" in commands
            and "schtasks /end /tn AgentMetrics" in commands
        )
        assert any(c.startswith("schtasks /query") for c in commands)
        assert "schtasks /delete /tn AgentMetrics /f" in commands


class TestRefusals:
    def test_without_the_server_installed_it_says_what_to_install(self, monkeypatch, capsys):
        monkeypatch.setattr(daemon, "server_exe", lambda: None)
        with pytest.raises(SystemExit) as stopped:
            daemon.install()
        assert (
            stopped.value.code == 1 and "pip install agentmetrics-server" in capsys.readouterr().err
        )

    def test_a_database_url_with_an_unknown_scheme_is_refused(self, machine):
        machine("Linux")
        with pytest.raises(SystemExit, match="Invalid database URL scheme"):
            daemon.install(db_url="mysql://x/y")

    def test_an_unknown_system_is_refused_clearly(self, machine, capsys):
        machine("Plan9")
        for action in (daemon.install, daemon.uninstall):
            with pytest.raises(SystemExit) as stopped:
                action()
            assert stopped.value.code == 1
        assert "Unsupported platform: Plan9" in capsys.readouterr().err


class TestPaths:
    @pytest.mark.parametrize(
        ("system", "tail"),
        [
            ("Linux", ("data", "agentmetrics")),
            ("Darwin", ("Library", "Application Support", "AgentMetrics")),
            ("Windows", ("appdata", "AgentMetrics")),
        ],
    )
    def test_the_data_and_log_folders_per_system(self, machine, tmp_path, system, tail):
        machine(system)
        data = daemon._data_dir()
        assert data == tmp_path.joinpath(*tail) and data.is_dir()
        assert daemon._log_dir().is_dir()

    def test_the_server_is_found_on_the_path_or_beside_python(self, monkeypatch, tmp_path):
        monkeypatch.setattr(
            "agentmetrics.daemon.shutil.which", lambda name: "/usr/bin/agentmetrics-server"
        )
        assert daemon.server_exe() == "/usr/bin/agentmetrics-server"
        monkeypatch.setattr("agentmetrics.daemon.shutil.which", lambda name: None)
        fake_python = tmp_path / "bin" / "python"
        fake_python.parent.mkdir()
        monkeypatch.setattr(sys, "executable", str(fake_python))
        assert daemon.server_exe() is None
        (tmp_path / "bin" / "agentmetrics-server").write_text("")
        assert daemon.server_exe() == str(tmp_path / "bin" / "agentmetrics-server")
        (tmp_path / "bin" / "agentmetrics-server").unlink()
        (tmp_path / "bin" / "agentmetrics-server.exe").write_text("")
        assert daemon.server_exe() == str(tmp_path / "bin" / "agentmetrics-server.exe")

    def test_validate_db_url_accepts_the_supported_schemes(self):
        for url in (
            "sqlite:///x.db",
            "postgresql://u@h/d",
            "postgresql+psycopg2://u@h/d",
            "postgres://u@h/d",
        ):
            assert daemon._validate_db_url(url) == url

    def test_a_password_in_a_url_with_no_username_is_still_masked(self):
        assert daemon.mask_db_url("postgresql://:pw@db:5432/x") == "postgresql://:***@db:5432/x"
