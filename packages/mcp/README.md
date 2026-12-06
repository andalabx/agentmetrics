# AgentMetrics MCP server

A read-only [MCP](https://modelcontextprotocol.io) server. Connect an agent to it with an access key and the agent can read your AgentMetrics data: how your agents are doing, what they cost, why runs failed, whether alerts reached you, and what to do next. It also answers how-to questions from the AgentMetrics docs.

It only reads. It cannot change a rule, delete an agent, send an event or rotate a key.

## Use it

Make a read-only access key in the AgentMetrics dashboard (**Account**, then **Access keys**), then check the connection:

```bash
AGENTMETRICS_API_KEY=am_read_... uvx agentmetrics-mcp --check
```

Connect it to your client, for example Claude Desktop or Cursor:

```json
{
  "mcpServers": {
    "agentmetrics": {
      "command": "uvx",
      "args": ["agentmetrics-mcp"],
      "env": {
        "AGENTMETRICS_URL": "http://localhost:8099",
        "AGENTMETRICS_API_KEY": "am_read_..."
      }
    }
  }
}
```

Hermes, OpenClaw, the full list of tools, the settings and the safety notes are in the [guide](../../docs/mcp.md).

## Settings

| Setting | Meaning | Default |
| --- | --- | --- |
| `AGENTMETRICS_URL` | Where AgentMetrics runs | `http://localhost:8099` |
| `AGENTMETRICS_API_KEY` or `AGENTMETRICS_API_KEY_FILE` | A read-only key, or the path of a file that holds one | none (required) |
| `AGENTMETRICS_MCP_TOOLSETS` | `core`, `costs`, `alerts`, `docs`, `infra`, `audit` | `core,costs,alerts,docs` |
| `AGENTMETRICS_MCP_MAX_ROWS` | Rows per list result, at most 100 | `25` |
| `AGENTMETRICS_MCP_INCLUDE_CONTENT` | Also return run metadata that may hold captured content | off |

It refuses a key that can do more than read unless you pass `--allow-write-key`.

## Develop

```bash
pip install -e ".[dev]"
python scripts/bundle_docs.py   # copy the repository docs into the package
pytest                          # unit tests against saved server responses
```

The live tests run every tool against a real server. Set `AGENTMETRICS_TEST_URL` and `AGENTMETRICS_TEST_ADMIN_KEY` (an admin key, used only to make a read-only key) and run `pytest tests/test_live.py`.

## License

MIT
