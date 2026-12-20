# Hermes

Turns every Hermes turn into a trace on your own [AgentMetrics](../../README.md) server.

- One **run** per turn (`agent_end`): duration, tokens, cache tokens, steps, status.
- A **step** for every model request (`chat`), tool call (`execute_tool`) and delegated subagent (`invoke_agent`), nested the way they ran.
- Built on Hermes's documented observer hooks (`hermes.observer.v1`): `turn_id`, `api_request_id`, `tool_call_id` and the parent/child session ids tie the pieces together.
- Standard library only. It runs from a plain plugin directory and needs nothing installed into Hermes.

## Install

You need Hermes Agent 0.23.1 or later and an AgentMetrics server to send to. The easy way does every step below for you: `agentmetrics setup --agent hermes`. It installs the plugin if it is missing, sets the endpoint and a send-only key, and asks you to restart Hermes. Run it again any time; it changes nothing that is already right. See [Set up AgentMetrics](../setup.md).

To do it by hand:

1. Install and enable the plugin:

   ```bash
   hermes plugins install agentmetrics --enable
   ```

   `agentmetrics` is the plugin's name in the Hermes plugin catalog. Hermes installs it into `~/.hermes/plugins/agentmetrics` and turns it on.

2. When Hermes asks for the **AgentMetrics API key**, paste a send-only key. Make one on your AgentMetrics server under **Account**, then **Access keys**. What you type is hidden, and Hermes keeps the key in its own `.env`. Change it later with `hermes plugins config agentmetrics`.

3. Tell the plugin where your server is, in `~/.hermes/config.yaml`. Skip this step if the server runs on this machine at `http://localhost:8099`, which is the default. The key is not kept in this file.

   ```yaml
   plugins:
     agentmetrics:
       endpoint: http://localhost:8099
       agent_id: my-agent        # optional, default "hermes"
       environment: production   # optional
       capture_content: false    # see below
       heartbeat_interval: 60    # seconds between "I am alive" signals; 0 turns them off
   ```

4. Restart the Hermes gateway or CLI session so it loads the plugin.

5. Check it. `hermes plugins list` should show `agentmetrics` as enabled. Send your agent a message, then open **Traces** in the AgentMetrics dashboard: the run appears within a few seconds.

Other ways to install:

- From this repository instead of the catalog, for example before the catalog lists a release. Name the repository and the subfolder, and pin an exact release with `--ref <40-character commit sha>`:

  ```bash
  hermes plugins install andalabx/agentmetrics#packages/integrations/hermes/agentmetrics_hermes --enable
  ```

- By hand: copy the `agentmetrics_hermes` folder to `~/.hermes/plugins/agentmetrics` and add `agentmetrics` under `plugins.enabled`.

Update with `hermes plugins update agentmetrics` and remove with `hermes plugins remove agentmetrics`.

`AGENTMETRICS_URL`, `AGENTMETRICS_AGENT_ID` and `AGENTMETRICS_ENVIRONMENT` override the file. The key is read only from `AGENTMETRICS_API_KEY`; an `api_key:` line in `config.yaml` is ignored.

**Remote servers need HTTPS.** Plain `http://` is accepted for `localhost`, private-network addresses (`192.168.x.x`, `10.x.x.x`, `172.16-31.x.x`), Tailscale-style `100.64.x.x` addresses, and bare or `.local`, `.internal`, `.lan` and `.svc` names, the same rule the SDKs use. For any other host the plugin refuses plain HTTP, logs why and sends nothing, because the API key and your run data would travel unencrypted. Use an `https://` address. To override on purpose, set `allow_insecure: true` (or `AGENTMETRICS_ALLOW_INSECURE=1`); the plugin then warns that it is sending in the clear. An address that carries a login (`https://user:pass@host`) is refused too: use `AGENTMETRICS_API_KEY`.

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

## Privacy

By default only metadata leaves the machine: names, ids, token counts, timings, outcomes and short error text. Error text is scrubbed for credentials.

`capture_content: true` also sends the user message, the final answer, tool arguments and tool results, scrubbed for credentials and cut to a few thousand characters. Turn it on only for agents whose content you are willing to store.

## Delivery

Events are queued in memory and sent in batches by a background thread, so a slow or unreachable server never slows the agent. Failed batches retry with backoff and are dropped after the last retry; a rejected API key drops without retrying. The queue holds 5,000 events and drops the newest beyond that. Event ids are stable, so the server ignores any repeat.

The plugin also sends a heartbeat every 60 seconds (`heartbeat_interval`, `0` turns it off), and one more saying it stopped when Hermes exits cleanly. That is what lets AgentMetrics [tell a quiet agent from a dead one](../alerts.md#know-when-an-agent-goes-quiet).

## Development

```bash
pip install pytest
PYTHONPATH=. pytest tests
```

Tests replay hook payloads shaped like Hermes's own call sites and check the exact events produced.
