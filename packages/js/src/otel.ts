// The SDK's OpenTelemetry path: one private provider that sends runs, steps, tools and model calls
// to the server's /v1/traces. It is never installed as the global provider, so it cannot clash
// with an OpenTelemetry setup the program already has.

import type { Attributes, Span } from "@opentelemetry/api";
import type { ReadableSpan, Sampler, SpanExporter } from "@opentelemetry/sdk-trace-base";
import { logWarn } from "./log";

export type Library = "openai" | "anthropic" | "langchain";

interface Instrumentor {
  // The package that watches the library, and the class in it.
  pkg: string;
  cls: string;
  // The library's own module, and the property it patches when handed a class instead of the
  // module (null when the class itself is what it wants).
  module: string;
  property: string | null;
}

const INSTRUMENTORS: Record<Library, Instrumentor> = {
  openai: {
    pkg: "@arizeai/openinference-instrumentation-openai",
    cls: "OpenAIInstrumentation",
    module: "openai",
    property: "OpenAI",
  },
  anthropic: {
    pkg: "@arizeai/openinference-instrumentation-anthropic",
    cls: "AnthropicInstrumentation",
    module: "@anthropic-ai/sdk",
    property: null,
  },
  langchain: {
    pkg: "@arizeai/openinference-instrumentation-langchain",
    cls: "LangChainInstrumentation",
    module: "@langchain/core/callbacks/manager",
    property: null,
  },
};

// Instrumentors put the prompt and the answer on their spans unless told not to. The server never
// stores either, so everything that carries content is hidden before it leaves.
const HIDE_CONTENT = {
  hideInputs: true,
  hideOutputs: true,
  hideInputMessages: true,
  hideOutputMessages: true,
  hideInputImages: true,
  hideInputText: true,
  hideOutputText: true,
  hideEmbeddingVectors: true,
  hidePrompts: true,
  hideLLMTools: true,
};

// The exporter merges these into what it sends. They belong to whatever else the program exports
// to, and their credentials must not reach this server.
const HEADER_VARIABLES = ["OTEL_EXPORTER_OTLP_HEADERS", "OTEL_EXPORTER_OTLP_TRACES_HEADERS"];

function withoutHeaderVariables<T>(build: () => T): T {
  const saved = HEADER_VARIABLES.map((name) => [name, process.env[name]] as const);
  for (const [name] of saved) delete process.env[name];
  try {
    return build();
  } finally {
    for (const [name, value] of saved) {
      if (value !== undefined) process.env[name] = value;
    }
  }
}

const OFF = new Set(["0", "false", "off", "no"]);

function load(name: string): Record<string, unknown> | null {
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- loaded on demand so a missing package falls back to the built-in sender
    return require(name) as Record<string, unknown>;
  } catch {
    return null;
  }
}

// True when the SDK should report through OpenTelemetry: its packages are installed and
// AGENTMETRICS_OTEL is not switched off.
export function otelEnabled(): boolean {
  const flag = (process.env["AGENTMETRICS_OTEL"] ?? "1").trim().toLowerCase();
  if (OFF.has(flag)) return false;
  return [
    "@opentelemetry/api",
    "@opentelemetry/context-async-hooks",
    "@opentelemetry/resources",
    "@opentelemetry/sdk-trace-base",
    "@opentelemetry/exporter-trace-otlp-http",
  ].every((name) => load(name) !== null);
}

export interface OtelOptions {
  baseUrl: string;
  apiKey: string;
  agentOf: () => string | undefined;
  sdkVersion: string;
  sampleRate?: number;
  compress?: boolean;
  // Tests hand in an in-memory exporter.
  exporter?: SpanExporter;
}

let contextManagerSet = false;

// A span made inside a run must find the run as its parent, wherever the code awaits. That needs a
// context manager. If the program already registered one, theirs is used.
function ensureContextManager(): void {
  if (contextManagerSet) return;
  const api = load("@opentelemetry/api") as typeof import("@opentelemetry/api");
  const hooks = load(
    "@opentelemetry/context-async-hooks"
  ) as typeof import("@opentelemetry/context-async-hooks");
  const manager = new hooks.AsyncLocalStorageContextManager().enable();
  if (!api.context.setGlobalContextManager(manager)) manager.disable();
  contextManagerSet = true;
}

export class Otel {
  readonly provider: import("@opentelemetry/sdk-trace-base").BasicTracerProvider;
  private readonly tracer: import("@opentelemetry/api").Tracer;
  private readonly sdkVersion: string;

