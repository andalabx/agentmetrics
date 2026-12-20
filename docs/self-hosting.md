# Self-Hosting AgentMetrics

AgentMetrics is a single-tenant, self-hosted observability tool for AI agents. There is no cloud service, no signup, and no data leaves your infrastructure.

## Requirements

- Python 3.11+ **or** Docker (`agentmetrics setup` fetches a private Python 3.12 for the server if yours is older)
- 512 MB RAM (PostgreSQL mode: 1 GB+)
- A server or VM reachable from wherever your agents run

## Guided setup

The quickest route on one machine is `pip install agentmetrics && agentmetrics setup` (or `npx agentmetrics setup`). It installs the server in its own environment, starts it as a service, saves the connection and connects your agents. See [Set up AgentMetrics](setup.md). The steps below are the same thing by hand.

## Quick Start (SQLite, single machine)

1. Install the server:

   ```bash
   pip install agentmetrics-server
   ```

2. Start it. It runs in the foreground, so keep this terminal open (to have it start by itself, see [Running as a System Service](#running-as-a-system-service)):

   ```bash
   agentmetrics-server
   ```

3. Copy your key. On first run the server prints a one-time API key to stderr and saves it to `~/.config/agentmetrics/initial_api_key`:

   ```
   ============================================================
     AgentMetrics is ready
     Dashboard : http://localhost:8099

     API Key   : am_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
     Key saved : ~/.config/agentmetrics/initial_api_key
   ============================================================
   ```

4. Open the dashboard at `http://localhost:8099`, which the server serves itself, and paste the key. (With Docker Compose the dashboard is a separate container on `:3099`.)

5. Connect your agents with a key that can do less than this one: see [Access keys](#access-keys).

The database is stored at `~/.local/share/agentmetrics/agentmetrics.db` (Linux/macOS) or `%APPDATA%\agentmetrics\agentmetrics.db` (Windows).

## Docker Compose (Recommended for Production)

You need Git and Docker with Compose v2 (`docker compose version` should print a version).

1. Get the code:

   ```bash
   git clone https://github.com/andalabx/agentmetrics
   cd agentmetrics
   ```

2. Start the server, the dashboard and the database in the background:

   ```bash
   docker compose up -d
   ```

3. Check that every container is running. `docker compose ps` should list the `api` container with a status of `running` (or `healthy`):

   ```bash
   docker compose ps
   ```

4. Find your key. It is printed to the `api` container's stderr on first start:

   ```bash
   docker compose logs api | grep "am_"
   ```

5. Open the dashboard at `http://localhost:3099` and paste the key. The API is at `http://localhost:8099`.

### Configuration

Copy `.env.example` to `.env` and edit:

```env
# PostgreSQL (used by docker compose automatically)
DATABASE_URL=postgresql://agentmetrics:changeme@db:5432/agentmetrics

# Dashboard URL (used for CORS allowlist)
FRONTEND_URL=http://localhost:3099

# Public URLs reported in logs and first-run output
APP_URL=http://localhost:3099
API_URL=http://localhost:8099

# Bind address — 127.0.0.1 for local, 0.0.0.0 behind a reverse proxy
bind_host=0.0.0.0
```

## Running as a System Service

A service starts the server by itself when the machine starts and restarts it if it stops. The `agentmetrics` command comes with the Python package, not the server package, so install both first:

```bash
pip install agentmetrics agentmetrics-server
```

### Linux (systemd)

1. Write the service file:

   ```bash
   agentmetrics install
   ```

   It is written to `/etc/systemd/system/agentmetrics.service`.

2. Start it now and on every boot:

   ```bash
   sudo systemctl enable --now agentmetrics
   ```

3. Check it: `systemctl status agentmetrics` should say `active (running)`.

### macOS (launchd)

1. Write the launch agent:

   ```bash
   agentmetrics install
   ```

2. Load it:

   ```bash
   launchctl load ~/Library/LaunchAgents/com.andalabx.agentmetrics.plist
   ```

3. Check it: open `http://localhost:8099`.

### Windows (Task Scheduler)

1. Register the task:

   ```bash
   agentmetrics install
   ```

   The service is registered as a Task Scheduler task named `AgentMetrics` that runs at logon. The startup script is written to `%APPDATA%\agentmetrics\start.bat` with permissions restricted to the current user.

2. Check it: sign out and back in, then open `http://localhost:8099`.

## Access keys

The key printed on first start can do everything. For an agent you connect, or a report, make a key that can do less: **Account**, then **Access keys**. A read-only key can see everything except keys and the audit log. A send-events-only key can only send runs. See [Access keys](mcp.md#access-keys). `agentmetrics setup` makes these for you: a send-only key for each agent and a read-only key for MCP.

## Rotating the API Key

Rotate the key when it may have leaked, or on a schedule. The old key stops working as soon as you do.

1. Ask the server for a new key, using the old one:

   ```bash
   curl -X POST http://localhost:8099/v1/auth/rotate-key \
     -H "Authorization: Bearer am_old_key"
   ```

2. Copy the `api_key` value from the response. The server keeps only a hash of it, so it cannot show it to you again.

3. Put the new key everywhere the old one was used: your SDK configuration, the Hermes and OpenClaw plugin settings, and the dashboard sign-in. Access keys you made under **Account** are separate and keep working.

## If you lose the main key

The server keeps only a hash of the key, so it cannot show a lost key again. Try these in order.

1. **Read the saved copy.** The first key is also saved in a file on the machine that runs the server:

   ```bash
   cat ~/.config/agentmetrics/initial_api_key
   ```

   On Windows PowerShell, use `Get-Content $HOME\.config\agentmetrics\initial_api_key`. With Docker, the first start also printed it in the `api` container's log: `docker compose logs api | grep "am_"`.

2. **Rotate with another full-access key.** If you made an access key with the **Full access** scope under **Account**, it can rotate the main key, as in [Rotating the API Key](#rotating-the-api-key). A read-only or send-only key cannot.

3. **Reset it on the server.** Run this on the machine that hosts the server:

   ```bash
   agentmetrics-server reset-key
   ```

   It shows which database it will change and asks you to confirm. It then prints a new key once and saves it to the key file. The old key stops working at once. The dashboard needs the new key to sign in, and so do agents and plugins that used the old one.

   With Docker, run it inside the container:

   ```bash
   docker compose exec api python cli.py reset-key
   ```

The reset can only be done on the server, never over the network. A web address that anyone could call to reset the key would let anyone take the server over. Having access to the machine and its database is what shows that you own it.

Options:

| Option | Does |
| --- | --- |
| `--yes` | Skips the question, for scripts. Without it, the command refuses to run when it is not in a terminal |
| `--revoke-access-keys` | Also revokes every access key made under **Account**. Use it when the old key may have leaked |
| `--db URL` | The database to reset, if your server uses one other than the default |

Every reset is recorded in the audit log as `api_key.reset`.

## Upgrading

1. Update the server:

   ```bash
   pip install --upgrade agentmetrics-server
   ```

   With Docker, pull the new images instead:

   ```bash
   docker compose pull
   ```

2. Restart it so the new version runs:

   ```bash
   agentmetrics restart   # if installed as a service; otherwise stop agentmetrics-server and start it again
   ```

   With Docker:

   ```bash
   docker compose up -d
   ```

3. Open the dashboard and check that it loads and your agents are listed.

On PostgreSQL, Alembic migrations run automatically on startup. SQLite creates its schema on startup.

## Alert notifications

New to alerts? The [Alerts and notifications guide](alerts.md) explains rules, channels, testing and troubleshooting. This section covers what the server needs.

Fired alerts are delivered to **notification channels**, added on the Alerts page (Notifications > Add channel). Each channel has a **Test** button that sends a sample alert, and shows whether the last delivery worked. Every enabled channel receives every alert.

| Channel | You need |
| --- | --- |
| Slack | An incoming webhook URL (`https://hooks.slack.com/services/...`) |
| Discord | A channel webhook URL (`https://discord.com/api/webhooks/...`) |
| Telegram | A bot token from @BotFather and the chat ID (or `@channelname`) to post to |
| Email | SMTP settings on the server (below) and up to 5 recipient addresses |

Webhook hosts are fixed per channel type, so a channel cannot be pointed at an internal address. Webhook URLs and bot tokens are stored in the database and are only ever shown masked in the dashboard and API.

### Email (SMTP)

Email channels stay unavailable until the server knows how to send mail. The [step-by-step email setup](alerts.md#email), including a Gmail app password and where the variables go for Docker, systemd or a manual run, is in the alerts guide. The variables are:

```bash
AGENTMETRICS_SMTP_HOST=smtp.example.com
AGENTMETRICS_SMTP_PORT=587            # 465 uses implicit TLS
AGENTMETRICS_SMTP_USER=alerts@example.com
AGENTMETRICS_SMTP_PASSWORD=...
AGENTMETRICS_SMTP_FROM=alerts@example.com   # defaults to the user
AGENTMETRICS_SMTP_STARTTLS=true       # on by default for ports other than 465
```

### Links in messages

Alert messages link back to the dashboard. They use `APP_URL` when you set it, and otherwise the server's own address (`API_URL`, default `http://localhost:8099`). Set `APP_URL` to the address your team opens in a browser.

### Upgrading from the single Slack webhook

A webhook saved under the old Slack setting is moved into a Slack channel automatically on the first start after upgrading.

## What is stored, and what is not

AgentMetrics stores metadata about runs: agent names and ids, models, token counts, costs, timings, tool names, outcomes, and short error text (cut to 2,000 characters; the Hermes and OpenClaw plugins scrub credentials from it first). Prompts, answers and tool arguments are not sent or stored unless you turn on `capture_content` (Hermes) or `captureContent` (OpenClaw), and even then credentials are scrubbed and the text is cut. Run metadata is capped at 64 KB per run.

Because anyone can put personal data in a run name or in metadata, treat the database as holding whatever your agents send. To keep personal data out, pass a `scrub_fn` to the Python SDK's `configure()`, which sees a run's details and the text of any error before they leave the process. Prompts and answers are never sent: the SDKs hide them before sending. Delete a single agent and its runs with `DELETE /v1/agents/{id}`, or let old events expire with [`AGENTMETRICS_RETENTION_DAYS`](#data-retention). Access keys are stored only as hashes.

## Model prices

The server works out what each run cost from the model name and token counts, using a price list. The list comes from [ModelPrices](https://modelprices.andalabx.com), a public list of what AI models cost, with the vendor page and the date each price was checked. A copy is bundled with every release, so costs work offline.

By default the server also keeps its copy current:

- **Once a day**, at 02:40 UTC, and at startup if the saved copy is more than a day old, it downloads the latest list.
- **When a run arrives for a model it has no price for**, it downloads the list again (at most once an hour), so a model released yesterday is priced without waiting for a new AgentMetrics release. Runs recorded earlier without a cost for that model are given one.

The request is a plain `GET` of one file, `https://modelprices.andalabx.com/data/dataset.json`. It carries no run data, no model names and no keys, and its `User-Agent` is the generic `price-refresh/1.0`. As with any web request, the other side can see your server's IP address.

Every download is checked before it is used. A file that is malformed, too large, incomplete or older than the prices already in use is ignored. A model whose price moved by more than 10 times, or to or from zero, keeps its old price and is logged as a warning, so one bad value cannot rewrite your costs overnight. If the download fails, nothing changes and the server tries again later. The prices in use are saved as `prices.json` next to the SQLite database (or in the user data directory with PostgreSQL), so a restart keeps them.

| Setting | Default | Meaning |
|---|---|---|
| `AGENTMETRICS_PRICE_SOURCE` | `modelprices` | `off` never contacts anyone: costs use the list bundled with the release. |
| `AGENTMETRICS_PRICE_URL` | the ModelPrices address above | Download from your own mirror instead. HTTPS only (plain HTTP is accepted for `localhost`). |

Things to know:

- These are list prices, offered as estimates. They are not your bill. The server applies the rate that depends on the prompt size (a long prompt costs more on some models), on the UTC hour and weekday (DeepSeek's peak hours), and on the date (a scheduled price change). Batch, priority and regional rates are not applied, because a run does not say how its tokens were bought.
- A cost that rests on one reseller's price, an unverified price or an old hand-kept one is marked as an estimate (`price_basis`: `estimate`, shown with a `~` in the dashboard). A price read from the vendor's own page, or confirmed by two sources, is `verified`.
- A model the list does not price stays unpriced, and the dashboard says so. It is never charged at a similar model's rate.
- The cost an SDK sends is an estimate. The server replaces it with its own whenever it can price the model.
- The price data is licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) with the attribution "Prices by ModelPrices, AndaLabX".

## Rate limits and several workers

The server accepts up to 600 events a minute for the workspace, and a batch counts each event. The counter lives in the server process, so it resets on restart, and with several workers each one counts for itself (the limit is then 600 times the number of workers). It is a guard against a runaway agent, not a quota; for a hard limit put one at your reverse proxy.

## Data Retention

Events are stored until you delete them. There is no automatic expiry by default.

To expire old events, set `AGENTMETRICS_RETENTION_DAYS` (for example `90`). A daily job at 03:30 UTC then deletes events older than that many days, for the whole instance. `0` or unset keeps everything.

## Backup

### SQLite

```bash
# Copy the database file while the server is stopped, or use SQLite's online backup:
sqlite3 ~/.local/share/agentmetrics/agentmetrics.db ".backup '/path/to/backup.db'"

# With Docker:
docker run --rm -v agentmetrics_api_data:/data alpine \
  sh -c "cp /data/agentmetrics.db /data/agentmetrics.db.bak"
```

### PostgreSQL

```bash
# Standard pg_dump (can run while the server is up):
pg_dump -U agentmetrics agentmetrics > backup.sql

# With Docker Compose:
docker compose exec postgres pg_dump -U agentmetrics agentmetrics > backup.sql

# Restore:
psql -U agentmetrics agentmetrics < backup.sql
```

Schedule these commands with cron or your platform's task scheduler to run daily.

## Reverse Proxy (nginx)

```nginx
server {
    listen 443 ssl;
    server_name metrics.example.com;

    # API
    location /v1/ {
        proxy_pass http://127.0.0.1:8099;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    # Dashboard
    location / {
        proxy_pass http://127.0.0.1:3099;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

## Security Checklist

- [ ] Change the default PostgreSQL password in `.env`
- [ ] Bind to `127.0.0.1` (not `0.0.0.0`) unless behind a reverse proxy
- [ ] Enable TLS on your reverse proxy
- [ ] Restrict firewall access to ports 8099 (API) and 3099 (dashboard)
- [ ] Rotate the API key after any suspected compromise (`POST /v1/auth/rotate-key`)
- [ ] Review WAL file permissions (see below)
- [ ] Review `GET /v1/audit-log` after any suspected misuse: it records agent deletions and renames, alert-rule changes, org setting changes and key rotations (never secret values)

Ten failed API-key attempts from one address within a minute earn a `429` until the window passes, and any request body over 10 MB (`MAX_REQUEST_BYTES`) is refused with a `413`.

## WAL File Security (Hermes / OpenClaw)

The Hermes and OpenClaw plugins write a local write-ahead log (WAL) to disk so that events are not lost if your process exits before they can be flushed to the API. The WAL directory is created with mode `0700` (owner-read/write only), but the files themselves are plaintext JSON — they may contain agent IDs, tool names, and metadata.

**Default paths:**

- Hermes: `~/.config/hermes/agentmetrics-wal.jsonl`
- OpenClaw: `~/.config/openclaw/agentmetrics-wal.jsonl`

**Recommendations:**

- Run agents under a dedicated service account, not your personal user.
- On Linux you can verify permissions: `ls -la ~/.config/hermes/`
- If your threat model requires confidentiality at rest, place the WAL directory on an encrypted filesystem or volume.
- WAL files are automatically pruned after events are delivered; entries do not accumulate indefinitely.

## Troubleshooting

**"Could not reach the AgentMetrics API"** — The server is not running or the URL is wrong. Check `agentmetrics status` or `docker compose logs api`.

**"Invalid API key"** — The key was mistyped or has been rotated. The first-run key is saved in `~/.config/agentmetrics/initial_api_key`. To issue a new one, call `POST /v1/auth/rotate-key` with a valid key.

**Dashboard shows no data** — Confirm your SDK is pointing at the right server URL and using the correct API key. Check the agent-side logs for `[agentmetrics]` lines.

## Network exposure

By default the server binds to `127.0.0.1` and the compose file publishes its ports on loopback only (`API_BIND`, `DASHBOARD_BIND`). To reach it from other machines, put a TLS reverse proxy in front (see above) rather than publishing the ports on `0.0.0.0`. `ENVIRONMENT` defaults to `production`; set it to `development` only on a developer machine, because it enables the interactive API docs and extra CORS origins.
