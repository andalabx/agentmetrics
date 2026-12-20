# agentmetrics - JavaScript / TypeScript SDK

[![npm](https://img.shields.io/npm/v/agentmetrics?color=6366f1&label=npm&logo=npm&logoColor=white)](https://www.npmjs.com/package/agentmetrics)
[![Node 18+](https://img.shields.io/badge/node-18+-339933?logo=node.js&logoColor=white)](https://www.npmjs.com/package/agentmetrics)
[![License: MIT](https://img.shields.io/badge/license-MIT-6366f1)](../LICENSE)

AgentMetrics JavaScript/TypeScript SDK. Wrap any async agent function with `agentmetrics.track()` and every run reports back to your dashboard showing latency, cost, token usage, tool calls, and failures, self-hosted with no account required.

---

## Install

```bash
npm install agentmetrics
```

Requires Node.js 18.19 or later. Works with TypeScript, ESM, and CommonJS. It reports through OpenTelemetry, and the install includes what OpenAI and Anthropic need. For LangChain.js also install `@arizeai/openinference-instrumentation-langchain`. To connect it to a server, run `npx agentmetrics setup` (see [Set up AgentMetrics](../../docs/setup.md)).

---

## Quickstart

```typescript
import agentmetrics from "agentmetrics";
import OpenAI from "openai";
import Anthropic from "@anthropic-ai/sdk";

agentmetrics.configure({ apiKey: "am_your_key", baseUrl: "http://localhost:8099" });
agentmetrics.instrument({ openai: OpenAI, anthropic: Anthropic }); // pass what you imported

const run = agentmetrics.track("my-agent", async (task: string) => {
  const answer = await callLlm(task);
  return answer;
});

const result = await run("summarize this document");
```

`instrument()` counts tokens from streamed responses too. OpenAI only sends usage on a stream when the request sets `stream_options: { include_usage: true }`.

---

## API

### `agentmetrics.configure()`

Call once at startup before any `track()` wrappers execute. Every option is optional. What you leave out comes from `AGENTMETRICS_URL` and `AGENTMETRICS_API_KEY`, then from the file `agentmetrics setup` saved (override its path with `AGENTMETRICS_CONNECTION_FILE`).

```typescript
agentmetrics.configure({
  apiKey: "am_your_key",             // printed when the server first starts
  baseUrl: "http://localhost:8099",  // AgentMetrics server address
  sampleRate: 1.0,                   // optional, 0.0 to 1.0
});
```

### `agentmetrics.instrument()`

Watches the LLM libraries you use to capture the token counts and model name of every call, and is safe to call multiple times. Call `configure()` first.

```typescript
import OpenAI from "openai";
import Anthropic from "@anthropic-ai/sdk";

agentmetrics.instrument({ openai: OpenAI, anthropic: Anthropic });
```

Supported: **OpenAI** (+ Azure, Groq, Together AI), **Anthropic**, **LangChain.js** (with its extra package)

**Pass the libraries you import.** A program that uses `import` (ES modules) holds a different copy of a library than the one the SDK finds on its own, so without them its calls are not seen and show no tokens or cost. A CommonJS program can call `instrument()` with no arguments. For LangChain.js pass its callback manager: `langchain: await import("@langchain/core/callbacks/manager")`.

Each model call becomes its own step under the run, with its model and tokens. Prompts and answers are hidden before anything leaves your program.

### How it reports

Runs, steps, tools and model calls go to your server as OpenTelemetry spans, through a provider the SDK keeps to itself. It never replaces the one your program may already use. It does register a context manager so a call made inside a run is found as part of it, unless your program already registered one. Set `AGENTMETRICS_OTEL=0` to use the built-in sender instead. The SDK does the same on its own if the OpenTelemetry packages are missing or cannot start. A library with no OpenTelemetry package installed is watched by the SDK's older patch, as before.


### `agentmetrics.track()`

Wraps an async agent function. Returns a new function with identical signature.

```typescript
const run = agentmetrics.track("my-agent", async (task: string) => {
  return await callLlm(task);
});

// With metadata
const run = agentmetrics.track(
  { agentId: "my-agent", metadata: { env: "production" } },
  async (task: string) => callLlm(task)
);
```

**Signature**

```typescript
agentmetrics.track(
  agentId: string | TrackOptions,
  fn: (...args: unknown[]) => Promise<unknown>
): (...args: Parameters<fn>) => Promise<ReturnType<fn>>
```

### `agentmetrics.step()`

Times a named phase within a tracked agent.

```typescript
const run = agentmetrics.track("pipeline", async (query: string) => {
  const docs = await agentmetrics.step("retrieve", () => vectorSearch(query));
  const answer = await agentmetrics.step("generate", () => callLlm(query, docs));
  return answer;
});
```

### `agentmetrics.tool()`

Tracks an individual tool call within a tracked agent.

```typescript
const run = agentmetrics.track("research-agent", async (query: string) => {
  const results = await agentmetrics.tool("web_search", () => webSearch(query));
  return summarize(results);
});
```

### `agentmetrics.score()`

Attaches a named evaluation score to the current run. Call from inside a `track()` wrapper.

```typescript
const run = agentmetrics.track("my-agent", async (task: string) => {
  const answer = await callLlm(task);
  agentmetrics.score("relevance", 0.92);
  return answer;
});
```

### `agentmetrics.flush()`

Drains all buffered events. Call before `process.exit()` in scripts.

```typescript
await agentmetrics.flush();
```

### `agentmetrics.heartbeat()`

Tells the server the agent is alive, every 60 seconds by default. Use it for an agent that waits for work, so quiet is not mistaken for dead. A clean exit reports that it stopped on purpose; a crash or `kill -9` reports nothing, which is how the server notices. See [alerts](../../docs/alerts.md#know-when-an-agent-goes-quiet).

```typescript
agentmetrics.heartbeat("support-bot", { intervalMs: 60_000 }); // at least 5000
await agentmetrics.stopHeartbeat(); // call it from your SIGTERM / SIGINT handler
```

### `agentmetrics.traceId`

Returns the active trace ID from inside a tracked function.

```typescript
const run = agentmetrics.track("my-agent", async (task: string) => {
  console.log(agentmetrics.traceId); // a 32-character id, e.g. "4bf92f3577b34da6a3ce929d0e0e4736"
  return await callLlm(task);
});
```

---

## TypeScript

Full TypeScript types are bundled with the package.

```typescript
import agentmetrics, { type TrackOptions, type AgentMetricsOptions } from "agentmetrics";
```

## CommonJS

```javascript
const agentmetrics = require("agentmetrics");

agentmetrics.configure({ apiKey: "am_your_key", baseUrl: "http://localhost:8099" });
agentmetrics.instrument(); // CommonJS finds the libraries by itself

const run = agentmetrics.track("my-agent", async (task) => callLlm(task));
```

---

## License

[MIT](../LICENSE)
