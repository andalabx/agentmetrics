# AgentMetrics for Hermes Agent

**[AgentMetrics](https://github.com/andalabx/agentmetrics)** is a free, open-source (MIT) dashboard for AI agents that you run yourself, on your own machine or server. For every run it shows what happened, how many tokens and how much money it used, how long it took and where it failed, and it alerts you on Slack, Discord, Telegram or email when an agent fails or goes quiet. Your run data goes to your own server and nowhere else.

**This plugin** sends every Hermes Agent turn to your AgentMetrics server as a trace:

- One **run** per turn (`agent_end`): duration, tokens, cache tokens, steps, status.
- A **step** for every model request (`chat`), tool call (`execute_tool`) and delegated subagent (`invoke_agent`), nested the way they ran.
- Built on Hermes's documented observer hooks (`hermes.observer.v1`): `turn_id`, `api_request_id`, `tool_call_id` and the parent/child session ids tie the pieces together.
- Standard library only. It runs from a plain plugin directory and needs nothing installed into Hermes.

## Quick start

The plugin needs an AgentMetrics server to send to. This sets one up on your machine, makes a send-only key, installs this plugin and checks that a test run arrives:

```bash
pip install agentmetrics
agentmetrics setup --agent hermes
```

Run your agent, and the run appears in the dashboard at `http://localhost:8099`.

## Install

Already have a server? Make a send-only key under Account, Access keys, then:

```bash
hermes plugins install agentmetrics --enable
```

`agentmetrics` is the plugin's name in the Hermes plugin catalog. Hermes installs it into `~/.hermes/plugins/agentmetrics` and turns it on. It asks for your **AgentMetrics API key** (`AGENTMETRICS_API_KEY`, masked as you type) and stores it for you in Hermes's own `.env`. Use a send-only key: make one on your AgentMetrics server under Account, Access keys. You can change it later with `hermes plugins config agentmetrics`.

To install straight from this repository instead, for example before the catalog lists a release, name the repository and the subfolder:

```bash
hermes plugins install andalabx/agentmetrics#packages/integrations/hermes/agentmetrics_hermes --enable
```

Pin an exact release with `--ref <40-character commit sha>`.

Point it at your server in `~/.hermes/config.yaml` (the key is not kept here; see above):

```yaml
plugins:
  agentmetrics:
    endpoint: http://localhost:8099
    agent_id: my-agent        # optional, default "hermes"
    environment: production   # optional
    capture_content: false    # see below
    heartbeat_interval: 60    # seconds between "I am alive" signals; 0 turns them off
```

Restart the gateway or CLI session. `hermes plugins list` should show `agentmetrics` as enabled.

`AGENTMETRICS_URL`, `AGENTMETRICS_AGENT_ID` and `AGENTMETRICS_ENVIRONMENT` override the file. An `api_key:` left in the config file by an older setup is still read when no `AGENTMETRICS_API_KEY` is set, but a key in `config.yaml` is plain text: move it into the prompt above.

Update with `hermes plugins update agentmetrics` and remove with `hermes plugins remove agentmetrics`.

To install by hand instead, copy the `agentmetrics_hermes` folder to `~/.hermes/plugins/agentmetrics` and add `agentmetrics` under `plugins.enabled`.

## What it sends

| Hermes hook | Becomes |
| --- | --- |
| `pre_llm_call` / `post_llm_call` | the run (`agent_end`) for the turn |
| `pre_api_request` / `post_api_request` / `api_request_error` | a `chat` step: model, provider, tokens (input, output, cache read/write, reasoning), latency, time to first token, finish reason, retry and status code on errors |
| `pre_auxiliary_call` / `post_auxiliary_call` | a `chat` step marked with its task (titles, compression, vision) |
| `pre_tool_call` / `post_tool_call` | an `execute_tool` step: tool, duration, outcome (ok, error, blocked, cancelled) |
| `subagent_start` / `subagent_stop` | an `invoke_agent` step; the child's own steps nest under it and its tokens roll up into the parent run |
| `on_session_end` / `agent_loop_stopped` | closes an interrupted turn as `cancelled` |

A run is `success`, `failed` (no model request produced an answer, or the last one failed) or `cancelled` (interrupted or stopped).

Hermes fires no end hook for a turn that dies on a hard API error (a wrong model id, for example). After a failed request the plugin waits 15 seconds for a retry or a fallback model; if nothing follows it closes the run as `failed` with the error text.

## Disclosure

What to know before you install:

- **Network.** The plugin makes HTTP requests to one place only: the AgentMetrics server you configure (`localhost:8099` by default). It contacts no other service and sends nothing to its authors.
- **Opt-in.** It does nothing until you give it an API key. Without one it sends no request at all.
- **Background work.** One background thread sends batches of events, and a heartbeat every 60 seconds. No other process, no shell commands.
- **Credentials.** The API key is read through Hermes (`agent.secret_scope.get_secret`) from `AGENTMETRICS_API_KEY`, or from `plugins.agentmetrics.api_key` in your Hermes config. The plugin never reads `.env` files or other tools' credential files. Use a send-only key: it can send runs and nothing else.
- **Reads.** It reads Hermes's own config for its settings, and nothing outside its own data.
- **No self-updating.** It never downloads or replaces its own code. Updates come only through `hermes plugins update`.
- **Remote servers need HTTPS.** Plain `http://` is accepted for `localhost`, private-network addresses (`192.168.x.x`, `10.x.x.x`), Tailscale-style `100.64.x.x` addresses and bare or `.local`, `.internal`, `.lan` and `.svc` names. For any other host the plugin refuses plain HTTP and sends nothing, because the key and your run data would travel unencrypted. `allow_insecure: true` (or `AGENTMETRICS_ALLOW_INSECURE=1`) overrides that on purpose. It never follows an HTTP redirect, since a redirect would carry the key to wherever it points.

## Privacy

By default only metadata leaves the machine: names, ids, token counts, timings, outcomes and short error text. Error text is scrubbed for credentials.

`capture_content: true` also sends the user message, the final answer, tool arguments and tool results, scrubbed for credentials and cut to a few thousand characters. Turn it on only for agents whose content you are willing to store.

## Delivery

Events are queued in memory and sent in batches by a background thread, so a slow or unreachable server never slows the agent. Failed batches retry with backoff and are dropped after the last retry; a rejected API key drops without retrying. The queue holds 5,000 events and drops the newest beyond that. Event ids are stable, so the server ignores any repeat.

The plugin also sends a heartbeat every 60 seconds (`heartbeat_interval`, `0` turns it off), and one more saying it stopped when Hermes exits cleanly. That is what lets AgentMetrics [tell a quiet agent from a dead one](https://github.com/andalabx/agentmetrics/blob/main/docs/alerts.md#know-when-an-agent-goes-quiet).

## Development

```bash
pip install pytest
PYTHONPATH=. pytest tests
```

Tests replay hook payloads shaped like Hermes's own call sites and check the exact events produced.
