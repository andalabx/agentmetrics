# agentmetrics - Python SDK

[![PyPI](https://img.shields.io/pypi/v/agentmetrics?color=6366f1&label=pypi&logo=python&logoColor=white)](https://pypi.org/project/agentmetrics)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-3776AB?logo=python&logoColor=white)](https://pypi.org/project/agentmetrics)
[![License: MIT](https://img.shields.io/badge/license-MIT-6366f1)](../LICENSE)

AgentMetrics Python SDK. Add `@agentmetrics.track` to any agent function and every run reports back to your dashboard showing latency, cost, token usage, tool calls, and failures, self-hosted with no account required.

---

## Install

```bash
pip install agentmetrics
```

Requires Python 3.9 or later. This is the SDK and the `agentmetrics` command. It reports through OpenTelemetry, and the install includes what OpenAI and Anthropic need. For other libraries add an extra, for example `pip install "agentmetrics[litellm]"`. The extras are `litellm`, `mistralai`, `langchain`, `llama-index`, `google-genai` and `cohere`, and `all` takes every one. To also install and connect a server, run `agentmetrics setup` (see [Set up AgentMetrics](../../docs/setup.md)).

---

## Quickstart

```python
import agentmetrics

agentmetrics.configure(api_key="am_your_key", base_url="http://localhost:8099")
agentmetrics.instrument()  # watches OpenAI, Anthropic, and any other supported library you have

@agentmetrics.track(agent_id="my-agent")
def run(task: str) -> str:
    answer = call_llm(task)
    return answer
```

Every call to `run()` reports to your dashboard showing duration, cost, token usage, tool calls, and when it failed.

After `agentmetrics setup`, leave the arguments out: `agentmetrics.configure()` reads the address and key setup saved in `~/.config/agentmetrics/connection.json` (`%APPDATA%\agentmetrics\` on Windows).

---

## API

### `agentmetrics.configure()`

Call once at startup before any `@track` decorators execute. Every argument is optional. What you leave out comes from `AGENTMETRICS_URL` and `AGENTMETRICS_API_KEY`, then from the file `agentmetrics setup` saved (override its path with `AGENTMETRICS_CONNECTION_FILE`).

```python
agentmetrics.configure(
    api_key="am_your_key",             # printed when the server first starts
    base_url="http://localhost:8099",  # AgentMetrics server address
    environment="production",          # optional, tags every run
    sample_rate=1.0,                   # optional, 0.0 to 1.0
    batch_size=20,                     # optional, events per batch
    flush_interval=2.0,                # optional, seconds between flushes
)
```

### `agentmetrics.instrument()`

Watches the installed LLM libraries to capture the token counts and model name of every call, and is safe to call multiple times. Call `configure()` first.

```python
agentmetrics.instrument()
```

Supported: **OpenAI** (+ Azure, Groq, Together AI), **Anthropic**, **LiteLLM**, **Google Gemini**, **Cohere**, **Mistral**, **LangChain / LangGraph / CrewAI**, **LlamaIndex**

Each model call becomes its own step under the run, with its model and tokens. Prompts and answers are hidden before anything leaves your program.

Every library is watched by exactly one path, so a call is never counted twice. OpenTelemetry watches it when its package is installed (OpenAI and Anthropic come with the SDK, the rest are extras). Otherwise the SDK's older built-in patch does, as before.

### How it reports

Runs, steps, tools and model calls go to your server as OpenTelemetry spans, through a provider the SDK keeps to itself. It never replaces the one your program may already use. Set `AGENTMETRICS_OTEL=0` to use the built-in sender instead. The SDK does the same on its own if the OpenTelemetry packages are missing or cannot start.

### `@agentmetrics.track()`

Decorator for sync and async agent functions.

```python
@agentmetrics.track(agent_id="my-agent", metadata={"env": "prod"})
def run(task: str) -> str:
    return call_llm(task)

@agentmetrics.track(agent_id="async-agent")
async def run_async(task: str) -> str:
    return await call_llm_async(task)
```

| Parameter | Type | Description |
|---|---|---|
| `agent_id` | `str` | Identifier shown in the dashboard |
| `metadata` | `dict` | Optional key-value pairs attached to every run |

### `agentmetrics.step()`

Context manager for timing a named phase within a tracked agent.

```python
@agentmetrics.track(agent_id="pipeline")
def run(query: str) -> str:
    with agentmetrics.step("retrieve"):
        docs = vector_search(query)
    with agentmetrics.step("generate"):
        return call_llm(query, docs)
```

### `agentmetrics.tool()`

Context manager for tracking individual tool calls.

```python
@agentmetrics.track(agent_id="research-agent")
def run(query: str) -> str:
    with agentmetrics.tool("web_search"):
        results = web_search(query)
    return summarize(results)
```

### `agentmetrics.score()`

Attaches a named evaluation score to the current run. Call from inside a `@track` function.

```python
@agentmetrics.track(agent_id="my-agent")
def run(task: str) -> str:
    answer = call_llm(task)
    agentmetrics.score("relevance", 0.92)
    return answer
```

### `agentmetrics.flush()`

Blocks until all queued events are sent. Call before process exit in scripts.

```python
agentmetrics.flush(timeout=10.0)
```

### `agentmetrics.heartbeat()`

Tells the server the agent is alive, every 60 seconds by default. Use it for an agent that waits for work, so quiet is not mistaken for dead. A clean exit reports that it stopped on purpose; a crash or `kill -9` reports nothing, which is how the server notices. See [alerts](../../docs/alerts.md#know-when-an-agent-goes-quiet).

```python
agentmetrics.heartbeat("support-bot", interval=60)  # at least 5 seconds
agentmetrics.stop_heartbeat()                       # optional: also runs at exit
```

On `SIGTERM` Python does not run exit hooks by default; call `stop_heartbeat()` from your own handler.

### `agentmetrics.trace_id`

Returns the active trace ID from inside a tracked function.

```python
@agentmetrics.track(agent_id="my-agent")
def run(task: str) -> str:
    print(agentmetrics.trace_id)  # a 32-character id, e.g. "4bf92f3577b34da6a3ce929d0e0e4736"
    return call_llm(task)
```

---

## License

[MIT](../LICENSE)
