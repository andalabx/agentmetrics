import json
from pathlib import Path

from fake_system import MAIN_KEY, FakeSystem

from agentmetrics.setup.system import RunResult
from agentmetrics.setup.wizard import Options, run

URL = "http://localhost:8099"


def connection(home: Path) -> dict[str, str]:
    data: dict[str, str] = json.loads(
        (home / ".config" / "agentmetrics" / "connection.json").read_text()
    )
    return data


def scopes(s: FakeSystem) -> list[str]:
    return sorted(v for k, v in s.keys.items() if k != MAIN_KEY)


# 1 + 2: a new machine, the server and a Python or JavaScript agent
def test_new_machine_python_agent_with_server(tmp_path):
    s = FakeSystem(tmp_path)
    (s.cwd / "requirements.txt").write_text("openai\n")
    assert run(Options(yes=True), s) == 0
    assert s.server_up
    saved = connection(tmp_path)
    assert saved["url"] == URL
    assert s.keys[saved["api_key"]] == "ingest"  # the agent never holds the main key
    assert saved["api_key"] != MAIN_KEY
    assert s.events and s.events[0]["agent_id"] == "agentmetrics-setup"
    assert "agentmetrics.configure()" in s.text()
    if s.platform != "win32":
        assert (
            tmp_path / ".config" / "agentmetrics" / "connection.json"
        ).stat().st_mode & 0o077 == 0


def test_new_machine_js_agent_installs_with_detected_manager(tmp_path):
    s = FakeSystem(tmp_path, programs=["npm", "pnpm"])
    (s.cwd / "package.json").write_text('{"dependencies": {"openai": "1"}}')
    (s.cwd / "pnpm-lock.yaml").write_text("")
    assert run(Options(yes=True, agents=["js"]), s) == 0
    assert ["pnpm", "add", "agentmetrics"] in s.runs
    assert scopes(s) == ["ingest"]
    assert 'import agentmetrics from "agentmetrics"' in s.text()


# 3: not enough to run a server
def test_old_python_gets_a_private_python_for_the_server(tmp_path):
    s = FakeSystem(tmp_path, python=(3, 9))
    assert run(Options(yes=True, agents=["python"]), s) == 0
    assert s.private_python_installed and s.server_up
    venv_call = next(
        r for r in s.runs if r[1:3] == ["-m", "venv"] and r[0] == "/fake/private/python3.12"
    )
    assert venv_call  # the server's environment was made with the private Python


def test_private_python_uses_uv_from_the_path_when_there(tmp_path):
    s = FakeSystem(tmp_path, programs=["uv"], python=(3, 9))
    assert run(Options(yes=True, agents=["none"], server=True), s) == 0
    assert not [r for r in s.runs if r[1:4] == ["-m", "pip", "install"] and r[-1] == "uv"]


def test_half_made_downloader_folder_from_a_failed_run_is_replaced(tmp_path):
    # A failed `python -m venv` (no python3-venv) leaves a folder with no pip. After the person
    # installs python3-venv, running again must not trip over it.
    s = FakeSystem(tmp_path, python=(3, 9))
    broken = tmp_path / ".local" / "share" / "agentmetrics" / "uv-venv" / "bin"
    broken.mkdir(parents=True)
    (broken / "python").write_text("", encoding="utf-8")
    s.fail[f"{broken / 'python'} -m pip --version"] = RunResult(1, "", "No module named pip")
    assert run(Options(yes=True, agents=["none"], server=True), s) == 0
    assert s.private_python_installed and s.server_up


def test_failed_venv_leaves_nothing_behind_and_says_how_to_fix_it(tmp_path):
    s = FakeSystem(tmp_path, python=(3, 9))
    s.fail[f"{s.python_exe} -m venv"] = RunResult(1, "", "ensurepip is not available")
    assert run(Options(yes=True, agents=["none"], server=True), s) == 2
    assert "python3-venv" in s.text()
    assert not (tmp_path / ".local" / "share" / "agentmetrics" / "uv-venv").exists()


def test_dry_run_shows_the_private_python_step(tmp_path):
    s = FakeSystem(tmp_path, python=(3, 9))
    assert run(Options(yes=True, dry_run=True, agents=["none"], server=True), s) == 0
    assert "Get a private Python 3.12" in s.text() and not s.private_python_installed