  constructor(options: OtelOptions) {
    ensureContextManager();
    const base = load(
      "@opentelemetry/sdk-trace-base"
    ) as typeof import("@opentelemetry/sdk-trace-base");
    const resources = load("@opentelemetry/resources") as typeof import("@opentelemetry/resources");
    const defaultAgent = process.env["AGENTMETRICS_AGENT_ID"] || "javascript";
    const agentOf = options.agentOf;
    this.sdkVersion = options.sdkVersion;

    // Every span gets the agent's name, including the ones a library's instrumentor makes.
    const stamp = {
      onStart(span: unknown): void {
        const s = span as Span & ReadableSpan;
        if (s.attributes["agentmetrics.agent_id"] === undefined) {
          s.setAttribute("agentmetrics.agent_id", agentOf() ?? defaultAgent);
        }
      },
      onEnd(): void {},
      forceFlush: () => Promise.resolve(),
      shutdown: () => Promise.resolve(),
    };

    let exporter = options.exporter;
    if (exporter === undefined) {
      const { OTLPTraceExporter } = load(
        "@opentelemetry/exporter-trace-otlp-http"
      ) as typeof import("@opentelemetry/exporter-trace-otlp-http");
      exporter = withoutHeaderVariables(
        () =>
          new OTLPTraceExporter({
            url: `${options.baseUrl}/v1/traces`,
            headers: options.apiKey ? { "x-api-key": options.apiKey } : {},
            compression: options.compress ? "gzip" : "none",
          } as ConstructorParameters<typeof OTLPTraceExporter>[0])
      );
    }
    const processor =
      options.exporter === undefined
        ? new base.BatchSpanProcessor(exporter, {
            maxExportBatchSize: 20,
            scheduledDelayMillis: 2000,
          })
        : new base.SimpleSpanProcessor(exporter);

    // A run may carry its own rate. Everything inside it follows the run, because a span with a
    // parent takes the parent's decision.
    const clamp = (rate: number): number => Math.max(0, Math.min(1, rate));
    const byRate = new Map<number, InstanceType<typeof base.TraceIdRatioBasedSampler>>();
    const rootSampler: Sampler = {
      shouldSample(context, traceId, _name, _kind, attributes) {
        const asked = attributes["agentmetrics.sample_rate"];
        const rate = clamp(typeof asked === "number" ? asked : (options.sampleRate ?? 1));
        let sampler = byRate.get(rate);
        if (sampler === undefined) {
          sampler = new base.TraceIdRatioBasedSampler(rate);
          byRate.set(rate, sampler);
        }
        return sampler.shouldSample(context, traceId);
      },
      toString: () => "AgentMetricsSampler",
    };
    this.provider = new base.BasicTracerProvider({
      resource: resources.resourceFromAttributes({ "service.name": defaultAgent }),
      sampler: new base.ParentBasedSampler({ root: rootSampler }),
      spanProcessors: [stamp, processor],
    });
    this.tracer = this.provider.getTracer("agentmetrics");
  }

  // Watch a library with its OpenInference instrumentor. False means this path does not cover it
  // (the package is missing), so the older patch should. `given` is the library as the program
  // imported it: an ES module program holds a different copy than require() finds, so only the one
  // it passes in is the one its calls go through.
  instrument(library: Library, given?: unknown): boolean {
    const spec = INSTRUMENTORS[library];
    const target = given ?? load(spec.module);
    if (target === null || target === undefined) return false;
    const pkg = load(spec.pkg);
    const Instrumentation = pkg?.[spec.cls] as
      | (new (config: Record<string, unknown>) => { manuallyInstrument(module: unknown): void })
      | undefined;
    if (Instrumentation === undefined) return false;
    const instrumentation = new Instrumentation({
      tracerProvider: this.provider,
      traceConfig: HIDE_CONTENT,
      // Only the library the program hands over is patched, never what it loads later.
      instrumentationConfig: { enabled: false },
    });
    // What the program imported is the library's module or its client class, and the module can
    // itself be a function. Only a class on its own is wrapped to look like a module.
    const hasProperty =
      spec.property !== null && (target as Record<string, unknown>)[spec.property] !== undefined;
    const asModule =
      spec.property !== null && typeof target === "function" && !hasProperty
        ? { [spec.property]: target }
        : target;
    instrumentation.manuallyInstrument(asModule);
    return true;
  }

  async span<T>(
    name: string,
    attributes: Attributes,
    fn: (span: Span) => T | Promise<T>
  ): Promise<T> {
    return this.tracer.startActiveSpan(name, { attributes }, async (span) => {
      try {
        return await fn(span);
      } catch (err) {
        this.fail(span, err instanceof Error ? err.message || err.name : String(err));
        throw err;
      } finally {
        span.end();
      }
    });
  }

  // A failed span says what went wrong in one line. The stack trace stays on the machine.
  fail(span: Span, message: string): void {
    span.setStatus({ code: 2, message: message.split("\n")[0]!.slice(0, 500) });
  }

  // A model call seen by an older patch, as a span of its own under the current run.
  modelCall(
    model: string | undefined,
    inputTokens: number,
    outputTokens: number,
    cacheRead = 0,
    cacheWrite = 0
  ): void {
    // The server takes cached tokens out of the input count, so they go in on the way here.
    const attributes: Attributes = {
      "openinference.span.kind": "LLM",
      "llm.token_count.prompt": inputTokens + cacheRead + cacheWrite,
      "llm.token_count.completion": outputTokens,
    };
    if (model) attributes["llm.model_name"] = model;
    if (cacheRead) attributes["llm.token_count.prompt_details.cache_read"] = cacheRead;
    if (cacheWrite) attributes["llm.token_count.prompt_details.cache_write"] = cacheWrite;
    this.tracer.startSpan("llm", { attributes }).end();
  }

  get version(): string {
    return this.sdkVersion;
  }

  currentTraceId(): string | undefined {
    const api = load("@opentelemetry/api") as typeof import("@opentelemetry/api");
    const context = api.trace.getActiveSpan()?.spanContext();
    return context !== undefined && api.isSpanContextValid(context) ? context.traceId : undefined;
  }

  async flush(): Promise<void> {
    try {
      await this.provider.forceFlush();
    } catch (err) {
      logWarn(`agentmetrics: could not send spans (${err instanceof Error ? err.message : err})`);
    }
  }

  async shutdown(): Promise<void> {
    await this.provider.shutdown();
  }
}
