# Changelog

All notable changes to AgentMetrics are documented here.

---

## Unreleased

- **A lost main key can be reset** — `agentmetrics-server reset-key` (in Docker, `docker compose exec api python cli.py reset-key`) replaces it from the machine that hosts the server. It shows the database, asks for confirmation, prints the new key once, saves it to the key file and records `api_key.reset` in the audit log. The old key stops working at once, and `--revoke-access-keys` also revokes the access keys made under Account. There is deliberately no network route for it, so nobody can take a server over by calling a web address. The key file is also created private from the start. See [If you lose the main key](docs/self-hosting.md#if-you-lose-the-main-key).
- **Model prices stay current by themselves** — the server now prices runs from the [ModelPrices](https://modelprices.andalabx.com) list instead of a hand-edited table. A copy is bundled with each release; by default the server downloads the latest once a day, and again when a run uses a model it has no price for, then gives earlier runs of that model a cost. Downloads are checked, an older or malformed file is ignored, and a price that moves more than 10 times keeps its old value until a person looks. The request carries no run data and no model names. `AGENTMETRICS_PRICE_SOURCE=off` turns it off, and `AGENTMETRICS_PRICE_URL` points it at a mirror. See [Model prices](docs/self-hosting.md#model-prices). `kimi-k2.7-code` is corrected to $0.95 / $4.00. Price data is CC BY 4.0, by ModelPrices, AndaLabX.
- **Prices follow the prompt size, the hour and the date** — a prompt above a model's long-context limit (272K on `gpt-5.5`) is charged at its long-context rate, DeepSeek's peak and off-peak hours follow the UTC hour and weekday, and a scheduled price change (Gemini 3.6 and 3.8 Flash on 2027-01-01) takes effect on its day, using the run's own time. Runs, the run list and the MCP tools carry `price_basis`: `verified` for a vendor-confirmed price and `estimate` for one that rests on a single reseller or an old hand-kept entry, shown as `~$0.0123` in the dashboard.
- **Safer plugins** — the Hermes and OpenClaw plugins now follow the same rule as the SDKs: plain `http://` is accepted only for `localhost`, private-network and in-network addresses. For any other host they refuse it, log why and send nothing, instead of warning and sending the API key and run data unencrypted. `allowInsecure` (OpenClaw) / `allow_insecure` (Hermes), or `AGENTMETRICS_ALLOW_INSECURE=1`, overrides it on purpose. An endpoint with a login in it is refused too. Found by ClawHub's scan of the OpenClaw plugin (0.4.0, CWE-319).
- **Hermes plugin ready for the Hermes catalog** — the API key is now read through Hermes (`agent.secret_scope.get_secret`) and declared as a secret in the manifest, so `hermes plugins install` asks for it and Hermes stores it; the key is never read from `config.yaml` (an `api_key:` line there is ignored), and `agentmetrics setup --agent hermes` now stores it in Hermes's own `.env` as `AGENTMETRICS_API_KEY`. Run setup again, or `hermes plugins config agentmetrics`, if your key was in `config.yaml`. The dashboard's Hermes snippets no longer show an `api_key` line. The catalog entry file now follows Hermes's real schema (the old draft was not valid YAML), the README moved into the plugin folder and has a disclosure section, and there is a catalog banner.
- **No sender follows redirects any more** — the Python and JavaScript SDKs and the Hermes and OpenClaw plugins used to follow an HTTP redirect, which would carry the API key (and, for 307 and 308, the run data) to wherever a misconfigured server or proxy pointed. A redirect is now an error and nothing is sent to the target; point the endpoint at the final `https://` address. Found by ClawHub's scan of OpenClaw plugin 0.4.1. The Python SDK fix is in `agentmetrics` 0.3.1 (0.3.0 follows redirects); upgrade with `pip install -U agentmetrics`. OpenClaw plugin 0.4.1 also gets a rewritten listing page, an icon and topics on ClawHub.
- **The SDKs no longer price runs** — the Python and JavaScript SDKs send token counts and the server works out the cost, so a price change never needs an SDK or `agentmetrics-shared` release. The `estimated_cost_usd` they used to send is gone (the server still accepts it from older SDKs). The price table in `agentmetrics-shared` and `@agentmetrics/core` is frozen at 2026-12-08 for anyone who calls `estimate_cost()` directly, and may be removed in a future major version.
- **Fix** — on SQLite the hourly totals never counted any runs: the job compared event times with a differently written time and found nothing. Hourly totals now fill in, and the startup catch-up no longer re-does hours that are already done. When a price refresh gives earlier runs a cost, the affected hours and the month are totalled again.
- **Model prices refreshed (2026-12-08), from each vendor's pricing page where it could be read and from OpenRouter's listings otherwise** — 85 new models (GPT-6, Gemini 4 and 3.x, Grok 4.x, Mistral Large 4 and Small 4, Command A+, DeepSeek V4, GLM-5, MiniMax M4, Qwen 3.x/4, Kimi K2.5+), and the unlisted Llama 3 and Qwen3 4B entries are removed. `gpt-5.6-sol` is corrected to $5 / $30 (it was $4 / $20), `gemini-2.5-flash` to $0.30 / $2.50, and the DeepSeek, Llama and Qwen3 prices follow current listings. A variant with a different price, such as a `-image`, `-codex`, `-audio` or `-live` model that is not listed, is now unpriced instead of charged at its parent's rate. The Python and TypeScript SDK copies are kept equal by a test; the server prices from the list described below. Prices for Gemini 3.6 and 3.8 Flash double on 2027-01-01.
- **`agentmetrics-shared`** — a proper PyPI page (license, links, classifiers) and a README that describes what the package contains.
- **Python SDK reports through OpenTelemetry by default** — new installs and upgrades send runs, steps, tools and model calls as OpenTelemetry spans, with each model call as its own step. The install now includes OpenTelemetry and the OpenAI and Anthropic instrumentors; other libraries are extras (`agentmetrics[litellm]`, `[mistralai]`, `[langchain]`, `[llama-index]`, `[google-genai]`, `[cohere]`, `[all]`). Prompts and answers are hidden before sending. The SDK uses its own provider, so it never clashes with one you already have. Libraries with no instrumentor keep the older patches, and `AGENTMETRICS_OTEL=0` goes back to the built-in sender. Libraries that used to record no tokens (Mistral, Google GenAI, LangChain, LlamaIndex, Cohere v2) now do.
- **JavaScript SDK reports through OpenTelemetry by default** — the same switch as Python, with OpenAI and Anthropic in the install and LangChain.js as an extra package. Each model call is its own step, and prompts and answers are hidden before sending. `AGENTMETRICS_OTEL=0` goes back to the built-in sender.
- **Safer exports** — both SDKs send only their own key to the server: headers the program sets for other OpenTelemetry exporters (`OTEL_EXPORTER_OTLP_HEADERS`) are no longer added to what goes to AgentMetrics. In Python, `scrub_fn` also sees the text of an error. The server ignores scores and details that are not finite numbers.
- **Things that change on upgrade** — a run's trace id (`trace_id` / `traceId`) is now the 32-character OpenTelemetry id instead of a UUID. The JavaScript SDK needs Node 18.19 or later. The steps and tools of a run keep their metadata, and a rate passed to `track()` in JavaScript still applies to the model calls inside the run. Call `configure()` before `instrument()`.
- **Fix (JavaScript)** — programs that use `import` (ES modules) got no OpenAI or Anthropic tokens, because the SDK patched a different copy of the library. Pass what you imported: `agentmetrics.instrument({ openai: OpenAI, anthropic: Anthropic })`.
- **Fix** — `instrument()` no longer crashes when one library's patch fails.
- **Server** — OTLP spans can carry the agent name, environment, scores, loop count and metadata, so SDK runs keep them.
- **`agentmetrics setup`** (and `npx agentmetrics setup`) — one guided command that starts a server, connects Hermes, OpenClaw and Python or JavaScript projects with limited keys, optionally wires MCP, and checks that a test run arrives. Safe to run again; backs up every file it changes. See [docs/setup.md](docs/setup.md).
- **Shared connection file** — both SDKs read the address and key from `~/.config/agentmetrics/connection.json` (`%APPDATA%\agentmetrics\` on Windows), so `configure()` needs no arguments after setup.

---

## June 20, 2026 — v0.2.0: Shared pricing, infra metrics, Hermes Python rewrite

### New packages
- **`agentmetrics-shared` (Python) / `@agentmetrics/core` (TypeScript)** — Shared pricing table, event schemas, and redaction logic extracted into standalone packages. All integrations now depend on these instead of maintaining inline pricing.
- **`agentmetrics-hermes` (Python)** — Hermes integration rewritten from TypeScript to Python. Full feature parity with the npm plugin: WAL-backed delivery, circuit breaker, DLQ, PII redaction, batch queuing, and infrastructure metrics.

### New features
- **Infrastructure metrics endpoint** (`POST /v1/infra/metrics`) — Ingest CPU, memory, disk, and network metrics per host. Correlate with agent runs via `host_id`. New `InfraMetric` DB model and `/v1/infra/correlation` endpoint.
- **Audit event pipeline counters** — `audit_wal_recovery`, `audit_access_denied`, and `audit_dlq_alert` events are auto-tracked into `metrics_hourly` pipeline health counters (`wal_recovered_count`, `access_denied_count`, `dlq_alert_count`, `duplicate_count`).
- **Runtime model registry** — `register_prices()` (Python) and `registerModelPrices()` / `_registerModelPrices()` (TypeScript) allow plugins and framework integrations to inject custom model pricing at startup with priority over the static table.
- **Platform filter** — Agent list and run list endpoints now accept `?platform=` query param.
- **Dashboard platform details** — `RunDetailPage` shows platform-specific metadata per run (Hermes skills/memory/secrets, LangChain chain steps, CrewAI crew name, Anthropic session ID).

### New event schema fields
- Dimension tagging: `host_id`, `workflow_id`, `skill_name`, `toolset`
- Security audit: `secrets_blocked_count`, `pii_detected_count`

### Security
- Fixed latent SQL injection in `_increment_pipeline_counter` — added `_ALLOWED_COUNTER_COLS` allowlist.
- Added 64 KB size cap on `custom` field in infra metrics batch endpoint.
- Bounded token fields (`input_tokens`, `output_tokens`, etc.) to `int` with `ge=0, le=10_000_000`.
- Added `max_length` to 8 previously unbounded string fields in `EventCreate`.
- Added `le` bounds to all integer counter fields (`step_count`, `loop_count`, `llm_calls`, etc.).
- Added prototype-pollution guard in `_registerModelPrices` (TypeScript).

### Pricing improvements
- Fixed dead namespace-prefix keys in static pricing tables (Python + TypeScript) — keys like `"meta-llama/llama-3.3-70b"` were unreachable because namespace is stripped before lookup.
- Fixed `populate_from_openrouter` storing unstripped keys — now strips namespace on store.
- Added 8 new model entries: `llama-4-maverick`, `llama-4-scout`, `llama-3.3-70b`, `kimi-k2`, `deepseek-v3`, `deepseek-r1`, `gpt-5.4-pro`, `gpt-5.4`.
- OpenClaw plugin registers 30+ proprietary model prices at startup via `_registerModelPrices`.

### API deprecation fixes
- Replaced `@app.on_event("startup"/"shutdown")` with FastAPI `asynccontextmanager` lifespan.
- Registered explicit SQLite datetime/date adapters for Python 3.12 compatibility.

### All packages bumped to 0.2.0
`agentmetrics`, `agentmetrics-shared`, `agentmetrics-server`, `agentmetrics-anthropic`, `agentmetrics-autogen`, `agentmetrics-crewai`, `agentmetrics-langchain`, `agentmetrics-llamaindex`, `agentmetrics-openai-agents`, `agentmetrics-hermes`, `@agentmetrics/core`, `agentmetrics` (JS), `agentmetrics-anthropic` (JS), `agentmetrics-langchain` (JS). OpenClaw bumped to 0.3.0.

---

## June 18, 2026 — Audit hardening (all 49 issues resolved)

### Critical
- Fixed broken Alembic migration chain (002 placeholder restores PostgreSQL first-run)
- Fixed Anthropic Python/JS double-counting tool_calls on error results
- Fixed Sidebar navigation using `href` instead of React Router `to` (caused full-page reloads)

### High
- AuthContext: capped retries at 5 with exponential backoff (was infinite loop)
- API client 401: replaced hard redirect with `api:unauthorized` custom event (no React state loss)
- Docker: both API and dashboard containers now run as non-root users
- Removed test dependencies (pytest, httpx) from production requirements.txt
- AutoGen: added cache_read_tokens, cache_write_tokens, estimated_cost_usd to payloads
- Added loop_count field to EventCreate schema and router mapping
- Fixed self-hosting docs: correct ports (8099/3099), env vars, CLI commands, added backup guide

### Medium
- Added React ErrorBoundary to App.jsx
- Extracted shared helper functions (timeSince, fmtMs, fmtDur, agentDisplayName, healthOf, latencyColor) to src/lib/helpers.js — 6 files updated
- Fixed Seo.jsx hardcoded agentmetrics.dev URLs → window.location.origin
- Merged duplicate usePolling calls on DashboardPage into one 10s combined fetch
- LlamaIndex: bounded _root_cache with LRU eviction at 4096 entries
- LangChain JS: Path 2 (llmOutput fallback) now extracts cache tokens
- CrewAI: added threading.Lock to protect shared state under concurrent callbacks
- WAL directory (Hermes/OpenClaw) now created with chmod 0700; security notes added to docs
- CI: added PostgreSQL test job (api-test-postgres with postgres:16 service)
- CI: added compose smoke test job (full stack up + health check)
- Added dashboard nginx healthcheck to docker-compose.yml
- Mapped sdk_version to run_metadata in events router
- Removed dead env vars from render.yaml (SECRET_KEY, API_KEY_HMAC_SECRET) and fly.toml (build_target)
- Changed PostgreSQL default password placeholder in docker-compose.yml
- Added nginx cache headers for static assets (1-year immutable for JS/CSS, 30-day for images)
- Removed dead single_tenant config field from api/app/config.py

### Low
- Deleted dead PasswordInput.jsx component
- Removed dead PerformanceTab and ReliabilityTab from InsightsPage.jsx
- Fixed duplicate @keyframes vizPulse in AgentVisualizer.jsx
- Added 150ms debounce to CommandPalette search
- Fixed module-scoped _nextId in ToastContext → useRef (safe under HMR)
- Added role="img" to Logo SVG for accessibility; removed unused React import
- Created dashboard/postcss.config.js
- Removed unused React default import from 18 dashboard files (React 18 JSX transform)
- Fixed brittle model string manipulation in RunsTable.jsx
- Added VITE_AUTH_ENABLED removal from dashboard Dockerfile
- Removed duplicate pytest from requirements.txt; requirements-dev.txt is authoritative

---

## June 16, 2026

- Activity page: live agent monitoring with 5-second polling
- Setup page for first-run API key configuration
- Password/JWT auth replaced with API key auth
- SDK tracker hardened with typed events and retry logic
- Integration docs added for all 10 frameworks

---

## June 13, 2026 — Initial release

- FastAPI server with SQLite and PostgreSQL support
- React dashboard: Overview, Agents, Runs, Cost, Alerts, Integrations
- Python SDK: agentmetrics.track() decorator and configure()
- JS/TS SDK
- 10 integrations: LangChain, LangChain JS, CrewAI, LlamaIndex, OpenAI Agents, AutoGen, Anthropic, Anthropic JS, OpenClaw, Hermes
- Docker Compose one-command deployment
- Alert rules with Slack webhook notifications
- Python CLI: agentmetrics dashboard