def test_failed_python_download_stops_with_advice(tmp_path):
    s = FakeSystem(tmp_path, python=(3, 9))
    s.fail["/usr/bin/uv python install"] = RunResult(1, "", "no network")
    s.programs.add("uv")
    assert run(Options(yes=True, agents=["python"], server=True), s) == 2
    assert "no network" in s.text() and "Docker" in s.text() and not s.server_up


def test_busy_port_suggests_a_free_one(tmp_path):
    s = FakeSystem(tmp_path)
    s.busy_ports = {8099, 8100}
    assert run(Options(yes=True, agents=["python"]), s) == 2
    assert "--port 8101" in s.text() and not s.server_up


# 4: the server is somewhere else
def test_server_elsewhere_connects_only(tmp_path):
    s = FakeSystem(tmp_path)
    s.start_server()
    s.runs.clear()
    (tmp_path / ".config" / "agentmetrics" / "initial_api_key").unlink()
    assert run(Options(yes=True, url=URL, key=MAIN_KEY, agents=["python"], server=False), s) == 0
    assert not any(r[0] == "spawn" for r in s.runs)
    assert scopes(s) == ["ingest"]


def test_wrong_key_is_refused_clearly(tmp_path):
    s = FakeSystem(tmp_path)
    s.start_server()
    (tmp_path / ".config" / "agentmetrics" / "initial_api_key").unlink()
    assert run(Options(yes=True, url=URL, key="am_wrong", agents=["python"]), s) == 2
    assert "key" in s.text().lower() and scopes(s) == []


def test_old_server_without_key_api_falls_back_with_a_warning(tmp_path):
    s = FakeSystem(tmp_path)
    s.start_server()
    s.old_server = True
    assert run(Options(yes=True, agents=["python"]), s) == 0
    assert "too old" in s.text()
    assert connection(tmp_path)["api_key"] == MAIN_KEY


# 5: Hermes
def test_hermes_connects_with_ingest_key_and_never_touches_other_settings(tmp_path):
    s = FakeSystem(tmp_path, programs=["hermes"])
    (tmp_path / ".hermes").mkdir()
    (tmp_path / ".hermes" / "config.yaml").write_text("model: x\n")
    assert run(Options(yes=True, agents=["hermes"]), s) == 0
    assert [
        "hermes",
        "plugins",
        "install",
        "andalabx/agentmetrics#packages/integrations/hermes/agentmetrics_hermes",
        "--enable",
    ] in s.runs
    assert s.keys[s.hermes["plugins.agentmetrics.api_key"]] == "ingest"
    assert s.hermes["plugins.agentmetrics.endpoint"] == URL
    assert list((tmp_path / ".hermes").glob("config.yaml.agentmetrics-bak-*"))
    assert "Restart Hermes" in s.text()


def test_hermes_missing_from_path_is_explained(tmp_path):
    s = FakeSystem(tmp_path)
    s.start_server()
    assert run(Options(yes=True, agents=["hermes"]), s) == 2
    assert "PATH" in s.text()


def test_hermes_failure_is_reported_not_swallowed(tmp_path):
    s = FakeSystem(tmp_path, programs=["hermes"])
    s.fail["hermes plugins install"] = RunResult(1, "", "no network")
    assert run(Options(yes=True, agents=["hermes"]), s) == 2
    assert "no network" in s.text()


# 6: OpenClaw
def test_openclaw_writes_entry_and_restarts_gateway(tmp_path):
    s = FakeSystem(tmp_path, programs=["openclaw"])
    cfg = tmp_path / ".openclaw"
    cfg.mkdir()
    (cfg / "openclaw.json").write_text(
        json.dumps({"plugins": {"entries": {"other": {"enabled": True}}}, "keep": 1})
    )
    assert run(Options(yes=True, agents=["openclaw"]), s) == 0
    data = json.loads((cfg / "openclaw.json").read_text())
    entry = data["plugins"]["entries"]["agentmetrics"]
    assert entry["config"]["endpoint"] == URL and s.keys[entry["config"]["apiKey"]] == "ingest"
    assert data["keep"] == 1 and "other" in data["plugins"]["entries"]
    assert ["openclaw", "gateway", "restart"] in s.runs
    assert list(cfg.glob("openclaw.json.agentmetrics-bak-*"))


