<p align="center">
  <img src="dashboard/public/favicon.svg" width="64" height="64" alt="AgentMetrics" />
</p>

<h1 align="center">AgentMetrics</h1>

<p align="center"><strong>Open-source observability for AI agents.</strong><br>
See cost, latency, token usage, and failures across every agent run, self-hosted with no account required.</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-6366f1" alt="License: MIT" /></a>
  <a href="#quick-start"><img src="https://img.shields.io/badge/docker-compose-2496ED?logo=docker&logoColor=white" alt="Docker" /></a>
  <a href="packages/python/"><img src="https://img.shields.io/badge/python-3.9+-3776AB?logo=python&logoColor=white" alt="Python 3.9+" /></a>
  <a href="packages/js/"><img src="https://img.shields.io/badge/node-18+-339933?logo=node.js&logoColor=white" alt="Node 18+" /></a>
</p>

---

AgentMetrics is open-source observability for AI agents. One decorator in Python or one function call in JavaScript instruments any agent, and every run appears in your dashboard showing what agents are doing, how long it took, what it cost, how many tokens it used, which tools it called, and when it failed, all in real time.

Everything runs on your own machine or server and nothing ever leaves your infrastructure.

- **One decorator** in Python or one function call in JS, and any agent is instrumented in under a minute
- **SQLite by default**, works on your laptop with no database setup
- **Live dashboard** on `:3099` with Docker, or on `:8099` when you install with pip. The REST API is always on `:8099`
- **One main API key**, printed on first start (and saved to `~/.config/agentmetrics/initial_api_key`), used by the dashboard. `agentmetrics setup` makes keys that can do less for your agents: send runs only, or read only
- **Always running** — install as a system service so it survives reboots and crashes without Docker

---

## Quick start

### Guided setup

```bash
pip install agentmetrics && agentmetrics setup     # or: npx agentmetrics setup
```

It looks at your machine, starts the server if none is running, connects what it finds (Hermes, OpenClaw, or a Python or JavaScript project) with keys that can only send runs, and checks that a test run arrives. It shows its plan and asks "Go ahead?" once; it asks more only when it found nothing to connect. It never edits your code and backs up every file it changes. Add `--dry-run` to see the plan first, or `--mcp` to let agents read AgentMetrics. The server needs Python 3.11 or newer, or Docker; setup fetches a private Python for it if yours is older. With only Node and no server yet, `npx agentmetrics setup` connects to a server that already runs. All scenarios and flags: [Set up AgentMetrics](docs/setup.md).

The manual routes follow.

### Docker

```bash
git clone https://github.com/andalabx/agentmetrics
cd agentmetrics
docker compose up
```

Dashboard → **http://localhost:3099**  
API docs → **http://localhost:8099/docs** (only when `ENVIRONMENT=development`)

The server prints your API key the first time it starts. Read it from the logs, then paste it into the dashboard and into your agents:

```bash
docker compose logs api | grep "am_"
```

---

### Without Docker

Install the server package (Python 3.11 or newer) and start it in the foreground:

```bash
pip install agentmetrics-server
agentmetrics-server
```

The server prints your API key the first time it starts and saves it to `~/.config/agentmetrics/initial_api_key`. The dashboard is served by the server itself: open **http://localhost:8099** and paste the key.

To keep it running permanently so it survives reboots and crashes, install it as a system service instead. The `agentmetrics` command that does this comes with the Python package, so install that as well:

```bash
pip install agentmetrics
agentmetrics install
```

That registers AgentMetrics with systemd on Linux, launchd on macOS, or Task Scheduler on Windows, starts it immediately, and makes it come back automatically after any restart.

---

## Always running

AgentMetrics is designed to run continuously, observing every agent across your laptop, VPS, and cloud environments. The `agentmetrics` CLI manages the server as an OS-level service with no Docker required.

```bash
agentmetrics install              # install and start — auto-restarts on crash, starts on boot
agentmetrics install --port 9000  # custom port
agentmetrics install --db postgresql://user:pass@localhost/mydb

agentmetrics start                # start a stopped service
agentmetrics stop                 # stop without uninstalling
agentmetrics restart              # restart
agentmetrics status               # show service state and HTTP health check
agentmetrics uninstall            # remove the service
```

