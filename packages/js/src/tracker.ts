import { resolveConnection } from "./connection";
import { HttpClient } from "./http-client";
import { logWarn } from "./log";
import type { AgentEndEvent } from "@agentmetrics/core";
import { estimateCost } from "@agentmetrics/core";


export interface AgentMetricsOptions {
  apiKey?: string;
  baseUrl?: string;
  /** Sample rate 0.0-1.0. Default 1.0 (all runs tracked). */
  sampleRate?: number;
  /** Gzip-compress payloads >1 KB before sending. Default false. */
  compress?: boolean;
  /** Allow plain HTTP to a host outside the local network. Default false. */
  allowInsecure?: boolean;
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
} catch {
}

const _stack: RunContext[] = [];

function _getCtx(): RunContext | undefined {
  return _als ? _als.getStore() : _stack.at(-1);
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

type ClientClass = new (options: { apiKey: string }) => Record<string, Record<string, unknown> | undefined>;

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
export function observeStream<T>(stream: unknown, onChunk: (chunk: T) => void, onEnd: () => void): void {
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
  data: StepData | ToolData,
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

export class AgentMetrics {
  private _client: HttpClient | null = null;
  private _batcher: BatchSender | null = null;
  private _sampleRate = 1.0;
  private _instrumented = false;
  private _heartbeats = new Map<string, ReturnType<typeof setInterval>>();
  private _heartbeatExitHooked = false;
  private _autoTried = false;

  /**
   * Call once at startup.
   * @example
   * agentmetrics.configure({ apiKey: "am_your_key" });
   * agentmetrics.instrument(); // optional: auto-capture OpenAI / Anthropic tokens
   */
  configure(options: AgentMetricsOptions = {}): void {
    if (this._client !== null) {
      logWarn("agentmetrics: configure() called more than once; overwriting previous configuration");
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
    this._batcher = new BatchSender(this._client);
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

  instrument(): void {
    if (this._instrumented) return;
    this._instrumented = true;
    this._patchOpenAI();
    this._patchAnthropic();
  }

  // The SDKs hang their resources (chat.completions, messages) on each client instance, not on
  // the class prototype, so the class to patch is found through a throwaway instance.
  private _patchOpenAI(): void {
    try {
      // eslint-disable-next-line @typescript-eslint/no-require-imports -- optional peer dependency, patched only when it is installed
      const mod = require("openai") as { OpenAI?: ClientClass; default?: ClientClass };
      const Cls = mod.OpenAI ?? mod.default;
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
            (chunk) => { if (chunk.usage) usage = chunk.usage; },
            () => {
              if (!ctx) return;
              ctx.inputTokens += usage?.prompt_tokens ?? 0;
              ctx.outputTokens += usage?.completion_tokens ?? 0;
              ctx.llmCalls += 1;
              if (!ctx.model && req.model) ctx.model = req.model;
            },
          );
          return result;
        }
        if (ctx) {
          const res = result as { usage?: { prompt_tokens?: number; completion_tokens?: number } };
          ctx.inputTokens += res.usage?.prompt_tokens ?? 0;
          ctx.outputTokens += res.usage?.completion_tokens ?? 0;
          ctx.llmCalls += 1;
          if (!ctx.model && req?.model) ctx.model = req.model;
        }
        return result;
      };
    } catch { /* openai not installed */ }
  }

  private _patchAnthropic(): void {
    try {
      // eslint-disable-next-line @typescript-eslint/no-require-imports -- optional peer dependency, patched only when it is installed
      const mod = require("@anthropic-ai/sdk") as { Anthropic?: ClientClass; default?: ClientClass };
      const Cls = mod.Anthropic ?? mod.default;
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
              if (!ctx) return;
              ctx.inputTokens += seen.input_tokens ?? 0;
              ctx.outputTokens += seen.output_tokens ?? 0;
              ctx.cacheReadTokens += seen.cache_read_input_tokens ?? 0;
              ctx.cacheWriteTokens += seen.cache_creation_input_tokens ?? 0;
              ctx.llmCalls += 1;
              if (!ctx.model && req.model) ctx.model = req.model;
            },
          );
          return result;
        }
        if (ctx) {
          const res = result as { usage?: AnthropicUsage };
          ctx.inputTokens += res.usage?.input_tokens ?? 0;
          ctx.outputTokens += res.usage?.output_tokens ?? 0;
          ctx.cacheReadTokens += res.usage?.cache_read_input_tokens ?? 0;
          ctx.cacheWriteTokens += res.usage?.cache_creation_input_tokens ?? 0;
          ctx.llmCalls += 1;
          if (!ctx.model && req?.model) ctx.model = req.model;
        }
        return result;
      };
    } catch { /* @anthropic-ai/sdk not installed */ }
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
    const start = performance.now();
    const ctx = _getCtx();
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
    const start = performance.now();
    const ctx = _getCtx();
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
      typeof agentIdOrOptions === "string"
        ? { agentId: agentIdOrOptions }
        : agentIdOrOptions;
    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const self = this;
    return async function (...args: Parameters<T>): Promise<Awaited<ReturnType<T>>> {
      if (!self.isConfigured) {
        logWarn(`agentmetrics: configure() was not called before tracking agent "${opts.agentId}". Call agentmetrics.configure() at startup.`);
        return (await fn(...args)) as Awaited<ReturnType<T>>;
      }
      const effectiveRate = opts.sampleRate ?? self._sampleRate;
      if (Math.random() > effectiveRate) {
        return (await fn(...args)) as Awaited<ReturnType<T>>;
      }
      const parentCtx = _getCtx();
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
          ctx.cacheWriteTokens,
        );
        const event: AgentEndEvent = {
          event_id:                 _randomUUID(),
          trace_id:                 ctx.traceId,
          agent_id:                 ctx.agentId,
          platform:                 "javascript",
          event_name:               "agent_end",
          ts:                       Date.now(),
          redaction_policy_version: "v1-strict",
          status,
          duration_ms:  durationMs,
          input_tokens:  ctx.inputTokens,
          output_tokens: ctx.outputTokens,
          tool_calls:   ctx.tools.length,
          tool_errors:  toolErrors,
          tool_names:   toolNames,
          ...(errorMsg         ? { error:              errorMsg             } : {}),
          ...(ctx.steps.length ? { step_count:         ctx.steps.length     } : {}),
          ...(parentCtx        ? { parent_trace_id:    parentCtx.traceId    } : {}),
          ...(ctx.model        ? { model:              ctx.model            } : {}),
          ...(ctx.cacheReadTokens  ? { cache_read_tokens:  ctx.cacheReadTokens  } : {}),
          ...(ctx.cacheWriteTokens ? { cache_write_tokens: ctx.cacheWriteTokens } : {}),
          ...(ctx.llmCalls     ? { llm_calls:          ctx.llmCalls         } : {}),
          ...(est != null      ? { estimated_cost_usd: est                  } : {}),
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

  /** Returns the current trace ID from inside a tracked function. */
  get traceId(): string | undefined {
    return _getCtx()?.traceId;
  }

  private _enqueue(event: Record<string, unknown>): void {
    if (this._batcher) this._batcher.enqueue(event);
  }

  /**
   * Report that `agentId` is alive every `intervalMs` (default 60 s), so an agent that is quiet
   * but healthy is not mistaken for a dead one. A clean exit sends "stopped", which is not an
   * outage; a crash or kill sends nothing, which is how the server notices. On SIGTERM or
   * SIGINT call `stopHeartbeat()` from your own shutdown handler.
   */
  heartbeat(agentId: string, options: { intervalMs?: number } = {}): void {
    const client = this._client;
    if (client === null) {
      logWarn("agentmetrics: call configure() before heartbeat()");
      return;
    }
    const intervalMs = options.intervalMs ?? 60_000;
    if (intervalMs < 5_000) throw new Error("agentmetrics: heartbeat interval must be at least 5 seconds");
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

  /** Stop the heartbeat for one agent (or all) and tell the server it stopped on purpose. */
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

  /** Flush all buffered events. Call before process.exit(). */
  async flush(): Promise<void> {
    if (this._batcher) await this._batcher.drain();
  }
}

/** Module-level singleton. */
export const agentmetrics = new AgentMetrics();