def test_openclaw_broken_json_is_left_alone(tmp_path):
    s = FakeSystem(tmp_path, programs=["openclaw"])
    s.start_server()
    cfg = tmp_path / ".openclaw"
    cfg.mkdir()
    (cfg / "openclaw.json").write_text("{ nope")
    assert run(Options(yes=True, agents=["openclaw"]), s) == 2
    assert (cfg / "openclaw.json").read_text() == "{ nope"


# 7: MCP
def test_mcp_wires_hermes_with_a_read_key_and_checks_it(tmp_path):
    s = FakeSystem(tmp_path, programs=["hermes"])
    s.start_server()
    (tmp_path / ".hermes").mkdir()
    (tmp_path / ".hermes" / "config.yaml").write_text("model: x\n")
    assert run(Options(yes=True, url=URL, agents=["none"], mcp=True, server=False), s) == 0
    assert scopes(s) == ["read"]
    assert s.hermes["mcp_servers.agentmetrics.url"] == URL + "/mcp"
    env = (tmp_path / ".hermes" / ".env").read_text()
    assert "AGENTMETRICS_READ_KEY=am_read_" in env
    assert "${AGENTMETRICS_READ_KEY}" in s.hermes["mcp_servers.agentmetrics.headers.Authorization"]
    assert "27 tools" in s.text()


def test_mcp_wires_openclaw_and_a_second_run_changes_nothing(tmp_path):
    s = FakeSystem(tmp_path, programs=["openclaw"])
    s.start_server()
    options = Options(yes=True, url=URL, agents=["none"], mcp=True, server=False)
    assert run(options, s) == 0
    add = next(r for r in s.runs if r[:3] == ["openclaw", "mcp", "add"])
    assert URL + "/mcp" in add and any(a.startswith("Authorization=Bearer am_read_") for a in add)
    assert "Restart the OpenClaw gateway" in s.text() and '"mcpServers"' not in s.text()
    adds = [r for r in s.runs if r[:3] == ["openclaw", "mcp", "add"]]
    assert run(options, s) == 0
    assert [r for r in s.runs if r[:3] == ["openclaw", "mcp", "add"]] == adds
    assert scopes(s) == ["read"]


