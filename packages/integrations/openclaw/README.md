# AgentMetrics for OpenClaw

[AgentMetrics](https://github.com/andalabx/agentmetrics) is a free, open-source (MIT) dashboard for AI agents that you run yourself. It shows what every run did, how many tokens and how much money it used, how long it took and where it failed, and it alerts you on Slack, Discord, Telegram or email when an agent fails or goes quiet. Your run data stays on your own machine.

This plugin sends every OpenClaw run to it: one run with its totals, and a step for each model call, tool call and subagent. Prompts and answers stay on your machine unless you turn that on.

## Quick start

You need an AgentMetrics server. One command sets up everything: the server, a send-only key, this plugin and a test run.

```bash
pip install agentmetrics
agentmetrics setup --agent openclaw
openclaw gateway restart
```

Run an agent and the run appears under **Traces**. Setup is explained in the [setup guide](https://github.com/andalabx/agentmetrics/blob/main/docs/setup.md).

## Install by hand

Install the plugin from ClawHub. `--accept-capabilities` accepts the hooks the plugin declares (it is plain JavaScript: no build step, no dependencies):

```bash
openclaw plugins install clawhub:@andalabx/agentmetrics --accept-capabilities
```

The same plugin is on npm as `agentmetrics-openclaw`. OpenClaw treats a source outside ClawHub as unreviewed, so that route also needs `--force`:

```bash
openclaw plugins install npm:agentmetrics-openclaw --force --accept-capabilities
```

Enable it in `~/.openclaw/openclaw.json`:

```json
{
  "plugins": {
    "entries": {
      "agentmetrics": {
        "enabled": true,
        "hooks": { "allowConversationAccess": true },
        "config": {
          "endpoint": "http://localhost:8099",
          "apiKey": "am_your_key",
          "agentId": "my-agent"
        }
      }
    }
  }
}
```

`allowConversationAccess` is required. OpenClaw only delivers `agent_end` and the token usage (`llm_output`) to plugins that have it. Without it the plugin still loads and still sends model and tool steps, but no run ever appears, because OpenClaw withholds the end-of-run event. The plugin logs a warning at startup when the grant is missing, and OpenClaw logs each blocked hook.

Restart the gateway (`openclaw gateway restart`), run an agent, and the run appears under **Traces**.

## Settings

| Setting | Default | |
| --- | --- | --- |
| `endpoint` | `http://localhost:8099` | Your AgentMetrics server |
| `apiKey` | none | Required. `AGENTMETRICS_API_KEY` overrides it |
| `agentId` | the OpenClaw agent's own id | Name shown in AgentMetrics |
| `environment` | none | Optional label such as `production` |
| `captureContent` | `false` | Also send prompts, answers and tool arguments or results (secrets scrubbed, cut to a few thousand characters) |
| `flushIntervalSeconds`, `maxBatchSize`, `maxQueueSize` | 2, 50, 5000 | Delivery tuning |
| `heartbeatIntervalSeconds` | 60 | Seconds between "I am alive" signals, which let you [alert when an agent goes quiet](https://github.com/andalabx/agentmetrics/blob/main/docs/alerts.md#know-when-an-agent-goes-quiet). `0` turns them off |
| `allowInsecure` | `false` | Allow plain `http://` to a server outside your local network. See [Keeping your key safe](#keeping-your-key-safe) |
| `enabled` | `true` | Set `false` to stop sending without uninstalling |

The plugin sends a heartbeat for each agent it sees (`heartbeatIntervalSeconds`), and a final one when the gateway stops cleanly, so AgentMetrics can [tell a quiet agent from a dead one](https://github.com/andalabx/agentmetrics/blob/main/docs/alerts.md#know-when-an-agent-goes-quiet).

`AGENTMETRICS_URL`, `AGENTMETRICS_API_KEY`, `AGENTMETRICS_AGENT_ID` and `AGENTMETRICS_ENVIRONMENT` override the config.

## Keeping your key safe

- **Use a send-only key.** `agentmetrics setup` makes one that can send runs and do nothing else, so a leaked key cannot read your data.
- **Remote servers need HTTPS.** Plain `http://` is accepted for `localhost`, private-network addresses (such as `192.168.x.x` or `10.x.x.x`), Tailscale-style `100.64.x.x` addresses and bare or `.local`, `.internal`, `.lan` and `.svc` names. For any other host the plugin refuses plain HTTP, logs why, and sends nothing, because the key and your run data would travel unencrypted. Use an `https://` address. If you really must, set `allowInsecure: true` (or `AGENTMETRICS_ALLOW_INSECURE=1`); the plugin then warns that it is sending in the clear.
- **No login in the address.** An endpoint such as `https://user:pass@host` is refused. Use `apiKey`.

## What it sends

| OpenClaw hook | Becomes |
| --- | --- |
| `agent_end` | the run: duration, status, tokens, steps |
| `model_call_started` / `model_call_ended` | a `chat` step: model, duration, time to first byte, outcome |
| `after_tool_call` | an `execute_tool` step: tool, duration, error |
| `subagent_spawned` / `subagent_ended` | an `invoke_agent` step; the child's own steps nest under it and its usage rolls up |
| `llm_input` / `llm_output` | the run's token usage (input, output, cache read/write), billed cost and finish reason |

OpenClaw reports token usage once per run, after the run ends, so tokens and cost are on the run, not on each model-call step. The plugin waits up to three seconds after a run ends for that usage.

A run is `success`, or `failed` when OpenClaw says so or when every model call in it failed (OpenClaw can report a run as successful when it delivered an error message as the reply).

## Privacy

By default only metadata leaves the machine: names, ids, token counts, timings, outcomes and short error text, scrubbed for credentials. Turn on `captureContent` only for agents whose content you are willing to store.

## Delivery

Events are queued in memory and sent in batches, so a slow or unreachable server never slows the agent. Failed batches retry with backoff and are dropped after the last retry; a rejected API key drops without retrying. Event ids are stable, so the server ignores any repeat. When a run ends the plugin sends at once, so short-lived commands such as `openclaw agent --local` still report.

## Links

- [AgentMetrics on GitHub](https://github.com/andalabx/agentmetrics) · [OpenClaw guide](https://github.com/andalabx/agentmetrics/blob/main/docs/integrations/openclaw.md) · [alerts](https://github.com/andalabx/agentmetrics/blob/main/docs/alerts.md)

## Development

```bash
cd packages/integrations/openclaw
node --test "tests/*.test.js"
```

Tests replay hook events in the order a live gateway produces them. If you change what the plugin sends, regenerate `tests/golden-events.json` with `node tests/make-golden.mjs`; the API tests post that file to a real server.