On Linux, `agentmetrics install` creates a systemd service with `Restart=always` in your user slice (no sudo needed) or the system slice when run as root. On macOS it writes a launchd plist with `KeepAlive=true`. On Windows it registers a Task Scheduler task that runs at logon with highest privileges.

The database is stored in a persistent directory that survives updates and reinstalls — `~/.local/share/agentmetrics/` on Linux, `~/Library/Application Support/AgentMetrics/` on macOS, and `%APPDATA%\AgentMetrics\` on Windows.

### Docker users

When running with Docker Compose, `restart: unless-stopped` means the containers come back after any crash or reboot as long as the Docker daemon itself is running. On Linux, verify Docker starts on boot:

```bash
sudo systemctl enable docker
```

On macOS and Windows, Docker Desktop handles this through its own startup setting.

---

## Instrument your agents

Add one line to configure, wrap your agent function, and every run starts reporting.

### Python

```bash
pip install agentmetrics
```

```python
import agentmetrics

agentmetrics.configure(api_key="am_your_key", base_url="http://localhost:8099")

@agentmetrics.track(agent_id="my-agent")
def run(task: str) -> str:
    return call_llm(task)
```

Every call to `run()` reports to your dashboard showing duration, cost, token usage, tool calls, and when it failed.

To see each model call with its tokens and cost, call `agentmetrics.instrument()` after `configure()`. The SDK reports through OpenTelemetry: OpenAI and Anthropic come with the install, and `pip install "agentmetrics[all]"` adds LiteLLM, Mistral, LangChain, LlamaIndex, Google GenAI and Cohere. Prompts and answers are hidden before anything leaves your program. See the [Python SDK guide](packages/python/README.md).

After `agentmetrics setup` you can call `agentmetrics.configure()` with no arguments: it reads the address and key that setup saved (order: your code, then `AGENTMETRICS_URL` and `AGENTMETRICS_API_KEY`, then the saved file).

### JavaScript / TypeScript

```bash
npm install agentmetrics
```

```typescript
import agentmetrics from "agentmetrics";

agentmetrics.configure({ apiKey: "am_your_key", baseUrl: "http://localhost:8099" });

const result = await agentmetrics.track("my-agent", async () => {
  return await callLLM(prompt);
});
```

Every invocation reports to your dashboard showing duration, cost, token usage, tool calls, and when it failed. To see each model call with its tokens and cost, pass the libraries you import: `agentmetrics.instrument({ openai: OpenAI, anthropic: Anthropic })`. The SDK reports through OpenTelemetry, and prompts and answers are hidden before anything leaves your program. See the [JavaScript SDK guide](packages/js/README.md). After `npx agentmetrics setup`, `agentmetrics.configure()` with no arguments reads the saved connection here too.

### Agent and server on different machines

Run `agentmetrics setup --url https://metrics.example.com --key am_main_key` on the agent's machine: it connects without installing a server, makes a send-only key for the agent and saves it. Or do it by hand: use the API key the server printed on first start, and the server's address as `base_url` (Python) or `baseUrl` (JavaScript). Both SDKs refuse plain `http://` to a host outside your local network, because the key and your run data would travel unencrypted. Put the server behind HTTPS and use the `https://` address. On a private network you trust, you can opt out with `allow_insecure=True` (Python), `allowInsecure: true` (JavaScript) or `AGENTMETRICS_ALLOW_INSECURE=1`.

---

## Framework integrations

Agent platforms report through a plugin. Frameworks report through OpenTelemetry: their own instrumentors emit the spans and AgentMetrics ingests them at `/v1/traces`, so there is nothing of ours to install in your agent.

| Source | How it connects |
|--------|-----------------|
| **Hermes** | `hermes plugins install agentmetrics --enable` |
| **OpenClaw** | `openclaw plugins install clawhub:@andalabx/agentmetrics --accept-capabilities` |
| **LangChain, OpenAI Agents, Anthropic, LlamaIndex, AutoGen, CrewAI** | [OpenTelemetry](docs/integrations/opentelemetry.md) |
| **Any OpenTelemetry app** | [OpenTelemetry](docs/integrations/opentelemetry.md) |

