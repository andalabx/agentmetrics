import { resolveConnection } from "./connection";
import { HttpClient } from "./http-client";
import { logWarn } from "./log";
import { Otel, otelEnabled, type Library } from "./otel";
import { VERSION } from "./version";
import type { AgentEndEvent } from "@agentmetrics/core";
import { estimateCost } from "@agentmetrics/core";

export interface AgentMetricsOptions {
  apiKey?: string;
  baseUrl?: string;
  // Sample rate 0.0-1.0. Default 1.0 (all runs tracked).
  sampleRate?: number;
  // Gzip-compress payloads >1 KB before sending. Default false.
  compress?: boolean;
  // Allow plain HTTP to a host outside the local network. Default false.
  allowInsecure?: boolean;
}

// The libraries as the program imported them. A program that uses `import` holds a different copy
// of a library than the one require() finds, so it should hand over the one it uses.
export interface InstrumentTargets {
  openai?: unknown;
  anthropic?: unknown;
  langchain?: unknown;
}

export interface TrackOptions {
  agentId: string;
  metadata?: Record<string, unknown>;
  sampleRate?: number;
}

interface RunContext {
  traceId: string;
  agentId: string;
  steps: StepData[];
  tools: ToolData[];
  inputTokens: number;
  outputTokens: number;
  cacheReadTokens: number;
  cacheWriteTokens: number;
  llmCalls: number;
  scores: Record<string, number>;
  model?: string;
}

interface StepData {
  name: string;
  stepType?: string;
  startedAtMs: number;
  durationMs: number;
  status: "success" | "failed";
  metadata?: Record<string, unknown>;
}

interface ToolData {
  name: string;
  startedAtMs: number;
  durationMs: number;
  status: "success" | "failed";
  metadata?: Record<string, unknown>;
}

type ALS = {
  getStore: () => RunContext | undefined;
  run: (ctx: RunContext, fn: () => unknown) => unknown;
};

let _als: ALS | null = null;
try {
  // eslint-disable-next-line @typescript-eslint/no-require-imports -- async_hooks is Node-only; other runtimes use the fallback stack below
  const ah = require("async_hooks") as {
    AsyncLocalStorage: new <T>() => {
      getStore: () => T | undefined;
      run: (ctx: T, fn: () => unknown) => unknown;
    };
  };
  _als = new ah.AsyncLocalStorage<RunContext>();
} catch {}

const _stack: RunContext[] = [];

function _getCtx(): RunContext | undefined {
  return _als ? _als.getStore() : _stack.at(-1);
}

// Plain values of a step's, a tool's or a run's metadata, as span attributes.
function metadataAttributes(
  metadata: Record<string, unknown> | undefined
): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {};
  for (const [key, value] of Object.entries(metadata ?? {})) {
    if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
      out[`agentmetrics.metadata.${key}`] = value;
    }
  }
  return out;
}

// The agent of the run the program is in, so spans a library's instrumentor makes carry its name.
export function currentAgentId(): string | undefined {
  return _getCtx()?.agentId;
}

function _runInCtx<T>(ctx: RunContext, fn: () => T): T {
  if (_als) return _als.run(ctx, fn) as T;
  _stack.push(ctx);
  try {
    return fn();
  } finally {
    _stack.pop();
  }
}

type ClientClass = new (options: {
  apiKey: string;
}) => Record<string, Record<string, unknown> | undefined>;

const BATCH_SIZE = 20;
const FLUSH_INTERVAL_MS = 2000;

class BatchSender {
  private _queue: Record<string, unknown>[] = [];
  private _timer: ReturnType<typeof setTimeout> | null = null;

  constructor(private readonly client: HttpClient) {}

  enqueue(event: Record<string, unknown>): void {
    this._queue.push(event);
    if (this._queue.length >= BATCH_SIZE) {
      this._flush();
      return;
    }
    if (!this._timer) {
      this._timer = setTimeout(() => this._flush(), FLUSH_INTERVAL_MS);
    }
  }

  private _flush(): void {
    if (this._timer) {
      clearTimeout(this._timer);
      this._timer = null;
    }
    if (!this._queue.length) return;
    const batch = this._queue.splice(0);
    this.client.fireAndForgetBatch(batch);
  }

