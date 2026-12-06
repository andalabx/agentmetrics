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

A channel is a place alerts are sent to. Set one up once and every fired alert, and every "agent stopped reporting" message, goes there. You can add up to 20, every enabled channel gets every message, and you can switch a channel off without deleting it.

You do the same three things for each kind:

1. Create the destination in the other service (a webhook, a bot, or a mail account) and copy what it gives you.
2. In AgentMetrics open **Alerts**, then **Notifications**, then **Add channel**. Choose the type, give it a name, and paste what you copied.
3. Save, then press **Test** and check that the message arrived.

Keep webhook URLs, bot tokens and mail passwords private. Anyone who has one can post as you. AgentMetrics stores them, shows them masked, and never writes them to its logs.

### Slack

You need permission to add apps to your Slack workspace.

1. Go to [api.slack.com/apps](https://api.slack.com/apps) and click **Create New App**, then **From scratch**.
2. Name it, for example "AgentMetrics", pick your workspace, and click **Create App**.
3. In the left menu open **Incoming Webhooks** and switch **Activate Incoming Webhooks** on.
4. Scroll down and click **Add New Webhook to Workspace**. Pick the channel that should get the alerts (create a channel such as `#alerts` first if you want a separate one) and click **Allow**.
5. Click **Copy** next to the new webhook. The URL starts with `https://hooks.slack.com/services/`.
6. In AgentMetrics choose **Slack**, paste it into **Webhook URL**, save, and press **Test**.

The test message appears in the channel you picked in step 4. A webhook posts to that one channel only, so make another webhook for another channel.

### Discord

You need a Discord server where you can manage webhooks, which is any server you own.

1. Create a place for the alerts if you do not have one. To make a server, click the **+** at the bottom of your server list, then **Create My Own**. To add a channel to an existing server, right-click the server name, choose **Create Channel**, pick **Text**, and name it, for example `alerts`.
2. Hover over the channel and click the gear icon (**Edit Channel**).
3. Open **Integrations**, then **Webhooks**, then **New Webhook**.
4. Name it, for example "AgentMetrics", and check that the right channel is selected.
5. Click **Copy Webhook URL**. It starts with `https://discord.com/api/webhooks/`.
6. In AgentMetrics choose **Discord**, paste it into **Webhook URL**, save, and press **Test**.

Messages never ping `@everyone`. If you only joined a server and cannot see **Webhooks**, you do not have the Manage Webhooks permission there. Use a server you own.

### Telegram

Telegram needs two values: a **bot token** and a **chat ID**.

**Create the bot**

1. In Telegram, search for **@BotFather** (the one with the blue tick) and open it.
2. Send `/newbot`.
3. Send a display name, for example "AgentMetrics".
4. Send a username that ends in `bot`, for example `my_agentmetrics_bot`. It has to be unique, so you may need to try a few.
5. BotFather replies with a token that looks like `123456789:ABC...`. That is the bot token.

**Start a chat with the bot**

6. Open the bot using the link in BotFather's reply and press **Start**, or send it any message. A bot cannot message you until you have written to it first.

**Find the chat ID**

7. In a browser open `https://api.telegram.org/bot<TOKEN>/getUpdates`, with your token in place of `<TOKEN>`. Do not share this page, because the address contains your token.
8. Look for `"chat":{"id":` followed by a number. That number is the chat ID.
9. If the result is `"result":[]`, send the bot another message and reload the page.

A private chat has a positive ID, for example `123456789`. A group has a negative one, for example `-1001234567890`; copy the minus sign too. A public channel can use its name instead, such as `@myalerts`.

**Send to a group or channel instead**

To post into a group, add the bot to it, send a message in the group, and use `getUpdates` as above to read the group's ID. To post into a channel, add the bot as an **administrator** of the channel.

**Add it**

10. In AgentMetrics choose **Telegram**, paste the token into **Bot token** and the number into **Chat ID**, save, and press **Test**.

### Email

Email is the only channel that needs setup on the server first. The server has to know how to send mail, so until you do the first part the **Email** option is not available.

**Part 1: tell the server how to send mail**

1. Pick the mail account the alerts will be sent from, and find its SMTP settings: a host, a port, a username and a password. With Gmail:
   - Turn on 2-Step Verification for the account.
   - Create an app password at [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords). Your normal password will not work. Google shows the app password once, so copy it.
   - The host is `smtp.gmail.com`, the port is `587`, and the username is your full address.
2. Set these variables where the server runs:

   ```bash
   AGENTMETRICS_SMTP_HOST=smtp.gmail.com
   AGENTMETRICS_SMTP_PORT=587
   AGENTMETRICS_SMTP_USER=you@gmail.com
   AGENTMETRICS_SMTP_PASSWORD=your-app-password
   AGENTMETRICS_SMTP_FROM=you@gmail.com
   ```

   Port 465 uses implicit TLS, and other ports use STARTTLS. `AGENTMETRICS_SMTP_FROM` defaults to the username.

   | How you run the server | Where the variables go |
   | --- | --- |
   | Docker Compose | In the `.env` file next to `docker-compose.yml`, then `docker compose up -d` |
   | systemd service | In a file such as `/etc/agentmetrics/smtp.env` with permissions `600`, referenced from the unit with `EnvironmentFile=`, then `systemctl daemon-reload` and restart the service |
   | Started by hand | `export` them in the same shell before running `agentmetrics-server` |

3. Restart the server so it reads them. Reload the dashboard.

**Part 2: add the channel**

4. On the **Alerts** page open **Notifications**, then **Add channel**, and choose **Email**.
5. Enter one to five recipient addresses, save, and press **Test**.

Check the spam folder the first time. If the Test fails, the channel shows the reason; see [When something is wrong](#when-something-is-wrong) for what each error means.

### Send a test

Every channel has a **Test** button that sends a short test message, titled "Test message", and tells you straight away whether it was accepted. The channel keeps the result of its last send, including the error if it failed. You can press Test up to ten times a minute.

### What a message says

A message names the rule and the agent in its title, says in one sentence what was measured, says what the threshold is, and links back to the dashboard. For example:

> **High error rate on aboki**
>
> 40% of runs failed in the last 60 minutes. The threshold is 10%.
>
> Agent: aboki  
> Time: 2026-12-06 13:19 UTC

How each metric is measured, over the window you set and for the agent in the rule (or all agents):

| Message | Measured as |
| --- | --- |
| "*N*% of runs failed" | The share of whole runs whose status is failed. It needs at least 5 runs in the window. |
| "95% of runs finished within *N* seconds" | The run time that 95 out of 100 runs stayed under, the 95th percentile. It needs at least 5 runs in the window. |
| "You spent $*N*" | The total cost of every run in the window. |
| "*N* runs started" | The number of runs that started in the window. |
| "Agents repeated the same tool call 3 times in a row, *N* times" | A loop is the same tool called three times in a row inside one run. The message adds up the loops from every run in the window. |
| "*N* secrets were removed from run text" | Before a run is sent, the client removes secrets such as API keys and counts them. The message adds up those counts. It is on in strict and moderate redaction, and off in debug. |

A message never includes prompts, answers or any other run content. The link uses `APP_URL` when you set it, so set that if your team opens the dashboard on a different address than the server's own.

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

When an agent has been silent for longer than its threshold, every enabled channel gets a message, "*agent* stopped reporting". It says how long it has been quiet, and that you can ignore it if you stopped the agent on purpose. When the agent is heard from again you get a second message, "*agent* is back", with how long it was silent. Each happens once, not once per check.

**Setting the threshold.** Choose one of two ways:

| Mode | The threshold is | Good for |
| --- | --- | --- |
| I choose the time | A number of minutes you pick, from 5 minutes to 7 days (60 by default) | An agent that should run on a known schedule |
| Work it out from past runs | Three times the longest normal gap between its runs (the 95th percentile over the last 14 days), and never under 15 minutes | An agent with an uneven rhythm. It needs about 20 runs first, and until then it shows "Not enough runs yet" and never alerts |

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
| `Slack refused the message (404). The webhook may have been deleted. Create a new one.` | The webhook was deleted or mistyped. Create a new one. |
| `Could not connect to Slack. Check that this server can reach the internet.` or `Slack did not respond within 8 seconds. Try again.` | The server cannot reach that service. Check its network access. |
| `Email is not set up. Add the SMTP settings to the server first.` | The SMTP variables are missing. |
| `Mail server error: ...` | The mail server refused or could not be reached. Check host, port, user and password. |
| `That is not a Telegram bot token. Copy the whole token from @BotFather.` | The token is incomplete or mistyped. |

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
