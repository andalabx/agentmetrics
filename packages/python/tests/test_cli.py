import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from agentmetrics import cli


def run_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["agentmetrics", *argv])
    return cli.main()


class Daemon:
    # Replaces the service functions, so no command touches the machine.
    def __init__(self, monkeypatch):
        self.calls = []
        from agentmetrics import daemon

        for name in ("install", "uninstall", "stop", "restart", "status"):
            monkeypatch.setattr(daemon, name, self.recorder(name))

    def recorder(self, name):
        def call(**kwargs):
            self.calls.append((name, kwargs))

        return call


class TestCommands:
    def test_no_command_prints_the_help(self, monkeypatch, capsys):
        run_cli(monkeypatch)
        assert "AgentMetrics - AI agent observability" in capsys.readouterr().out

    def test_service_commands_call_the_service_code(self, monkeypatch):
        daemon = Daemon(monkeypatch)
        monkeypatch.setattr(cli, "_has_server", lambda: True)
        run_cli(monkeypatch, "install", "--port", "9000", "--db", "sqlite:///x.db")
        run_cli(monkeypatch, "install")
        for command in ("uninstall", "stop", "restart"):
            run_cli(monkeypatch, command)
        run_cli(monkeypatch, "status", "--port", "9100")
        assert daemon.calls == [
            ("install", {"port": 9000, "db_url": "sqlite:///x.db"}),
            ("install", {"port": 8099, "db_url": ""}),
            ("uninstall", {}),
            ("stop", {}),
            ("restart", {}),
            ("status", {"port": 9100}),
        ]

    def test_service_commands_say_what_to_install_when_the_server_is_missing(
        self, monkeypatch, capsys
    ):
        monkeypatch.setattr(cli, "_has_server", lambda: False)
        with pytest.raises(SystemExit) as stopped:
            run_cli(monkeypatch, "stop")
        assert stopped.value.code == 1
        assert "pip install agentmetrics-server" in capsys.readouterr().out

    @pytest.mark.parametrize("command", ["dashboard", "start"])
    def test_dashboard_and_start_open_the_dashboard(self, monkeypatch, command):
        opened = []
        monkeypatch.setattr(cli, "_start_dashboard", lambda: opened.append(command))
        run_cli(monkeypatch, command)
        assert opened == [command]

    def test_has_server_looks_on_the_path(self, monkeypatch):
        monkeypatch.setattr("agentmetrics.cli.shutil.which", lambda name: "/bin/x")
        assert cli._has_server() is True
        monkeypatch.setattr("agentmetrics.cli.shutil.which", lambda name: None)
        assert cli._has_server() is False


class TestSetup:
    def capture(self, monkeypatch, result=0):
        seen = {}

        def run(options, system):
            seen["options"] = options
            return result

        monkeypatch.setattr("agentmetrics.setup.wizard.run", run)
        for name in (
            "AGENTMETRICS_SETUP_KEY",
            "AGENTMETRICS_SETUP_SERVER_SPEC",
            "AGENTMETRICS_SETUP_SDK_SPEC",
            "AGENTMETRICS_SETUP_NPM_SPEC",
            "AGENTMETRICS_SETUP_HERMES_SRC",
            "AGENTMETRICS_SETUP_OPENCLAW_SRC",
        ):
            monkeypatch.delenv(name, raising=False)
        return seen

    def test_every_flag_reaches_the_wizard(self, monkeypatch):
        seen = self.capture(monkeypatch)
        with pytest.raises(SystemExit) as done:
            run_cli(
                monkeypatch,
                "setup",
                "--yes",
                "--dry-run",
                "--agent",
                "python",
                "--agent",
                "hermes",
                "--no-service",
                "--url",
                "http://x:1",
                "--key",
                "k",
                "--port",
                "9000",
                "--docker",
                "--mcp",
                "--server",
                "--hermes-src",
                "/h",
                "--openclaw-src",
                "/o",
                "--server-spec",
                "srv",
                "--sdk-spec",
                "sdk",
                "--npm-spec",
                "npm",
                "--project-dir",
                "/p",
            )
        assert done.value.code == 0
        o = seen["options"]
        assert (o.yes, o.dry_run, o.agents, o.service) == (True, True, ["python", "hermes"], False)
        assert (o.url, o.key, o.port, o.docker, o.mcp, o.server) == (
            "http://x:1",
            "k",
            9000,
            True,
            True,
            True,
        )
        assert (o.hermes_src, o.openclaw_src, o.project_dir) == ("/h", "/o", "/p")
        assert (o.server_spec, o.sdk_spec, o.npm_spec) == ("srv", "sdk", "npm")

    def test_defaults_when_nothing_is_said(self, monkeypatch):
        seen = self.capture(monkeypatch)
        with pytest.raises(SystemExit):
            run_cli(monkeypatch, "setup")
        o = seen["options"]
        assert (o.yes, o.server, o.mcp, o.docker, o.port, o.service) == (
            False,
            None,
            None,
            None,
            8099,
            True,
        )
        assert (o.server_spec, o.sdk_spec, o.npm_spec) == (
            "agentmetrics-server",
            "agentmetrics",
            "agentmetrics",
        )

    def test_the_negative_flags_and_the_environment_are_honored(self, monkeypatch):
        seen = self.capture(monkeypatch)
        monkeypatch.setenv("AGENTMETRICS_SETUP_KEY", "from-env")
        monkeypatch.setenv("AGENTMETRICS_SETUP_SERVER_SPEC", "/local/api")
        monkeypatch.setenv("AGENTMETRICS_SETUP_SDK_SPEC", "/local/sdk")
        monkeypatch.setenv("AGENTMETRICS_SETUP_HERMES_SRC", "/local/hermes")
        with pytest.raises(SystemExit):
            run_cli(
                monkeypatch, "setup", "--no-server", "--no-mcp", "--no-docker", "--agent", "none"
            )
        o = seen["options"]
        assert (o.server, o.mcp, o.docker, o.agents) == (False, False, False, ["none"])
        assert o.key == "from-env" and o.server_spec == "/local/api" and o.sdk_spec == "/local/sdk"
        assert o.hermes_src == "/local/hermes"

    def test_a_flag_beats_the_environment_and_the_exit_code_is_the_wizards(self, monkeypatch):
        seen = self.capture(monkeypatch, result=2)
        monkeypatch.setenv("AGENTMETRICS_SETUP_KEY", "from-env")
        with pytest.raises(SystemExit) as done:
            run_cli(monkeypatch, "setup", "--key", "from-flag")
        assert done.value.code == 2 and seen["options"].key == "from-flag"


