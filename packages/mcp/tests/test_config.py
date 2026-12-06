import pytest

from agentmetrics_mcp.config import ConfigError, load


def test_defaults():
    s = load({"AGENTMETRICS_API_KEY": "am_read_x"})
    assert s.url == "http://localhost:8099" and s.max_rows == 25
    assert s.toolsets == ("core", "costs", "alerts", "docs")
    assert s.include_content is False and s.allow_write_key is False


def test_a_key_file(tmp_path):
    f = tmp_path / "key"
    f.write_text("am_read_fromfile\n")
    assert load({"AGENTMETRICS_API_KEY_FILE": str(f)}).api_key == "am_read_fromfile"


def test_no_key_says_what_to_do():
    with pytest.raises(ConfigError, match="AGENTMETRICS_API_KEY"):
        load({})


def test_a_missing_key_file_does_not_show_its_content():
    with pytest.raises(ConfigError, match="Could not read the key file"):
        load({"AGENTMETRICS_API_KEY_FILE": "/nope/missing"})


def test_toolsets_are_checked():
    assert load(
        {"AGENTMETRICS_API_KEY": "k", "AGENTMETRICS_MCP_TOOLSETS": "core, infra"}
    ).toolsets == ("core", "infra")
    with pytest.raises(ConfigError, match="Unknown toolset nonsense"):
        load({"AGENTMETRICS_API_KEY": "k", "AGENTMETRICS_MCP_TOOLSETS": "core,nonsense"})


def test_rows_are_capped_at_100():
    assert load({"AGENTMETRICS_API_KEY": "k", "AGENTMETRICS_MCP_MAX_ROWS": "5000"}).max_rows == 100
    assert load({"AGENTMETRICS_API_KEY": "k", "AGENTMETRICS_MCP_MAX_ROWS": "0"}).max_rows == 1


def test_a_bad_address():
    with pytest.raises(ConfigError, match="http"):
        load({"AGENTMETRICS_API_KEY": "k", "AGENTMETRICS_URL": "localhost:8099"})


def test_the_key_is_not_in_the_repr():
    assert "am_read_secret" not in repr(load({"AGENTMETRICS_API_KEY": "am_read_secret"}))