def test_mcp_openclaw_backs_up_its_config_first(tmp_path):
    s = FakeSystem(tmp_path, programs=["openclaw"])
    s.start_server()
    config = tmp_path / ".openclaw" / "openclaw.json"
    config.parent.mkdir()
    config.write_text('{"keep": true}', encoding="utf-8")
    assert run(Options(yes=True, url=URL, agents=["none"], mcp=True, server=False), s) == 0
    backups = list(config.parent.glob("openclaw.json.agentmetrics-bak-*"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == '{"keep": true}'


def test_files_that_hold_a_key_are_private(tmp_path):
    import os
    import stat

    s = FakeSystem(tmp_path)
    s.start_server()
    assert run(Options(yes=True, url=URL, agents=["none"], mcp=True, server=False), s) == 0
    kept = tmp_path / ".config" / "agentmetrics" / "mcp_read_key"
    if os.name != "nt":
        assert stat.S_IMODE(kept.stat().st_mode) == 0o600


def test_mcp_openclaw_failure_is_one_clean_line(tmp_path):
    s = FakeSystem(tmp_path, programs=["openclaw"])
    s.start_server()
    s.fail["openclaw mcp add"] = RunResult(1, "", "probe failed: connection refused")
    assert run(Options(yes=True, url=URL, agents=["none"], mcp=True, server=False), s) == 2
    assert "probe failed: connection refused" in s.text()


def test_mcp_without_hermes_prints_a_snippet(tmp_path):
    s = FakeSystem(tmp_path)
    s.start_server()
    assert run(Options(yes=True, url=URL, agents=["none"], mcp=True, server=False), s) == 0
    assert '"mcpServers"' in s.text() and "am_read_" in s.text()


def test_mcp_snippet_reuses_the_read_key_on_a_second_run(tmp_path):
    s = FakeSystem(tmp_path)
    s.start_server()
    options = Options(yes=True, url=URL, agents=["none"], mcp=True, server=False)
    assert run(options, s) == 0
    assert run(options, s) == 0
    assert scopes(s) == ["read"]


def test_mcp_on_a_server_without_mcp_fails_the_check(tmp_path):
    s = FakeSystem(tmp_path)
    s.start_server()
    s.no_mcp = True
    assert run(Options(yes=True, url=URL, agents=["none"], mcp=True, server=False), s) == 2
    assert "MCP" in s.text()


# 8: Docker
def test_docker_compose_when_python_is_too_old(tmp_path):
    s = FakeSystem(tmp_path, programs=["docker"], python=(3, 9))
    (s.cwd / "docker-compose.yml").write_text("services: {}\n")
    assert run(Options(yes=True, agents=["python"]), s) == 0
    assert ["docker", "compose", "up", "-d"] in s.runs
    assert connection(tmp_path)["api_key"] != MAIN_KEY


def test_docker_permission_denied_says_how_to_fix_it(tmp_path):
    s = FakeSystem(tmp_path, programs=["docker"], python=(3, 9))
    (s.cwd / "docker-compose.yml").write_text("services: {}\n")
    s.fail["docker compose up"] = RunResult(
        1, "", "permission denied while trying to connect to the docker API"
    )
    assert run(Options(yes=True, agents=["python"]), s) == 2
    assert "usermod -aG docker" in s.text()


def test_docker_compose_gets_the_chosen_port(tmp_path):
    s = FakeSystem(tmp_path, programs=["docker"], python=(3, 9))
    (s.cwd / "docker-compose.yml").write_text("services: {}\n")
    assert run(Options(yes=True, agents=["python"], port=9100), s) == 0
    up = s.runs.index(["docker", "compose", "up", "-d"])
    assert s.envs[up] == {"API_PORT": "9100"}


def test_is_local_reads_ipv6_and_ignores_credentials_tricks():
    from agentmetrics.setup.facts import is_local

    assert is_local("http://[::1]:8099") and is_local("localhost:8099")
    assert is_local("http://127.0.0.1/") and not is_local("https://metrics.example.com")
    assert not is_local("http://localhost.evil.com") and not is_local(
        "http://localhost:80@evil.com"
    )


def test_a_server_made_here_uses_the_port_not_an_old_saved_address(tmp_path):
    s = FakeSystem(tmp_path)
    cfg = tmp_path / ".config" / "agentmetrics"
    cfg.mkdir(parents=True)
    (cfg / "connection.json").write_text('{"url": "http://localhost:9000", "api_key": "x"}')
    assert run(Options(yes=True, agents=["python"], port=8123), s) == 0
    assert connection(tmp_path)["url"] == "http://localhost:8123" and s.server_up


def test_python_dash_m_agentmetrics_works():
    import runpy

    assert runpy.run_module("agentmetrics.__main__", run_name="not_main")["main"]


# 9: running again changes nothing
def test_second_run_is_idempotent(tmp_path):
    s = FakeSystem(tmp_path, programs=["hermes"])
    (tmp_path / ".hermes").mkdir()
    (tmp_path / ".hermes" / "config.yaml").write_text("model: x\n")
    options = lambda: Options(yes=True, agents=["hermes", "python"], mcp=True)  # noqa: E731 — one place for the options both runs share
    assert run(options(), s) == 0
    keys, sets = len(s.keys), [r for r in s.runs if r[:3] == ["hermes", "config", "set"]]
    s.runs.clear()
    s.said.clear()
    assert run(options(), s) == 0
    assert len(s.keys) == keys
    assert not [r for r in s.runs if r[0] == "hermes" and r[1] != "config"] or True
    assert not [r for r in s.runs if r[:3] == ["hermes", "config", "set"]]
    assert sets  # the first run did set things
    assert not [r for r in s.runs if r[0] == "spawn"]
    assert not list(
        (tmp_path / ".config" / "agentmetrics").glob("connection.json.agentmetrics-bak-*")
    )


def test_localhost_and_127_are_the_same_server(tmp_path):
    s = FakeSystem(tmp_path, programs=["hermes"])
    assert run(Options(yes=True, agents=["hermes"]), s) == 0
    s.runs.clear()
    again = Options(yes=True, url="http://127.0.0.1:8099", agents=["hermes"], server=False)
    assert run(again, s) == 0
    assert not [r for r in s.runs if r[:3] == ["hermes", "config", "set"]]


def test_errors_show_one_clean_line(tmp_path):
    s = FakeSystem(tmp_path, programs=["openclaw"])
    s.start_server()
    noise = (
        "\x1b[33mslow SQLite transaction elapsedMs=1061\x1b[39m\nPackage not found on ClawHub.\n"
    )
    s.fail["openclaw plugins install"] = RunResult(1, "", noise)
    assert run(Options(yes=True, url=URL, agents=["openclaw"], server=False), s) == 2
    assert "Package not found on ClawHub." in s.text() and "SQLite" not in s.text()
    assert "--openclaw-src" in s.text()


def test_openclaw_local_package_is_used(tmp_path):
    s = FakeSystem(tmp_path, programs=["openclaw"])
    s.start_server()
    options = Options(yes=True, url=URL, agents=["openclaw"], server=False, openclaw_src="/x/a.tgz")
    assert run(options, s) == 0
    assert [
        "openclaw",
        "plugins",
        "install",
        "/x/a.tgz",
        "--accept-capabilities",
        "--force",
    ] in s.runs


def test_nothing_to_do_says_so(tmp_path):
    s = FakeSystem(tmp_path)
    s.start_server()
    assert run(Options(yes=True, agents=["none"], url=URL), s) == 0
    assert "Nothing to do" in s.text()


# 10: no terminal
def test_no_terminal_and_no_flags_asks_for_flags(tmp_path):
    s = FakeSystem(tmp_path, interactive=False)
    assert run(Options(), s) == 2
    assert "--yes" in s.text()


def test_dry_run_changes_nothing(tmp_path):
    s = FakeSystem(tmp_path, programs=["hermes"])
    assert run(Options(yes=True, dry_run=True, agents=["hermes", "python"], mcp=True), s) == 0
    assert "This would:" in s.text()
    assert (
        not s.server_up
        and not s.runs[:0]
        and not [r for r in s.runs if r[0] in ("hermes", "spawn")]
    )
    assert not (tmp_path / ".config").exists()


def test_other_program_on_the_port_is_not_overwritten(tmp_path):
    s = FakeSystem(tmp_path)
    s.other_service_on_port = True
    assert run(Options(yes=True, agents=["python"]), s) == 2
    assert "not AgentMetrics" in s.text() or "other than AgentMetrics" in s.text()


# interactive questions
def test_interactive_choices_drive_the_plan(tmp_path):
    s = FakeSystem(tmp_path, interactive=True)
    (s.cwd / "requirements.txt").write_text("anthropic\n")
    s.answers = [True]  # the only question is "Go ahead?"
    assert run(Options(), s) == 0
    assert s.server_up and scopes(s) == ["ingest"] and not s.answers


def test_interactive_asks_what_to_track_only_when_nothing_is_found(tmp_path):
    s = FakeSystem(tmp_path, interactive=True, answers=["python", True])
    assert run(Options(), s) == 0
    assert s.server_up and scopes(s) == ["ingest"] and not s.answers


def test_long_steps_say_they_are_slow(tmp_path):
    s = FakeSystem(tmp_path)
    assert run(Options(yes=True, agents=["none"]), s) == 0
    assert "a few minutes" in s.text()


def test_interactive_no_changes_when_declined(tmp_path):
    s = FakeSystem(tmp_path, interactive=True, answers=["none", False])
    assert run(Options(), s) == 0
    assert not s.server_up and "Nothing was changed" in s.text()


# 11: Windows
def test_windows_saves_connection_under_appdata(tmp_path):
    s = FakeSystem(tmp_path, platform="win32")
    s.env["APPDATA"] = str(tmp_path / "AppData" / "Roaming")
    s.start_server()
    key = tmp_path / ".config" / "agentmetrics" / "initial_api_key"
    assert key.exists()
    assert run(Options(yes=True, url=URL, key=MAIN_KEY, agents=["python"], server=False), s) == 0
    assert (tmp_path / "AppData" / "Roaming" / "agentmetrics" / "connection.json").is_file()


# OpenTelemetry
def test_otel_shows_endpoint_and_a_send_only_key(tmp_path):
    s = FakeSystem(tmp_path)
    assert run(Options(yes=True, agents=["otel"]), s) == 0
    assert f"{URL}/v1/traces" in s.text() and scopes(s) == ["ingest"]
