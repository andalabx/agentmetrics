import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { join } from "node:path";
import Anthropic from "@anthropic-ai/sdk";
import { InMemorySpanExporter } from "@opentelemetry/sdk-trace-base";
import OpenAI from "openai";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { Otel, otelEnabled } from "./otel.js";
import { AgentMetrics, currentAgentId } from "./tracker.js";
import { VERSION } from "./version.js";

const exporter = new InMemorySpanExporter();

function tracker(options: { sampleRate?: number } = {}): AgentMetrics {
  vi.stubEnv("AGENTMETRICS_OTEL", "0");
  const am = new AgentMetrics();
  am.configure({ apiKey: "k", baseUrl: "http://localhost:8099", ...options });
  vi.unstubAllEnvs();
  const internals = am as unknown as { _otel: Otel | null; _batcher: unknown };
  internals._batcher = null;
  internals._otel = new Otel({
    baseUrl: "http://localhost:8099",
    apiKey: "k",
    agentOf: currentAgentId,
    sdkVersion: VERSION,
    sampleRate: options.sampleRate,
    exporter,
  });
  return am;
}

function spans() {
  return exporter.getFinishedSpans();
}

function span(name: string) {
  const found = spans().find((s) => s.name === name);
  if (!found) throw new Error(`no span named ${name}`);
  return found;
}

const SECRET = "my secret medical question";

function completion(): Response {
  return Response.json({
    id: "c1",
    object: "chat.completion",
    created: 1,
    model: "gpt-4o-mini",
    choices: [
      { index: 0, finish_reason: "stop", message: { role: "assistant", content: "answer is 42" } },
    ],
    usage: { prompt_tokens: 12, completion_tokens: 6, total_tokens: 18 },
  });
}

function message(): Response {
  return Response.json({
    id: "m1",
    type: "message",
    role: "assistant",
    model: "claude-3-5-haiku",
    content: [{ type: "text", text: "answer is 42" }],
    stop_reason: "end_turn",
    usage: { input_tokens: 11, output_tokens: 5 },
  });
}

