# Alerts and notifications

Alerts tell you when an agent misbehaves: too many failed runs, a cost spike, slow runs. You write a **rule**, and when a rule fires AgentMetrics sends a message to your **notification channels** (Slack, Discord, Telegram or email).

This page covers writing rules, setting up channels, checking that it all works, and fixing it when it does not. Server settings such as SMTP and `APP_URL` are in the [self-hosting guide](self-hosting.md#alert-notifications).

## How an alert works

A rule watches one metric over a time window and fires when the value crosses a threshold.

| Part | What it is |
| --- | --- |
| Metric | What to measure (table below) |
| Condition | greater than, at least, less than, or at most |
| Threshold | The number to compare against, in the metric's unit |
| Window | How far back to look, from 5 minutes to 7 days |
| Scope | One agent, or all agents |

| Metric | Measures | Threshold example |
| --- | --- | --- |
| Error rate | Share of runs in the window that failed, from 0 to 1 | `0.1` is 10% of runs |
| Latency p95 | The 95th percentile run time in the window, in milliseconds | `30000` is 30 seconds |
| Cost | Total spend in the window, in US dollars | `5` is $5 |
| Run count | Number of runs in the window | `500` |
| Loops / retries | Total loop iterations in the window | `100` |

Some things worth knowing:

- **Runs, not steps.** A run is one whole agent execution. Steps and tool calls inside it are not counted separately.
- **Rates need enough runs.** Error rate and latency need at least 5 runs in the window before they can fire, because one failure out of one run is not a trend.
- **One alert per window.** After a rule fires it stays quiet until its window has passed, so a long outage sends one message, not one per run.
- **When rules are checked.** Right after runs arrive, and at most every 15 seconds while they keep arriving. The last runs of a burst get one more check when that 15 seconds ends. A scheduled check at 10 minutes past every hour is a safety net.

A new workspace starts with eight rules, so you hear about the common problems from day one:

| Rule | Fires when |
| --- | --- |
| High error rate | more than 10% of runs fail in 60 minutes |
| Critical error rate | more than 50% fail in 30 minutes |
| Cost spike | more than $5 in 60 minutes |
| Cost runaway | more than $25 in 60 minutes |
| High latency | p95 above 30,000 ms in 60 minutes |
| Critical latency | p95 above 60,000 ms in 30 minutes |
| Run volume spike | more than 500 runs in 60 minutes |
| Excessive retries | more than 100 loop iterations in 60 minutes |

Add your own, change a threshold, or switch a rule off on the **Alerts** page. Click a fired alert in the history to see the runs behind it.

## Set up a notification channel

On the Alerts page open **Notifications** and choose **Add channel**. You can add up to 20. Every fired alert goes to every enabled channel, and you can switch a channel off without deleting it.

### Slack

1. Create an [incoming webhook](https://api.slack.com/messaging/webhooks) for the channel you want.
2. Copy its URL, which starts with `https://hooks.slack.com/services/`.
3. Paste it into the channel's **Webhook URL** field.

### Discord

1. In the Discord channel, open **Edit Channel**, then **Integrations**, then **Webhooks**, and create a webhook.
2. Copy its URL, which starts with `https://discord.com/api/webhooks/`.
3. Paste it into the **Webhook URL** field. Messages never ping `@everyone`.

### Telegram

1. Message [@BotFather](https://t.me/BotFather), send `/newbot`, and copy the bot token it gives you (it looks like `123456:ABC...`).
2. Add the bot to the chat or channel that should get the alerts. For a channel, make the bot an administrator.
3. Enter the token and the chat ID. A group or private chat uses a number (groups are negative, for example `-1001234567890`). A public channel can use its name, such as `@myalerts`.

### Email

Email needs the server to know how to send mail. Set the `AGENTMETRICS_SMTP_*` variables from the [self-hosting guide](self-hosting.md#email-smtp) first, and the Email option becomes available. Then enter one to five recipient addresses.

### Send a test

Every channel has a **Test** button that sends a sample alert, titled "Test notification", and tells you straight away whether it was accepted. The channel keeps the result of its last send, including the error if it failed. You can press Test up to ten times a minute.

Each message carries the rule name, the measured value and the threshold, which agent it covers (or "All agents"), the window, the time, and a link back to the dashboard. It never includes prompts, answers or any other run content. The link uses `APP_URL` when you set it, so set that if your team opens the dashboard on a different address than the server's own.

## Check that alerts reach you

A quick end-to-end check, once a channel is set up and its Test passes:

1. Create a rule: **Run count**, greater than `1`, window `5` minutes, scope all agents.
2. Send three runs. If you do not have an agent handy, use the API:

   ```bash
   for i in 1 2 3; do
     curl -s -X POST http://localhost:8099/v1/events \
       -H "X-API-Key: am_your_key" -H "Content-Type: application/json" \
       -d "{\"trace_id\": \"alert-check-$i\", \"agent_id\": \"alert-check\", \"status\": \"success\"}"
   done
   ```

3. Within about 15 seconds the alert appears in the history and the message arrives in every enabled channel.
4. Delete the rule, or raise its threshold, so it does not fire again.

## Know when an agent goes quiet

The rules above watch what agents do. They cannot tell you an agent has **stopped**, because a dead agent produces no runs to measure. For that, switch on **Alert if this agent goes quiet** in the agent's detail panel (**Agents**, then click the agent). It is off for every agent until you switch it on.

When an agent has been silent for longer than its limit, every enabled channel gets a message, "*agent* stopped reporting". When it is heard from again you get a second message, "*agent* is back". Each happens once, not once per check.

**Setting the limit.** Choose one of two ways:

| Mode | The limit is | Good for |
| --- | --- | --- |
| Fixed time | A number of minutes you pick, from 5 minutes to 7 days (60 by default) | An agent that should run on a known schedule |
| Learn from history | Three times the longest normal gap between its runs (the 95th percentile over the last 14 days), and never under 15 minutes | An agent with an uneven rhythm. It needs about 20 runs first, and until then it shows "still learning" and never alerts |

**What counts as hearing from an agent.** Any run, step or heartbeat. A **heartbeat** is a small "I am alive" message that a client sends every 60 seconds. Without it, an agent that is healthy but waiting for work looks the same as one that crashed, so give those agents a heartbeat:

| Client | How |
| --- | --- |
| Python SDK | `agentmetrics.heartbeat("my-agent")` once at startup |
| JavaScript SDK | `agentmetrics.heartbeat("my-agent")` once at startup |
| Hermes plugin | Automatic. `heartbeat_interval` in the plugin settings, `0` turns it off |
| OpenClaw plugin | Automatic. `heartbeatIntervalSeconds` in the plugin settings, `0` turns it off |
| Anything else | `POST /v1/heartbeat` with `{"agent_id": "my-agent"}` every minute or so |

**Stopping on purpose is not an outage.** When an agent exits cleanly it sends a final heartbeat that says it stopped, and the agent shows **Stopped** instead of **Silent**, with no alert. A crash, `kill -9` or a lost machine sends nothing, so it is reported as silent. If a program is ended by `SIGTERM` or `SIGINT`, the language does not run its exit code for you: call `stop_heartbeat()` (Python) or `stopHeartbeat()` (JavaScript) in your own shutdown handler, or it will be reported as silent.

**Where you see it.** Silent agents are marked **silent** in the Agents list, and a **Silent** filter appears when there are any. These alerts go to your channels but are not added to the alert history, which lists rule alerts only.

**An agent with no runs at all** is not reported, since there is nothing to compare against. It starts being watched with its first run or heartbeat.

## Use the API

Everything on the Alerts page is also an API. Send your key in the `X-API-Key` header.

| Request | Does |
| --- | --- |
| `GET /v1/alerts` | List rules |
| `POST /v1/alerts` | Create a rule: `name`, `metric`, `operator` (`gt`, `gte`, `lt`, `lte`), `threshold`, `window_minutes`, optional `agent_id` |
| `PATCH /v1/alerts/{id}` | Change `name`, `threshold`, `window_minutes` or `enabled` |
| `DELETE /v1/alerts/{id}` | Delete a rule |
| `GET /v1/agents/{id}/monitoring` | The agent's quiet-alert settings and live status (`ok`, `silent`, `stopped` or `learning`) |
| `PATCH /v1/agents/{id}/monitoring` | Change `enabled`, `mode` (`fixed` or `learned`) or `threshold_minutes` |
| `GET /v1/monitoring` | The same for every agent that has settings or has sent a heartbeat |
| `POST /v1/heartbeat` | `{"agent_id": "...", "state": "running"}`; use `"stopped"` when shutting down on purpose |
| `GET /v1/alerts/history` | Fired alerts, newest first, with `notified` showing whether any channel accepted the message |
| `GET /v1/channels` | List channels, with secrets masked |
| `POST /v1/channels` | Add a channel: `type` (`slack`, `discord`, `telegram`, `email`), `name`, `config` |
| `PATCH /v1/channels/{id}` | Rename, enable or disable, or change the config |
| `DELETE /v1/channels/{id}` | Delete a channel |
| `POST /v1/channels/{id}/test` | Send the sample alert |

```bash
curl -X POST http://localhost:8099/v1/channels \
  -H "X-API-Key: am_your_key" -H "Content-Type: application/json" \
  -d '{"type": "slack", "name": "Ops", "config": {"webhook_url": "https://hooks.slack.com/services/..."}}'
```

The `config` fields are `webhook_url` for Slack and Discord, `bot_token` and `chat_id` for Telegram, and `to` (a list of addresses) for email.

## When something is wrong

**The alert is in the history but nothing arrived.** Open the channel: it shows the last error. A fired alert whose message no channel accepted is recorded with `notified` false. Common errors:

| Error | Usually means |
| --- | --- |
| `Slack rejected the message (404): ...` | The webhook was deleted or mistyped. Create a new one. |
| `Could not reach ... (...)` or `... did not answer within 10s` | The server cannot reach that service. Check its network access. |
| `Email is not set up on this server (set AGENTMETRICS_SMTP_HOST)` | The SMTP variables are missing. |
| `Mail server error: ...` | The mail server refused or could not be reached. Check host, port, user and password. |
| `That does not look like a Telegram bot token` | Copy the whole token from @BotFather. |

A failed channel never blocks the others, and a slow or dead service does not slow down your agents.

**A rule never fires.** Check that: the scope names the agent exactly as it appears in the dashboard; the threshold uses the metric's unit (error rate is `0.1`, not `10`); for error rate and latency the window holds at least 5 runs; and the rule is switched on.

**An agent crashed and nobody was told.** Rules cannot see a dead agent. Switch on [the quiet-agent alert](#know-when-an-agent-goes-quiet) for it.

**It fired once and then went quiet.** That is the one-alert-per-window behavior. It fires again after the window passes, if the condition still holds.

**The link in the message points to `localhost`.** Set `APP_URL` on the server to the address people really use.

## Privacy and security

- Webhook URLs and bot tokens are stored in the database and shown masked, and they are never written to the logs.
- Each channel type can only reach its own service, for example Slack webhooks on `hooks.slack.com`, so a channel cannot be pointed at an internal address.
- The audit log records that a channel was created, changed, tested or deleted, but not where it points.
- Messages show your rule names, so keep secrets out of them.