class TestDashboard:
    class Runs:
        def __init__(self, monkeypatch, code=0):
            self.calls = []
            self.code = code
            monkeypatch.setattr(
                "agentmetrics.cli.subprocess.run", lambda *a, **kw: self.record(a, kw)
            )

        def record(self, args, kwargs):
            self.calls.append((args[0], kwargs))
            return SimpleNamespace(returncode=self.code)

    def test_with_docker_and_a_checkout_it_uses_compose(self, monkeypatch):
        runs = self.Runs(monkeypatch)
        monkeypatch.setattr(cli, "_has_docker_compose", lambda: True)
        monkeypatch.setattr(cli, "_repo_root", lambda: "/repo")
        with pytest.raises(SystemExit) as done:
            cli._start_dashboard()
        assert done.value.code == 0
        assert runs.calls == [(["docker", "compose", "up"], {"cwd": "/repo"})]

    def test_without_a_server_it_installs_one_first(self, monkeypatch):
        runs = self.Runs(monkeypatch, code=3)
        monkeypatch.setattr(cli, "_has_docker_compose", lambda: False)
        monkeypatch.setattr(cli, "_has_server", lambda: False)
        with pytest.raises(SystemExit) as done:
            cli._start_dashboard()
        assert done.value.code == 3
        assert runs.calls[0][0] == [sys.executable, "-m", "pip", "install", "agentmetrics-server"]
        assert runs.calls[1][0] == ["agentmetrics-server", "--open"]

    def test_with_docker_but_no_checkout_it_falls_back_to_the_server(self, monkeypatch):
        runs = self.Runs(monkeypatch)
        monkeypatch.setattr(cli, "_has_docker_compose", lambda: True)
        monkeypatch.setattr(cli, "_repo_root", lambda: None)
        monkeypatch.setattr(cli, "_has_server", lambda: True)
        with pytest.raises(SystemExit):
            cli._start_dashboard()
        assert [c[0] for c in runs.calls] == [["agentmetrics-server", "--open"]]


class TestHelpers:
    @pytest.mark.parametrize("url", ["http://localhost:8099", "https://metrics.example.com"])
    def test_a_good_api_url_is_returned(self, url):
        assert cli._validate_api_url(url) == url

    @pytest.mark.parametrize(
        ("url", "message"), [("ftp://x", "must start with"), ("http://", "missing host")]
    )
    def test_a_bad_api_url_stops_with_a_reason(self, url, message):
        with pytest.raises(SystemExit, match=message):
            cli._validate_api_url(url)

    def test_docker_compose_is_found_only_when_the_command_works(self, monkeypatch):
        def result(error):
            def run(*a, **kw):
                if error:
                    raise error
                return SimpleNamespace(returncode=0)

            return run

        monkeypatch.setattr("agentmetrics.cli.subprocess.run", result(None))
        assert cli._has_docker_compose() is True
        monkeypatch.setattr("agentmetrics.cli.subprocess.run", result(FileNotFoundError()))
        assert cli._has_docker_compose() is False
        monkeypatch.setattr(
            "agentmetrics.cli.subprocess.run", result(subprocess.CalledProcessError(1, "x"))
        )
        assert cli._has_docker_compose() is False

    def test_the_checkout_is_found_by_its_compose_file(self, monkeypatch, tmp_path):
        (tmp_path / "docker-compose.yml").write_text("services: {}\n")
        nested = tmp_path / "packages" / "python" / "agentmetrics"
        nested.mkdir(parents=True)
        monkeypatch.setattr(cli, "__file__", str(nested / "cli.py"))
        assert cli._repo_root() == str(tmp_path)

    def test_no_compose_file_anywhere_above_means_no_checkout(self, monkeypatch, tmp_path):
        nested = tmp_path / "site-packages" / "agentmetrics"
        nested.mkdir(parents=True)
        monkeypatch.setattr(cli, "__file__", str(nested / "cli.py"))
        monkeypatch.setattr(os.path, "exists", lambda p: False)
        assert cli._repo_root() is None