beforeEach(() => {
  exporter.reset();
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("runs", () => {
  it("is one root span with the agent name", async () => {
    const am = tracker();
    const agent = am.track("my-agent", async (x: unknown) => (x as number) * 2);
    expect(await agent(2)).toBe(4);
    expect(spans()).toHaveLength(1);
    const run = span("my-agent");
    expect(run.parentSpanContext).toBeUndefined();
    expect(run.attributes["agentmetrics.agent_id"]).toBe("my-agent");
    expect(run.attributes["openinference.span.kind"]).toBe("AGENT");
    expect(run.attributes["agentmetrics.sdk_version"]).toBe(VERSION);
    expect(run.status.code).not.toBe(2);
  });

  it("fails with one line and no stack trace", async () => {
    const am = tracker();
    const agent = am.track("my-agent", async () => {
      throw new Error("bad input\n    at somewhere (file.js:1:1)");
    });
    await expect(agent()).rejects.toThrow("bad input");
    const run = span("my-agent");
    expect(run.status.code).toBe(2);
    expect(run.status.message).toBe("bad input");
    expect(run.events).toHaveLength(0);
  });

  it("says what an error was when it has no message", async () => {
    const am = tracker();
    const agent = am.track("my-agent", async () => {
      throw new TypeError();
    });
    await expect(agent()).rejects.toThrow();
    expect(span("my-agent").status.message).toBe("TypeError");
  });

  it("attaches only plain metadata", async () => {
    const am = tracker();
    const agent = am.track(
      { agentId: "my-agent", metadata: { team: "search", attempt: 3, nested: { a: 1 } } },
      async () => 1
    );
    await agent();
    const attrs = span("my-agent").attributes;
    expect(attrs["agentmetrics.metadata.team"]).toBe("search");
    expect(attrs["agentmetrics.metadata.attempt"]).toBe(3);
    expect(Object.keys(attrs).some((k) => k.includes("nested"))).toBe(false);
  });

  it("puts scores on the run", async () => {
    const am = tracker();
    const agent = am.track("my-agent", async () => {
      am.score("relevance", 0.9);
    });
    await agent();
    expect(span("my-agent").attributes["agentmetrics.score.relevance"]).toBe(0.9);
  });

  it("nests a run inside a run, under one trace", async () => {
    const am = tracker();
    const inner = am.track("inner", async () => am.traceId);
    const outer = am.track("outer", async () => [am.traceId, await inner()]);
    const [outerId, innerId] = (await outer()) as [string, string];
    expect(outerId).toBe(innerId);
    expect(outerId).toHaveLength(32);
    expect(span("inner").parentSpanContext?.spanId).toBe(span("outer").spanContext().spanId);
    expect(am.traceId).toBeUndefined();
  });

  it("still runs the function when it is sampled out", async () => {
    const am = tracker({ sampleRate: 0 });
    const agent = am.track("my-agent", async () => "ran");
    expect(await agent()).toBe("ran");
    expect(spans()).toHaveLength(0);
  });

  it("applies a rate given for one agent, including to the model calls inside it", async () => {
    const am = tracker();
    const agent = am.track({ agentId: "my-agent", sampleRate: 0 }, async () => {
      await am.tool("search", () => "ok");
      (am as unknown as { _usage: (...a: unknown[]) => void })._usage(undefined, "gpt-4o", 5, 1);
      return "ran";
    });
    expect(await agent()).toBe("ran");
    expect(spans()).toHaveLength(0);
  });

  it("lets a rate given for one agent beat the overall one", async () => {
    const am = tracker({ sampleRate: 0 });
    const agent = am.track({ agentId: "my-agent", sampleRate: 1 }, async () => "ran");
    expect(await agent()).toBe("ran");
    expect(spans()).toHaveLength(1);
  });

  it("keeps the metadata of a step and a tool", async () => {
    const am = tracker();
    const agent = am.track("my-agent", async () => {
      await am.step("plan", () => 1, { metadata: { doc: 7, nested: { a: 1 } } });
      await am.tool("search", () => 1, { metadata: { query: "x" } });
    });
    await agent();
    expect(span("plan").attributes["agentmetrics.metadata.doc"]).toBe(7);
    expect(Object.keys(span("plan").attributes).some((k) => k.includes("nested"))).toBe(false);
    expect(span("search").attributes["agentmetrics.metadata.query"]).toBe("x");
  });
});

describe("steps, tools and model calls", () => {
  it("are child spans of the run", async () => {
    const am = tracker();
    const agent = am.track("my-agent", async () => {
      await am.step("plan", () => "ok", { stepType: "llm" });
      await am.tool("search", () => "ok");
      await expect(
        am.tool("lookup", () => {
          throw new Error("missing");
        })
      ).rejects.toThrow("missing");
    });
    await agent();
    const run = span("my-agent");
    for (const name of ["plan", "search", "lookup"]) {
      expect(span(name).parentSpanContext?.spanId).toBe(run.spanContext().spanId);
      expect(span(name).attributes["agentmetrics.agent_id"]).toBe("my-agent");
    }
    expect(span("plan").attributes["agentmetrics.step_type"]).toBe("llm");
    expect(span("search").attributes["openinference.span.kind"]).toBe("TOOL");
    expect(span("search").attributes["tool.name"]).toBe("search");
    expect(span("lookup").status.code).toBe(2);
  });

  it("make no span outside a run", async () => {
    const am = tracker();
    expect(await am.step("loose", () => 1)).toBe(1);
    expect(await am.tool("loose", () => 2)).toBe(2);
    expect(spans()).toHaveLength(0);
  });

  it("record a model call from an older patch, with cached tokens added to the input", async () => {
    const am = tracker();
    const agent = am.track("my-agent", async () => {
      const usage = (am as unknown as { _usage: (...a: unknown[]) => void })._usage.bind(am);
      usage(undefined, "claude-opus-4", 100, 20, 30, 5);
    });
    await agent();
    const call = span("llm");
    expect(call.parentSpanContext?.spanId).toBe(span("my-agent").spanContext().spanId);
    expect(call.attributes["llm.model_name"]).toBe("claude-opus-4");
    expect(call.attributes["llm.token_count.prompt"]).toBe(135);
    expect(call.attributes["llm.token_count.completion"]).toBe(20);
    expect(call.attributes["llm.token_count.prompt_details.cache_read"]).toBe(30);
    expect(call.attributes["agentmetrics.agent_id"]).toBe("my-agent");
  });
});

describe("watching libraries", () => {
  let am: AgentMetrics;

  beforeAll(() => {
    am = tracker();
    // The way a program that uses import hands over what it imported.
    am.instrument({ openai: OpenAI, anthropic: Anthropic });
  });

  it("records an OpenAI call under the run, with tokens and no content", async () => {
    const client = new OpenAI({
      apiKey: "k",
      baseURL: "http://x/v1",
      fetch: async () => completion(),
    });
    const agent = am.track("my-agent", async () => {
      await client.chat.completions.create({
        model: "gpt-4o-mini",
        messages: [{ role: "user", content: SECRET }],
      });
    });
    await agent();
    const call = span("OpenAI Chat Completions");
    expect(call.parentSpanContext?.spanId).toBe(span("my-agent").spanContext().spanId);
    expect(call.attributes["llm.model_name"]).toBe("gpt-4o-mini");
    expect(call.attributes["llm.token_count.prompt"]).toBe(12);
    expect(call.attributes["llm.token_count.completion"]).toBe(6);
    expect(call.attributes["agentmetrics.agent_id"]).toBe("my-agent");
    const all = JSON.stringify(spans().map((s) => s.attributes));
    expect(all).not.toContain(SECRET);
    expect(all).not.toContain("answer is 42");
  });

  it("records an Anthropic call under the run, with tokens and no content", async () => {
    const client = new Anthropic({
      apiKey: "k",
      baseURL: "http://x",
      fetch: async () => message(),
    });
    const agent = am.track("my-agent", async () => {
      await client.messages.create({
        model: "claude-3-5-haiku",
        max_tokens: 20,
        messages: [{ role: "user", content: SECRET }],
      });
    });
    await agent();
    const call = span("Anthropic Messages");
    expect(call.parentSpanContext?.spanId).toBe(span("my-agent").spanContext().spanId);
    expect(call.attributes["llm.token_count.prompt"]).toBe(11);
    expect(call.attributes["llm.token_count.completion"]).toBe(5);
    const all = JSON.stringify(spans().map((s) => s.attributes));
    expect(all).not.toContain(SECRET);
    expect(all).not.toContain("answer is 42");
  });

  it("makes a model call with no run a run of its own", async () => {
    const client = new OpenAI({
      apiKey: "k",
      baseURL: "http://x/v1",
      fetch: async () => completion(),
    });
    await client.chat.completions.create({
      model: "gpt-4o-mini",
      messages: [{ role: "user", content: SECRET }],
    });
    const call = span("OpenAI Chat Completions");
    expect(call.parentSpanContext).toBeUndefined();
    expect(call.attributes["agentmetrics.agent_id"]).toBe("javascript");
  });
});

describe("a program that loads the library after instrument()", () => {
  it("is patched once, so a call is not counted twice", () => {
    const require = createRequire(join(process.cwd(), "package.json"));
    const am = tracker();
    am.instrument();
    const loaded = require("openai") as { OpenAI?: typeof OpenAI; default?: typeof OpenAI };
    const client = loaded.OpenAI ?? loaded.default;
    let method = client?.Chat.Completions.prototype.create as { __original?: unknown } | undefined;
    let wrappers = 0;
    while (method?.__original) {
      wrappers += 1;
      method = method.__original as { __original?: unknown };
    }
    expect(wrappers).toBe(1);
  });
});

describe("the switch", () => {
  it("is on by default and off with the environment", () => {
    vi.stubEnv("AGENTMETRICS_OTEL", "");
    vi.unstubAllEnvs();
    delete process.env["AGENTMETRICS_OTEL"];
    expect(otelEnabled()).toBe(true);
    for (const value of ["0", "false", "OFF", "no"]) {
      vi.stubEnv("AGENTMETRICS_OTEL", value);
      expect(otelEnabled()).toBe(false);
    }
  });

  it("makes configure() use OpenTelemetry by default", async () => {
    delete process.env["AGENTMETRICS_OTEL"];
    const am = new AgentMetrics();
    am.configure({ apiKey: "k", baseUrl: "http://localhost:8099" });
    const internals = am as unknown as { _otel: Otel | null; _batcher: unknown };
    expect(internals._otel).not.toBeNull();
    expect(internals._batcher).toBeNull();
    await internals._otel?.shutdown();
  });

  it("keeps the built-in sender when it is switched off", () => {
    vi.stubEnv("AGENTMETRICS_OTEL", "0");
    const am = new AgentMetrics();
    am.configure({ apiKey: "k", baseUrl: "http://localhost:8099" });
    const internals = am as unknown as { _otel: Otel | null; _batcher: unknown };
    expect(internals._otel).toBeNull();
    expect(internals._batcher).not.toBeNull();
  });

  it("uses the older patch for a library when OpenTelemetry is off", async () => {
    vi.stubEnv("AGENTMETRICS_OTEL", "0");
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const am = new AgentMetrics();
    am.configure({ apiKey: "k", baseUrl: "http://localhost:8099" });
    class Completions {
      create(): Promise<unknown> {
        return Promise.resolve({ usage: { prompt_tokens: 7, completion_tokens: 3 } });
      }
    }
    class Fake {
      chat = { completions: new Completions() };
    }
    am.instrument({ openai: Fake });
    const agent = am.track("my-agent", async () => {
      await new Fake().chat.completions.create();
    });
    await agent();
    await am.flush();
    vi.unstubAllGlobals();
    const events = fetchMock.mock.calls.flatMap(([, init]) => {
      const body = JSON.parse((init as { body: string }).body) as {
        events?: Record<string, unknown>[];
      };
      return body.events ?? [];
    });
    expect(events.find((e) => e["event_name"] === "agent_end")?.["input_tokens"]).toBe(7);
  });

  it("sends what is waiting when flushed", async () => {
    const am = tracker();
    const internals = am as unknown as { _otel: Otel };
    const flush = vi.spyOn(internals._otel.provider, "forceFlush").mockResolvedValue();
    await am.flush();
    expect(flush).toHaveBeenCalledOnce();
  });
});

describe("the version", () => {
  it("matches package.json", () => {
    const pkg = JSON.parse(readFileSync(join(process.cwd(), "package.json"), "utf-8")) as {
      version: string;
    };
    expect(VERSION).toBe(pkg.version);
  });
});

describe("what is sent to the server", () => {
  it("leaves out headers the environment sets for other exporters", async () => {
    const seen: { auth?: string; key?: string }[] = [];
    const server = createServer((req, res) => {
      req.resume();
      req.on("end", () => {
        seen.push({
          auth: req.headers["authorization"],
          key: req.headers["x-api-key"] as string | undefined,
        });
        res.setHeader("content-type", "application/json");
        res.end("{}");
      });
    });
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const address = server.address() as { port: number };
    vi.stubEnv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=VENDOR-SECRET");
    vi.stubEnv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", "authorization=VENDOR-SECRET");
    const am = new AgentMetrics();
    am.configure({ apiKey: "am_key", baseUrl: `http://127.0.0.1:${address.port}` });
    await am.track("my-agent", async () => 1)();
    await am.flush();
    await (am as unknown as { _otel: Otel })._otel.shutdown();
    await new Promise((resolve) => server.close(resolve));
    expect(seen).toEqual([{ auth: undefined, key: "am_key" }]);
    expect(process.env["OTEL_EXPORTER_OTLP_HEADERS"]).toBe("authorization=VENDOR-SECRET");
  });
});