`agentmetrics setup --agent hermes` (or `openclaw`) does the install and the settings for you. See [`docs/integrations/`](docs/integrations/) for setup guides.

---

## Dashboard

| View | What it shows |
|------|--------------|
| **Overview** | Health score, monthly cost, active alerts, daily briefing |
| **Agents** | Per-agent success rate, cost, latency |
| **Agent detail** | Hourly timeline, run history, cost breakdown |
| **Live** | Real-time agent activity, polling every 5 seconds |
| **Cost** | Cost breakdown by model and a performance radar |
| **Alerts** | Configurable threshold rules, notification channels and firing history ([guide](docs/alerts.md)) |
| **Recommendations** | What to fix and what to save, found from your last 7 days of runs, each with a first step ([guide](docs/recommendations.md)) |
| **Integrations** | SDK setup guide for all supported frameworks |
| **Connect agents (MCP)** | A read-only MCP server at `/mcp` and access keys, so agents such as Hermes, OpenClaw, Claude Desktop or Cursor can read your AgentMetrics data. `agentmetrics setup --mcp` wires it up ([guide](docs/mcp.md)) |

---

## Configuration

Copy `.env.example` to `.env` and edit as needed.

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `sqlite:///./data/agentmetrics.db` | SQLite (default) or `postgresql://…` |
| `FRONTEND_URL` | `http://localhost:3099` | Used for CORS allow-list |
| `ENVIRONMENT` | `production` | Set `development` to enable `/docs` |

### PostgreSQL

```bash
docker compose --profile postgres up
```

Or set `DATABASE_URL=postgresql://user:pass@host/db` in `.env`.

### Server flags

```bash
agentmetrics-server --port 9000
agentmetrics-server --db postgresql://user:pass@localhost/mydb
agentmetrics-server --open    # open the dashboard in a browser on startup
```

---

## Architecture

AgentMetrics is three components: your instrumented agents post events and OpenTelemetry spans to the API over HTTP, the API stores them in SQLite or PostgreSQL, the dashboard reads from the API, and your runs never leave your network. The one outbound request is a daily download of the public [ModelPrices](https://modelprices.andalabx.com) list, which carries no run data; set `AGENTMETRICS_PRICE_SOURCE=off` to stop it (see [Model prices](docs/self-hosting.md#model-prices)).

```
┌──────────────────────────────────────────────┐
│  Your agents  (Python / JS / any HTTP client) │
│  agentmetrics.track() ──► POST /v1/events     │
└────────────────────┬─────────────────────────┘
                     │
        ┌────────────▼──────────────┐
        │  API  :8099               │
        │  FastAPI + SQLAlchemy     │
        │  SQLite  (default)        │
        │  PostgreSQL  (optional)   │
        └────────────┬──────────────┘
                     │
        ┌────────────▼──────────────┐
        │  Dashboard  :3099         │
        │  Vite + React + nginx     │
        └───────────────────────────┘
```

---

## Local development

```bash
# API (hot reload)
cd api
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8099

# Dashboard (Vite HMR)
cd dashboard
npm install
npm run dev
# → http://localhost:3099
```

Or use the dev compose file:

```bash
docker compose -f docker-compose.dev.yml up
```

---

## Running in production

### Docker

1. Copy and edit the env file:
   ```bash
   cp .env.example .env
   # Set DATABASE_URL and FRONTEND_URL
   ```

2. Start:
   ```bash
   docker compose up -d
   ```

3. Reverse-proxy with nginx, Caddy, or Traefik as needed.

### Without Docker (VPS or bare metal)

Install the server and register it as a system service so it starts on boot and restarts on crash:

```bash
pip install agentmetrics-server
agentmetrics install --db postgresql://user:pass@localhost/mydb
```

Check that it came up:

```bash
agentmetrics status
```

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Issues and PRs are welcome.

---

## License

[MIT](LICENSE)
