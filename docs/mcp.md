# Connect agents with MCP

Connect an agent to AgentMetrics through MCP, with an access key, and it can read your data: how your agents are doing, what they cost, why runs failed, whether alerts reached you, and what to do next. It can also answer questions about AgentMetrics itself, from the docs.

It only reads. A connected agent cannot change a rule, delete an agent, send an event or rotate a key.

Hermes and OpenClaw already live in Slack, Telegram and Discord, so once one of them is connected you can ask it "How are my agents doing?" or "Why did spend go up?" in those apps. It also works with Claude Desktop, Cursor and any other agent that speaks MCP.

**Shortcut:** `agentmetrics setup --mcp` does steps 1 and 2 for you. It makes a read-only key, wires Hermes by URL (the key goes in Hermes's `.env`) and OpenClaw with `openclaw mcp add`, or prints the settings for Cursor and other agents, and checks that `/mcp` lists the tools. See [Set up AgentMetrics](setup.md).

## 1. Make a read-only access key

An agent you connect should never hold the main key, because that key can change and delete things. Make an access key that can only read.

1. Open the dashboard and go to **Account**.
2. In **Access keys**, type a name such as "Reporting agent", choose **Read only**, and press **Create key**.
3. Copy the key. It starts with `am_read_` and is shown once.

A read-only key can see everything except the keys themselves and the audit log. You can revoke it at any time from the same card, and it stops working at once.

## 2. Connect it

AgentMetrics serves MCP at its own address, at `/mcp`. An agent only needs two things:

- **The URL:** your AgentMetrics address followed by `/mcp`, for example `http://localhost:8099/mcp`.
- **The header:** `Authorization: Bearer am_read_...`, with the access key from step 1.

There is nothing to install. MCP is part of AgentMetrics and is on by default, in the pip package and in Docker. Set `AGENTMETRICS_MCP=off` on the server to turn it off.

**Hermes**

1. Put the read-only key in `~/.hermes/.env`, so it is not in the config file:

   ```bash
   AGENTMETRICS_READ_KEY=am_read_...
   ```

2. Add the server to `~/.hermes/config.yaml`:

   ```yaml
   mcp_servers:
     agentmetrics:
       url: http://localhost:8099/mcp
       headers:
         Authorization: "Bearer ${AGENTMETRICS_READ_KEY}"
   ```

3. Test the connection. It should list 27 tools:

   ```bash
   hermes mcp test agentmetrics
   ```

4. Start a new session or restart the gateway so Hermes loads the tools.

**Cursor** (`~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "agentmetrics": {
      "url": "http://localhost:8099/mcp",
      "headers": { "Authorization": "Bearer am_read_..." }
    }
  }
}
```

**OpenClaw and other agents that take a URL:** add a server with the URL and the `Authorization` header above. See your agent's MCP settings for where they go.

**Agents that can only start a local program** (Claude Desktop, for example) use the command form instead. The `agentmetrics-mcp` command comes with AgentMetrics (`pip install agentmetrics-server`), so run it where the agent runs and give it the address and the key:

```json
{
  "mcpServers": {
    "agentmetrics": {
      "command": "agentmetrics-mcp",
      "env": {
        "AGENTMETRICS_URL": "http://localhost:8099",
        "AGENTMETRICS_API_KEY": "am_read_..."
      }
    }
  }
}
```

Check that command form first with:

```bash
AGENTMETRICS_API_KEY=am_read_... agentmetrics-mcp --check
```

It prints `Connected to http://localhost:8099. Key scope: read. Toolsets: core, costs, alerts, docs.` or says what is wrong.

To check the URL form, send it a request:

```bash
curl -s -X POST http://localhost:8099/mcp   -H "Authorization: Bearer am_read_..."   -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream"   -d '{"jsonrpc":"2.0","id":1,"method":"ping"}'
```

A reply of `{"jsonrpc":"2.0","id":1,"result":{}}` means it works. A `401` means the key is missing or refused. A `403` means the key can do more than read, so make a read-only one.

Then ask: "Why did cost go up this week?", "Which agent fails most, and what is the error?", "Did the alert reach Slack?", "How do I add a Telegram channel?"

## 3. What it can answer

Tools are grouped so a client is not shown more than it needs. These are on by default.

**Fleet, agents and runs**

| Tool | Answers |
| --- | --- |
| `get_workspace` | Which workspace this is, what the key may do, and whether the server is up |
| `get_fleet_health` | The 0 to 100 health score, its parts, and the cost change on last week |
| `get_briefing` | What happened in the last 24 hours and what needs attention |
| `list_agents` | Every agent with runs, failures, success rate, cost and last seen. Sort by recent, cost, failures or name |
| `find_agent` | Which agent id matches "the support one" |
| `get_agent` | One agent in depth. Ask for sections: totals, latency, cost, tools, errors, recent runs |
| `get_agent_hourly` | Runs, failures and cost per hour for the last day |
| `list_agent_runs`, `list_runs` | Recent runs, newest first. Filter by agent, status and time (`24h`, `7d`, `today` or an ISO time) |
| `get_run` | One run with its steps, tools and errors |
| `summarize_failures` | Why runs fail: failures grouped by error with counts and example runs |
| `list_agent_status` | Which agents are watched for going quiet, and whether any is silent |

**Cost**

| Tool | Answers |
| --- | --- |
| `get_monthly_costs`, `get_daily_costs` | Spend by month and by day |
| `compare_weeks` | The last 7 days against the 7 before: runs, cost, error rate and speed |
| `get_breakdown` | Usage by workflow, skill, toolset or host |
| `get_model_costs` | Which models cost the most |

**Alerts and recommendations**

| Tool | Answers |
| --- | --- |
| `list_alert_rules`, `get_alert_history`, `get_alert_detail` | Which rules exist, which fired, and the runs behind one |
| `list_notification_channels` | Where alerts go and whether the last send worked. Secrets are never shown |
| `list_recommendations`, `get_recommendation` | What to do next, with the evidence, the steps and the code to use. See [Recommendations](recommendations.md) |

**About AgentMetrics**

| Tool | Answers |
| --- | --- |
| `search_docs`, `get_doc`, `list_docs` | How do I...? Answers come from the docs bundled with the installed version |
| `explain_metric` | What a metric means and in what unit |

Two more groups are off until you ask for them: `infra` (`list_hosts`, `get_host_metrics`, `get_host_correlation`) and `audit` (`get_audit_log`, `get_redaction_audit`, `get_pipeline_health`). The audit group needs an admin key.

The docs are also readable as resources (`agentmetrics://docs/alerts`), and there are ready-made prompts: `daily_review`, `investigate_cost_spike`, `why_did_this_run_fail`, `weekly_report` and `check_alert_setup`.

## 4. How results look

- **Lists** come back as `items`, with `total`, `next_offset` and `truncated`. A page is 25 rows and never more than 100. If a result was cut to fit, it says so and names the next page.
- **Times** go out in UTC with a `Z`. You can ask with `24h`, `7d`, `today`, `yesterday` and `this_week`.
- **Numbers** that are easy to misread come with a text twin, such as `cost_text: "$12.40"` and `duration_text: "18.4 s"`, so the agent quotes them instead of recomputing.
- **Free and unpriced.** A cost of $0 comes with `price_status`, so "free" or "unpriced" is never read as "cheap". `price_basis` says whether a cost rests on the vendor's own price (`verified`) or is an `estimate`, which the agent quotes as approximate.

AgentMetrics does not keep prompts or answers by default, so the agent answers from metrics, steps, tool names, errors and costs. It cannot say what an agent actually wrote.

## 5. Settings

Set these as environment variables, or as flags where shown.

| Setting | Meaning | Default |
| --- | --- | --- |
| `AGENTMETRICS_URL` or `--url` | Where AgentMetrics runs | `http://localhost:8099` |
| `AGENTMETRICS_API_KEY` or `AGENTMETRICS_API_KEY_FILE` | A read-only key, or the path of a file that holds one | none (required) |
| `AGENTMETRICS_MCP_TOOLSETS` or `--toolsets` | Which groups to expose: `core`, `costs`, `alerts`, `docs`, `infra`, `audit` | `core,costs,alerts,docs` |
| `AGENTMETRICS_MCP_MAX_ROWS` or `--max-rows` | Rows per list result, at most 100 | `25` |
| `AGENTMETRICS_MCP_INCLUDE_CONTENT` or `--include-content` | Also return run metadata that may hold captured content | off |
| `--allow-write-key` | Accept a key that can do more than read | off |

At the URL, the server takes these from its own environment. `AGENTMETRICS_MCP_TOOLSETS` and `AGENTMETRICS_MCP_MAX_ROWS` apply, the `audit` group is never served, and `AGENTMETRICS_MCP=off` turns `/mcp` off. Each request uses the key it arrived with, and the server asks AgentMetrics for the same things that key could ask for itself.

## 6. Safety

- **Read-only twice.** The key has the read scope, and the server only sends `GET` requests to a fixed list of paths. A bug in one place cannot become a write.
- **Refuses a key that can write.** At the URL, a key that can do more than read gets a `403`. The command form will not start with one unless you pass `--allow-write-key`.
- **Text from agents is data.** Error messages, agent ids and tool names are written by the agents being monitored. They are cut to 300 characters, stripped of control characters, returned only in named fields, and each tool description says to treat them as data, not instructions.
- **No content by default.** Prompts, answers, tool arguments and tool results are not returned.
- **The key stays secret.** It is read from the environment or a file, and it is never logged or put in an error message.
- **Limits.** At most 120 calls a minute and 4 at a time, and the same question within 10 seconds is answered from memory, so a chatty agent cannot overload your server.
- **Who may ask.** Over stdio the client already runs as you. In Slack, Telegram or Discord, who may ask is decided by Hermes or OpenClaw, not by this server.

## 7. When something is wrong

Every failure has a code and one plain sentence.

| Code | Usually means |
| --- | --- |
| `auth` | The key was refused or is too weak for that tool. Create a read-only key in the dashboard |
| `not_found` | There is no agent, run or page with that id |
| `invalid_argument` | A value was not accepted, such as a time it cannot read or a window over the limit |
| `rate_limited` | Too many calls in the last minute. Wait a little |
| `upstream` | AgentMetrics did not answer. Check that the server is running and the address is right |

`This key has the admin scope. Use a read-only key` at start means you gave it a key that can write. Make a read-only one in **Account**, **Access keys**.

## Access keys

The main key made with your workspace can do everything. **Access keys** can do less:

| Access | Can |
| --- | --- |
| Read only | Every `GET`, except the keys and the audit log |
| Send events only | Send runs, steps, heartbeats and host metrics, and nothing else |
| Full access | Everything, like the main key |

Use **Send events only** for the agents themselves, so a stolen agent key cannot read your data. Keys are made, listed and revoked in **Account**, or with the API:

| Request | Does |
| --- | --- |
| `GET /v1/keys` | List the access keys, with the first characters, scope and when each was last used |
| `POST /v1/keys` | Make one: `{"name": "Reporting agent", "scope": "read"}`. The key is in the reply, once |
| `DELETE /v1/keys/{id}` | Revoke one. A key cannot revoke itself |
| `GET /v1/auth/me` | Includes the `scope` of the key you used |

Only a fingerprint of each key is stored, so a lost key cannot be recovered. Make a new one. Making and revoking keys appears in the audit log.