  async drain(): Promise<void> {
    this._flush();
    await this.client.flush();
    if (this._queue.length > 0) {
      this._flush();
      await this.client.flush();
    }
  }
}

function _randomUUID(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  // Fallback for Node.js < 19 and non-browser environments
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function _roundMs(ms: number): number {
  return Math.round(ms * 100) / 100;
}

// Reads token usage from a streamed response as its chunks go by. The caller still receives every
// chunk untouched, and the stream object keeps its own methods because only the iterator is wrapped.
export function observeStream<T>(
  stream: unknown,
  onChunk: (chunk: T) => void,
  onEnd: () => void
): void {
  const target = stream as { [Symbol.asyncIterator]?: () => AsyncIterator<T> };
  const original = target[Symbol.asyncIterator];
  if (typeof original !== "function") return;
  const bound = original.bind(target);
  target[Symbol.asyncIterator] = async function* () {
    try {
      for await (const chunk of { [Symbol.asyncIterator]: bound }) {
        onChunk(chunk);
        yield chunk;
      }
    } finally {
      onEnd();
    }
  };
}

interface OpenAIChunk {
  usage?: { prompt_tokens?: number; completion_tokens?: number } | null;
}

interface AnthropicEvent {
  type?: string;
  message?: { usage?: AnthropicUsage };
  usage?: AnthropicUsage;
}

interface AnthropicUsage {
  input_tokens?: number;
  output_tokens?: number;
  cache_read_input_tokens?: number;
  cache_creation_input_tokens?: number;
}

function stepEvent(
  ctx: RunContext,
  name: "step" | "execute_tool",
  index: number,
  data: StepData | ToolData
): Record<string, unknown> {
  const startedAt = Math.round(data.startedAtMs);
  const durationMs = _roundMs(data.durationMs);
  return {
    // Stable, so a retried delivery is recognized as the same step.
    event_id: `${ctx.traceId}-${name}-${index}`,
    trace_id: ctx.traceId,
    agent_id: ctx.agentId,
    platform: "javascript",
    kind: "span",
    event_name: name,
    status: data.status,
    duration_ms: durationMs,
    ts: Math.round(startedAt + durationMs),
    metadata: { started_at_ms: startedAt, span_name: data.name },
    ...(name === "execute_tool" ? { tool_calls: 1, tool_names: [data.name] } : {}),
  };
}

// The client class of a library: the one the program passed in, or else what require() finds.
function clientClass(given: unknown, name: string, property: string): ClientClass | undefined {
  if (typeof given === "function") return given as ClientClass;
  const mod =
    (given as Record<string, ClientClass | undefined> | undefined) ??
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- optional peer dependency, patched only when it is installed
    (require(name) as Record<string, ClientClass | undefined>);
  return mod[property] ?? mod["default"];
}

export class AgentMetrics {
  private _client: HttpClient | null = null;
  private _batcher: BatchSender | null = null;
  private _otel: Otel | null = null;
  private _exitHooked = false;
  private _sampleRate = 1.0;
  private _instrumented = false;
  private _heartbeats = new Map<string, ReturnType<typeof setInterval>>();
  private _heartbeatExitHooked = false;
  private _autoTried = false;

  /**
   * Call once at startup.
   * @example
   * agentmetrics.configure({ apiKey: "am_your_key" });
   * agentmetrics.instrument({ openai: OpenAI }); // optional: capture the tokens of the libraries you pass
   */
  configure(options: AgentMetricsOptions = {}): void {
    if (this._client !== null) {
      logWarn(
        "agentmetrics: configure() called more than once; overwriting previous configuration"
      );
    }
    this._sampleRate = options.sampleRate ?? 1.0;
    // With no options the key and address come from the environment or the file that
    // `agentmetrics setup` writes.
    const { apiKey, baseUrl } = resolveConnection(options.apiKey, options.baseUrl);
    this._client = new HttpClient({
      apiKey,
      baseUrl,
      compress: options.compress ?? false,
      allowInsecure: options.allowInsecure ?? false,
    });
    // The libraries an earlier instrument() watches stay bound to the provider they were given.
    const keep = this._otel !== null && this._instrumented;
    if (keep) {
      logWarn(
        "agentmetrics: configure() was called again after instrument(); runs keep reporting to the first configuration"
      );
    } else {
      if (this._otel !== null) void this._otel.shutdown();
      this._otel = null;
    }
    this._batcher = null;
    // Runs, steps, tools and model calls go out as OpenTelemetry spans unless that is switched off
    // (AGENTMETRICS_OTEL=0) or its packages are missing; then the built-in sender is used.
    if (!keep && otelEnabled()) {
      try {
        this._otel = new Otel({
          baseUrl: this._client.url,
          apiKey,
          agentOf: currentAgentId,
          sdkVersion: VERSION,
          sampleRate: this._sampleRate,
          compress: options.compress ?? false,
        });
        this._hookExit();
      } catch (err) {
        logWarn(
          `agentmetrics: OpenTelemetry could not start (${err instanceof Error ? err.message : err}); using the built-in sender`
        );
      }
    }
    if (this._otel === null) this._batcher = new BatchSender(this._client);
  }

  // Spans wait for a timer before they are sent, so a program that simply ends would lose the last
  // ones.
  private _hookExit(): void {
    if (this._exitHooked) return;
    this._exitHooked = true;
    process.on("beforeExit", () => void this._otel?.flush());
  }

  // A program that never calls configure() still reports when the environment or the file holds a
  // key. It is tried once.
  get isConfigured(): boolean {
    if (this._client === null && !this._autoTried) {
      this._autoTried = true;
      if (resolveConnection().apiKey) this.configure();
    }
    return this._client !== null;
  }

  instrument(targets: InstrumentTargets = {}): void {
    if (this._instrumented) return;
    this._instrumented = true;
    // A program that never called configure() may still be configured by its environment.
    void this.isConfigured;
    // Exactly one path watches a library, or its calls would be counted twice: OpenTelemetry when
    // its package is installed, the older patch when it is not.
    if (!this._watch("openai", targets.openai)) this._patchOpenAI(targets.openai);
    if (!this._watch("anthropic", targets.anthropic)) this._patchAnthropic(targets.anthropic);
    this._watch("langchain", targets.langchain);
  }

  private _watch(library: Library, given: unknown): boolean {
    if (this._otel === null) return false;
    try {
      return this._otel.instrument(library, given);
    } catch (err) {
      logWarn(
        `agentmetrics: OpenTelemetry could not watch ${library} (${err instanceof Error ? err.message : err}); trying the built-in patch`
      );
      return false;
    }
  }

  // One model call, from an older patch. With OpenTelemetry it is a span under the run.
  private _usage(
    ctx: RunContext | undefined,
    model: string | undefined,
    input: number,
    output: number,
    cacheRead = 0,
    cacheWrite = 0
  ): void {
    if (this._otel !== null) {
      this._otel.modelCall(model, input, output, cacheRead, cacheWrite);
      return;
    }
    if (!ctx) return;
    ctx.inputTokens += input;
    ctx.outputTokens += output;
    ctx.cacheReadTokens += cacheRead;
    ctx.cacheWriteTokens += cacheWrite;
    ctx.llmCalls += 1;
    if (!ctx.model && model) ctx.model = model;
  }

  // The SDKs hang their resources (chat.completions, messages) on each client instance, not on
  // the class prototype, so the class to patch is found through a throwaway instance.
  private _patchOpenAI(given?: unknown): void {
    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const self = this;
    try {
      const Cls = clientClass(given, "openai", "OpenAI");
      if (!Cls) return;
      const resource = new Cls({ apiKey: "agentmetrics-probe" })["chat"]?.["completions"];
      if (!resource) return;
      const proto = Object.getPrototypeOf(resource) as Record<string, unknown>;
      const orig = proto["create"] as ((...a: unknown[]) => Promise<unknown>) | undefined;
      if (!orig) return;
      proto["create"] = async function (this: unknown, ...args: unknown[]) {
        const req = args[0] as { model?: string; stream?: boolean } | undefined;
        const ctx = _getCtx();
        const result = await orig.apply(this, args);
        if (req?.stream) {
          // OpenAI sends usage on the last chunk only when the request sets
          // stream_options: { include_usage: true }.
          let usage: OpenAIChunk["usage"];
          observeStream<OpenAIChunk>(
            result,
            (chunk) => {
              if (chunk.usage) usage = chunk.usage;
            },
            () => {
              self._usage(ctx, req.model, usage?.prompt_tokens ?? 0, usage?.completion_tokens ?? 0);
            }
          );
          return result;
        }
        const res = result as { usage?: { prompt_tokens?: number; completion_tokens?: number } };
        self._usage(
          ctx,
          req?.model,
          res.usage?.prompt_tokens ?? 0,
          res.usage?.completion_tokens ?? 0
        );
        return result;
      };
    } catch {
      /* openai not installed */
    }
  }

  private _patchAnthropic(given?: unknown): void {
    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const self = this;
    try {
      const Cls = clientClass(given, "@anthropic-ai/sdk", "Anthropic");
      if (!Cls) return;
      const resource = new Cls({ apiKey: "agentmetrics-probe" })["messages"];
      if (!resource) return;
      const proto = Object.getPrototypeOf(resource) as Record<string, unknown>;
      const orig = proto["create"] as ((...a: unknown[]) => Promise<unknown>) | undefined;
      if (!orig) return;
      proto["create"] = async function (this: unknown, ...args: unknown[]) {
        const req = args[0] as { model?: string; stream?: boolean } | undefined;
        const ctx = _getCtx();
        const result = await orig.apply(this, args);
        if (req?.stream) {
          // The input count arrives with message_start; the output count grows through
          // message_delta, so the last one is the total.
          const seen: AnthropicUsage = {};
          observeStream<AnthropicEvent>(
            result,
            (event) => {
              if (event.type === "message_start") Object.assign(seen, event.message?.usage);
              if (event.type === "message_delta" && event.usage?.output_tokens != null) {
                seen.output_tokens = event.usage.output_tokens;
              }
            },
            () => {
              self._usage(
                ctx,
                req.model,
                seen.input_tokens ?? 0,
                seen.output_tokens ?? 0,
                seen.cache_read_input_tokens ?? 0,
                seen.cache_creation_input_tokens ?? 0
              );
            }
          );
          return result;
        }
        const res = result as { usage?: AnthropicUsage };
        self._usage(
          ctx,
          req?.model,
          res.usage?.input_tokens ?? 0,
          res.usage?.output_tokens ?? 0,
          res.usage?.cache_read_input_tokens ?? 0,
          res.usage?.cache_creation_input_tokens ?? 0
        );
        return result;
      };
    } catch {
      /* @anthropic-ai/sdk not installed */
    }
  }

  score(name: string, value: number): void {
    const ctx = _getCtx();
    if (!ctx) {
      logWarn(`agentmetrics: score() called outside a tracked function; score "${name}" ignored`);
      return;
    }
    ctx.scores[name] = value;
  }

  async step<T>(
    name: string,
    fn: () => T | Promise<T>,
    options?: { stepType?: string; metadata?: Record<string, unknown> }
  ): Promise<T> {
    const ctx = _getCtx();
    if (this._otel !== null && ctx) {
      const attributes = {
        "agentmetrics.step_type": options?.stepType ?? "custom",
        ...metadataAttributes(options?.metadata),
      };
      return this._otel.span(name, attributes, () => fn());
    }
    const start = performance.now();
    let status: "success" | "failed" = "success";
    try {
      return await fn();
    } catch (err) {
      status = "failed";
      throw err;
    } finally {
      if (ctx) {
        const durationMs = performance.now() - start;
        ctx.steps.push({
          name,
          stepType: options?.stepType,
          startedAtMs: Date.now() - durationMs,
          durationMs,
          status,
          metadata: options?.metadata,
        });
      }
    }
  }

  async tool<T>(
    name: string,
    fn: () => T | Promise<T>,
    options?: { metadata?: Record<string, unknown> }
  ): Promise<T> {
    const ctx = _getCtx();
    if (this._otel !== null && ctx) {
      const attributes = {
        "openinference.span.kind": "TOOL",
        "tool.name": name,
        ...metadataAttributes(options?.metadata),
      };
      return this._otel.span(name, attributes, () => fn());
    }
    const start = performance.now();
    let status: "success" | "failed" = "success";
    try {
      return await fn();
    } catch (err) {
      status = "failed";
      throw err;
    } finally {
      if (ctx) {
        const durationMs = performance.now() - start;
        ctx.tools.push({
          name,
          startedAtMs: Date.now() - durationMs,
          durationMs,
          status,
          metadata: options?.metadata,
        });
      }
    }
  }

  track<T extends (...args: unknown[]) => unknown>(
    agentIdOrOptions: string | TrackOptions,
    fn: T
  ): (...args: Parameters<T>) => Promise<Awaited<ReturnType<T>>> {
    const opts: TrackOptions =
      typeof agentIdOrOptions === "string" ? { agentId: agentIdOrOptions } : agentIdOrOptions;
    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const self = this;
    return async function (...args: Parameters<T>): Promise<Awaited<ReturnType<T>>> {
      if (!self.isConfigured) {
        logWarn(
          `agentmetrics: configure() was not called before tracking agent "${opts.agentId}". Call agentmetrics.configure() at startup.`
        );
        return (await fn(...args)) as Awaited<ReturnType<T>>;
      }
      // With OpenTelemetry the provider samples the run, so the model calls inside it follow.
      if (self._otel === null && Math.random() > (opts.sampleRate ?? self._sampleRate)) {
        return (await fn(...args)) as Awaited<ReturnType<T>>;
      }
      const parentCtx = _getCtx();
      if (self._otel !== null) {
        return (await self._trackOtel(opts, () => fn(...args))) as Awaited<ReturnType<T>>;
      }
      const ctx: RunContext = {
        traceId: _randomUUID(),
        agentId: opts.agentId,
        steps: [],
        tools: [],
        inputTokens: 0,
        outputTokens: 0,
        cacheReadTokens: 0,
        cacheWriteTokens: 0,
        llmCalls: 0,
        scores: {},
        model: undefined,
      };
      const start = performance.now();
      let status: "success" | "failed" = "success";
      let errorMsg: string | null = null;
      try {
        return (await _runInCtx(ctx, () => fn(...args))) as Awaited<ReturnType<T>>;
      } catch (err) {
        status = "failed";
        errorMsg = err instanceof Error ? err.message : String(err);
        throw err;
      } finally {
        const durationMs = _roundMs(performance.now() - start);
        const toolNames = [...new Set(ctx.tools.map((t) => t.name))];
        const toolErrors = ctx.tools.filter((t) => t.status === "failed").length;
        const est = estimateCost(
          ctx.model,
          ctx.inputTokens,
          ctx.outputTokens,
          ctx.cacheReadTokens,
          ctx.cacheWriteTokens
        );
        const event: AgentEndEvent = {
          event_id: _randomUUID(),
          trace_id: ctx.traceId,
          agent_id: ctx.agentId,
          platform: "javascript",
          event_name: "agent_end",
          ts: Date.now(),
          redaction_policy_version: "v1-strict",
          status,
          duration_ms: durationMs,
          input_tokens: ctx.inputTokens,
          output_tokens: ctx.outputTokens,
          tool_calls: ctx.tools.length,
          tool_errors: toolErrors,
          tool_names: toolNames,
          ...(errorMsg ? { error: errorMsg } : {}),
          ...(ctx.steps.length ? { step_count: ctx.steps.length } : {}),
          ...(parentCtx ? { parent_trace_id: parentCtx.traceId } : {}),
          ...(ctx.model ? { model: ctx.model } : {}),
          ...(ctx.cacheReadTokens ? { cache_read_tokens: ctx.cacheReadTokens } : {}),
          ...(ctx.cacheWriteTokens ? { cache_write_tokens: ctx.cacheWriteTokens } : {}),
          ...(ctx.llmCalls ? { llm_calls: ctx.llmCalls } : {}),
          ...(est != null ? { estimated_cost_usd: est } : {}),
        };
        const meta: Record<string, unknown> = { ...(opts.metadata ?? {}) };
        if (ctx.steps.length) {
          meta["steps"] = ctx.steps.map((s) => ({
            name: s.name,
            ...(s.stepType && { step_type: s.stepType }),
            duration_ms: _roundMs(s.durationMs),
            status: s.status,
            ...(s.metadata && { metadata: s.metadata }),
          }));
        }
        if (ctx.tools.length) {
          meta["tool_calls_detail"] = ctx.tools.map((t) => ({
            name: t.name,
            duration_ms: _roundMs(t.durationMs),
            status: t.status,
            ...(t.metadata && { metadata: t.metadata }),
          }));
        }
        if (Object.keys(ctx.scores).length) meta["scores"] = ctx.scores;
        if (Object.keys(meta).length) event.metadata = meta;
        self._enqueue(event as unknown as Record<string, unknown>);
        // Each step and tool call is also a step of the run in the trace view. Only the run event
        // carries totals, so these add nothing to counts or cost.
        ctx.steps.forEach((s, i) => self._enqueue(stepEvent(ctx, "step", i, s)));
        ctx.tools.forEach((t, i) => self._enqueue(stepEvent(ctx, "execute_tool", i, t)));
      }
    };
  }

  // The run is the root span, and everything inside it (steps, tools, model calls) nests under it.
  // Scores ride on the root span.
  private async _trackOtel(opts: TrackOptions, run: () => unknown): Promise<unknown> {
    const otel = this._otel as Otel;
    const ctx: RunContext = {
      traceId: _randomUUID(),
      agentId: opts.agentId,
      steps: [],
      tools: [],
      inputTokens: 0,
      outputTokens: 0,
      cacheReadTokens: 0,
      cacheWriteTokens: 0,
      llmCalls: 0,
      scores: {},
      model: undefined,
    };
    const attributes: Record<string, string | number | boolean> = {
      "agentmetrics.agent_id": opts.agentId,
      "openinference.span.kind": "AGENT",
      "agentmetrics.sdk_version": VERSION,
    };
    Object.assign(attributes, metadataAttributes(opts.metadata));
    // The provider samples the run, so the model calls inside it follow the same decision.
    if (opts.sampleRate !== undefined) attributes["agentmetrics.sample_rate"] = opts.sampleRate;
    return otel.span(opts.agentId, attributes, async (span) => {
      try {
        return await _runInCtx(ctx, run);
      } finally {
        for (const [name, value] of Object.entries(ctx.scores)) {
          span.setAttribute(`agentmetrics.score.${name}`, value);
        }
      }
    });
  }

  // Returns the current trace ID from inside a tracked function.
  get traceId(): string | undefined {
    if (this._otel !== null) return _getCtx() ? this._otel.currentTraceId() : undefined;
    return _getCtx()?.traceId;
  }

  private _enqueue(event: Record<string, unknown>): void {
    if (this._batcher) this._batcher.enqueue(event);
  }

  // Report that `agentId` is alive every `intervalMs` (default 60 s), so an agent that is quiet
  // but healthy is not mistaken for a dead one. A clean exit sends "stopped", which is not an
  // outage; a crash or kill sends nothing, which is how the server notices. On SIGTERM or
  // SIGINT call `stopHeartbeat()` from your own shutdown handler.
  heartbeat(agentId: string, options: { intervalMs?: number } = {}): void {
    const client = this._client;
    if (client === null) {
      logWarn("agentmetrics: call configure() before heartbeat()");
      return;
    }
    const intervalMs = options.intervalMs ?? 60_000;
    if (intervalMs < 5_000)
      throw new Error("agentmetrics: heartbeat interval must be at least 5 seconds");
    if (this._heartbeats.has(agentId)) return;
    void client.sendHeartbeat(agentId, "running");
    // unref: a heartbeat alone must not keep a finished program alive.
    const timer = setInterval(() => void client.sendHeartbeat(agentId, "running"), intervalMs);
    timer.unref();
    this._heartbeats.set(agentId, timer);
    if (!this._heartbeatExitHooked) {
      this._heartbeatExitHooked = true;
      process.once("beforeExit", () => void this.stopHeartbeat());
    }
  }

  // Stop the heartbeat for one agent (or all) and tell the server it stopped on purpose.
  async stopHeartbeat(agentId?: string): Promise<void> {
    const ids = agentId === undefined ? [...this._heartbeats.keys()] : [agentId];
    for (const id of ids) {
      const timer = this._heartbeats.get(id);
      if (timer === undefined) continue;
      clearInterval(timer);
      this._heartbeats.delete(id);
      if (this._client !== null) await this._client.sendHeartbeat(id, "stopped");
    }
  }

  // Flush all buffered events. Call before process.exit().
  async flush(): Promise<void> {
    if (this._otel !== null) await this._otel.flush();
    if (this._batcher) await this._batcher.drain();
  }
}

// Module-level singleton.
export const agentmetrics = new AgentMetrics();
