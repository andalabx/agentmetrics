// Turns OpenClaw's typed plugin hooks into AgentMetrics traces.
//
// One agent run is one trace. Inside it every model call is a `chat` step, every tool call an
// `execute_tool` step, and a delegated subagent nests under the run that started it. When the run
// ends, one `agent_end` event carries the totals and is the only event the server counts as a run.
//
// What OpenClaw reports, verified against a live Gateway (2026.11.3):
//   - `model_call_ended`: one per model call, with timing and outcome but no tokens.
//   - `after_tool_call`: one per tool call, with duration and error.
//   - `agent_end`: once per run.
//   - `llm_output`: ONCE PER RUN, after `agent_end`, carrying the token usage and billed cost for
//     the whole run (all of its model calls together). It needs conversation access.
// So model-call steps carry timing, the run carries the tokens, and a run waits briefly after
// `agent_end` for its `llm_output`.
//
// Hooks here only observe: every handler returns undefined and never throws, because OpenClaw
// treats some return values as instructions and a telemetry plugin must never change a run.

import { createHash } from "node:crypto";
import { clean } from "./redact.js";

export const SDK_VERSION = "agentmetrics-openclaw/0.4.0";

const STALE_MS = 60 * 60 * 1000;
const MAX_OPEN_RUNS = 500;
// How long a run waits after `agent_end` for the `llm_output` that carries its tokens.
const GRACE_MS = 3000;
const TEXT_LIMIT = 4000;
const TOOL_TEXT_LIMIT = 1000;

const SUBAGENT_STATUS = {
  ok: "success",
  error: "failed",
  timeout: "timeout",
  killed: "cancelled",
  reset: "cancelled",
  deleted: "cancelled",
  unknown: "cancelled",
};

function defaultSchedule(fn, ms) {
  const timer = setTimeout(fn, ms);
  timer.unref?.();
  return timer;
}

const spanId = (...parts) => createHash("sha1").update(parts.join(":")).digest("hex").slice(0, 16);
const eventId = (traceId, span) => createHash("sha1").update(`${traceId}:${span}`).digest("hex").slice(0, 32);
const count = (value) => (Number.isFinite(Number(value)) && Number(value) > 0 ? Math.round(Number(value)) : 0);
const orNull = (value) => (value === undefined || value === "" ? null : value);

/** The hooks this plugin registers. The manifest test keeps this and the docs in step. */
export const HOOKS = [
  "model_call_started",
  "model_call_ended",
  "llm_input",
  "llm_output",
  "after_tool_call",
  "subagent_spawned",
  "subagent_ended",
  "agent_end",
];

export class Collector {
  /**
   * @param {ReturnType<import("./config.js").loadConfig>} cfg
   * @param {{emit(event: object): void, kick?: () => void}} out
   * @param {() => number} [clock] milliseconds since the epoch
   * @param {(fn: () => void, ms: number) => unknown} [schedule] runs `fn` later (replaced in tests)
   */
  constructor(cfg, out, clock = Date.now, schedule = defaultSchedule) {
    this.cfg = cfg;
    this.out = out;
    this.clock = clock;
    this.schedule = schedule;
    this.runs = new Map();
    this.bySession = new Map();
    // child session key -> { parent run, subagent span id, started, role }
    this.children = new Map();
    this.toolCounter = new Map();
    // Runs that already ended, so a late or repeated hook cannot bring one back to life.
    this.finished = new Set();
    this.warned = new Set();
  }

  /** Hook name -> handler, each safe to hand straight to OpenClaw. */
  handlers() {
    const table = {
      model_call_started: (e, c) => this.#run(e, c),
      model_call_ended: (e, c) => this.#modelEnded(e, c),
      llm_input: (e, c) => this.#llmInput(e, c),
      llm_output: (e, c) => this.#llmOutput(e, c),
      after_tool_call: (e, c) => this.#toolEnded(e, c),
      subagent_spawned: (e, c) => this.#subagentSpawned(e, c),
      subagent_ended: (e, c) => this.#subagentEnded(e, c),
      agent_end: (e, c) => this.#agentEnd(e, c),
    };
    return Object.fromEntries(
      Object.entries(table).map(([name, fn]) => [
        name,
        (event, ctx) => {
          try {
            fn(event ?? {}, ctx ?? {});
          } catch (error) {
            if (!this.warned.has(name)) {
              this.warned.add(name);
              console.warn(`[agentmetrics] hook ${name} failed; further failures are not logged:`, error);
            }
          }
          return undefined;
        },
      ]),
    );
  }

  // ── runs ─────────────────────────────────────────────────────────────────────────────────────

  #run(event, ctx, create = true) {
    const sessionKey = String(ctx.sessionKey ?? event.sessionKey ?? "");
    let runId = String(event.runId ?? ctx.runId ?? "");
    if (!runId) runId = this.bySession.get(sessionKey) ?? (sessionKey ? `session:${sessionKey}` : "");
    if (!runId) return null;
    let run = this.runs.get(runId);
    if (!run && this.finished.has(runId)) return null;
    if (!run && create) {
      const child = this.children.get(sessionKey);
      run = {
        runId,
        sessionKey,
        traceId: child ? child.parent.traceId : runId,
        rootSpan: child ? child.span : spanId(runId, "root"),
        rollup: child ? child.parent : null,
        startedAt: this.clock(),
        agentId: String(this.cfg.agentId || ctx.agentId || "openclaw").slice(0, 255),
        provider: "",
        model: "",
        input: 0,
        output: 0,
        cacheRead: 0,
        cacheWrite: 0,
        cost: 0,
        reasoning: 0,
        finishReason: "",
        // `llm_input` firing means conversation access is granted, so `llm_output` will follow.
        expectsUsage: false,
        usageSeen: false,
        ending: null,
        llm: 0,
        okCalls: 0,
        tools: 0,
        toolErrors: 0,
        subagents: 0,
        steps: 0,
        errors: 0,
        lastError: "",
        prompt: "",
        answer: "",
        channel: String(ctx.channel ?? ""),
        done: false,
      };
      this.runs.set(runId, run);
      if (sessionKey) this.bySession.set(sessionKey, runId);
      this.#prune();
    }
    return run ?? null;
  }

  #prune() {
    if (this.runs.size <= MAX_OPEN_RUNS) return;
    const cutoff = this.clock() - STALE_MS;
    for (const [id, run] of this.runs) {
      if (run.startedAt < cutoff) this.#drop(run, id);
    }
  }

  #drop(run, id = run.runId) {
    if (run.done) {
      this.finished.add(id);
      if (this.finished.size > 2000) this.finished.delete(this.finished.values().next().value);
    }
    this.runs.delete(id);
    if (this.bySession.get(run.sessionKey) === id) this.bySession.delete(run.sessionKey);
  }

  /** Apply `fn` to the run and every run it rolls up into (a subagent's usage counts for its parent). */
  #chain(run, fn) {
    for (let r = run; r; r = r.rollup) fn(r);
  }

  #emit(run, { kind, name, span, parent, status, started, ended, durationMs, metadata, ...fields }) {
    const meta = { operation: name, started_at_ms: started, ...metadata };
    const event = {
      trace_id: run.traceId,
      agent_id: run.agentId,
      event_id: eventId(run.traceId, span),
      kind,
      event_name: name,
      span_id: span,
      parent_span_id: parent,
      status,
      platform: "openclaw",
      session_id: run.sessionKey.slice(0, 255) || null,
      run_id: run.runId.slice(0, 255),
      ts: ended,
      duration_ms: durationMs,
      environment: this.cfg.environment || null,
      sdk_version: SDK_VERSION,
      redaction_policy_version: this.cfg.captureContent ? "v2-content" : "v2-strict",
      metadata: Object.fromEntries(Object.entries(meta).filter(([, v]) => v !== null && v !== undefined)),
      ...fields,
    };
    this.out.emit(Object.fromEntries(Object.entries(event).filter(([, v]) => v !== null && v !== undefined)));
  }

  // ── model calls ──────────────────────────────────────────────────────────────────────────────

  #modelEnded(event, ctx) {
    const run = this.#run(event, ctx);
    if (!run) return;
    const provider = String(event.provider ?? "");
    const model = String(event.model ?? "");
    const ended = this.clock();
    const durationMs = Number(event.durationMs) || 0;
    const failed = event.outcome === "error";
    let error = null;
    if (failed) {
      const what = [event.errorCategory, event.failureKind].filter(Boolean).join(" / ") || "error";
      error = clean(`${what} calling ${provider}/${model}`, 200);
      run.errors += 1;
      run.lastError = error;
    } else {
      run.okCalls += 1;
    }
    this.#chain(run, (r) => {
      r.llm += 1;
      r.steps += 1;
      if (model && !failed) {
        r.model = model;
        r.provider = provider;
      }
    });
    this.#emit(run, {
      kind: "span",
      name: "chat",
      span: spanId(run.runId, "chat", String(event.callId || `n${run.llm}`)),
      parent: run.rootSpan,
      status: failed ? "failed" : "success",
      started: ended - durationMs,
      ended,
      durationMs,
      metadata: {
        first_chunk_ms: orNull(event.timeToFirstByteMs),
        api: orNull(event.api),
        transport: orNull(event.transport),
        call_id: orNull(event.callId),
        failure_kind: orNull(event.failureKind),
      },
      model: model || null,
      model_provider: provider || null,
      llm_calls: 1,
      error,
    });
  }

  #llmInput(event, ctx) {
    const run = this.#run(event, ctx);
    if (!run) return;
    run.expectsUsage = true;
    if (event.model) {
      run.model = String(event.model);
      run.provider = String(event.provider ?? "");
    }
    if (this.cfg.captureContent && event.prompt && !run.prompt) run.prompt = clean(event.prompt, TEXT_LIMIT);
  }

  /** Usage and billed cost for the whole run, delivered once, after `agent_end`. */
  #llmOutput(event, ctx) {
    const run = this.#run(event, ctx);
    if (!run) return;
    const usage = event.usage ?? {};
    const provider = String(event.provider ?? "");
    const model = String(event.model ?? "");
    // OpenClaw reports input tokens without the cached part; cache is its own bucket.
    this.#chain(run, (r) => {
      r.input += count(usage.input);
      r.output += count(usage.output);
      r.cacheRead += count(usage.cacheRead);
      r.cacheWrite += count(usage.cacheWrite);
      r.cost += Number(usage.cost?.total) > 0 ? Number(usage.cost.total) : 0;
      r.reasoning += count(event.lastAssistant?.usage?.reasoningTokens);
      if (model) {
        r.model = model;
        r.provider = provider;
      }
    });
    run.usageSeen = true;
    run.finishReason = String(event.lastAssistant?.stopReason ?? run.finishReason);
    if (this.cfg.captureContent && Array.isArray(event.assistantTexts) && event.assistantTexts.length) {
      run.answer = clean(event.assistantTexts.join("\n"), TEXT_LIMIT);
    }
    this.#maybeFinish(run, false);
  }

  // ── tools ────────────────────────────────────────────────────────────────────────────────────

  #toolEnded(event, ctx) {
    const run = this.#run(event, ctx);
    if (!run) return;
    const ended = this.clock();
    const durationMs = Number.isFinite(Number(event.durationMs)) ? Number(event.durationMs) : 0;
    const failed = Boolean(event.error);
    const name = String(event.toolName ?? ctx.toolName ?? "tool");
    const key = String(event.toolCallId ?? ctx.toolCallId ?? "");
    const ordinal = (this.toolCounter.get(run.runId) ?? 0) + 1;
    this.toolCounter.set(run.runId, ordinal);
    const error = failed ? clean(event.error, 500) : null;
    this.#chain(run, (r) => {
      r.tools += 1;
      r.steps += 1;
      if (failed) r.toolErrors += 1;
    });
    if (failed) run.lastError ||= error;
    const content = {};
    if (this.cfg.captureContent) {
      if (event.params !== undefined) content.args = clean(event.params, TOOL_TEXT_LIMIT);
      if (event.result !== undefined) content.result = clean(event.result, TOOL_TEXT_LIMIT);
    }
    this.#emit(run, {
      kind: "span",
      name: "execute_tool",
      span: spanId(run.runId, "tool", key || String(ordinal)),
      parent: run.rootSpan,
      status: failed ? "failed" : "success",
      started: ended - durationMs,
      ended,
      durationMs,
      metadata: { tool_name: name, tool_call_id: orNull(key), ...content },
      tool_names: [name],
      tool_calls: 1,
      tool_errors: failed ? 1 : null,
      error,
    });
  }

  // ── subagents ────────────────────────────────────────────────────────────────────────────────

  #subagentSpawned(event, ctx) {
    const child = String(event.childSessionKey ?? ctx.childSessionKey ?? "");
    const parentSession = String(ctx.requesterSessionKey ?? "");
    if (!child) return;
    const parent = this.runs.get(this.bySession.get(parentSession) ?? "");
    if (!parent) return;
    parent.subagents += 1;
    this.children.set(child, {
      parent,
      span: spanId("subagent", parent.traceId, child),
      startedAt: this.clock(),
      role: String(event.label ?? event.agentId ?? ""),
    });
  }

  #subagentEnded(event, ctx) {
    const child = String(event.targetSessionKey ?? ctx.childSessionKey ?? "");
    const entry = this.children.get(child);
    if (!entry) return;
    this.children.delete(child);
    const ended = Number.isFinite(Number(event.endedAt)) ? Number(event.endedAt) : this.clock();
    this.#emit(entry.parent, {
      kind: "span",
      name: "invoke_agent",
      span: entry.span,
      parent: entry.parent.rootSpan,
      status: SUBAGENT_STATUS[event.outcome ?? "unknown"] ?? "cancelled",
      started: entry.startedAt,
      ended,
      durationMs: Math.max(0, ended - entry.startedAt),
      metadata: { child_role: orNull(entry.role), child_session_id: child, reason: orNull(event.reason) },
      error: event.error ? clean(event.error, 500) : null,
    });
  }

  // ── the run ──────────────────────────────────────────────────────────────────────────────────

  #agentEnd(event, ctx) {
    const run = this.#run(event, ctx);
    if (!run || run.done || run.ending) return;
    run.ending = { event };
    // The tokens arrive in `llm_output`, after this hook: wait for them, but not forever.
    if (run.expectsUsage && !run.usageSeen) this.schedule(() => this.#maybeFinish(run, true), GRACE_MS);
    this.#maybeFinish(run, false);
  }

  #maybeFinish(run, force) {
    if (!run.ending || run.done) return;
    if (!force && run.expectsUsage && !run.usageSeen) return;
    this.#finish(run, run.ending.event);
  }

  #finish(run, event) {
    run.done = true;
    if (run.rollup) {
      // A subagent's run is reported through its subagent span, not as a second run.
      this.#drop(run);
      this.out.kick?.();
      return;
    }
    const now = this.clock();
    const durationMs = Number.isFinite(Number(event.durationMs)) ? Number(event.durationMs) : now - run.startedAt;
    // OpenClaw can report a run as successful when it delivered an error message as the reply, so
    // a run where every model call failed is failed too: it produced no answer.
    const failed = event.success === false || (run.errors > 0 && run.okCalls === 0);
    const error = failed ? clean(event.error || run.lastError || "run failed", 500) : null;
    const content = {};
    if (this.cfg.captureContent) {
      if (run.prompt) content.input = run.prompt;
      if (run.answer) content.output = run.answer;
    }
    this.#emit(run, {
      kind: "run",
      name: "agent_end",
      span: run.rootSpan,
      parent: null,
      status: failed ? "failed" : "success",
      started: now - durationMs,
      ended: now,
      durationMs,
      metadata: {
        channel: orNull(run.channel),
        finish_reason: orNull(run.finishReason),
        reasoning_tokens: run.reasoning || null,
        ...content,
      },
      model: run.model || null,
      model_provider: run.provider || null,
      input_tokens: run.input || null,
      output_tokens: run.output || null,
      cache_read_tokens: run.cacheRead || null,
      cache_write_tokens: run.cacheWrite || null,
      llm_calls: run.llm,
      tool_calls: run.tools,
      tool_errors: run.toolErrors || null,
      subagents_spawned: run.subagents || null,
      step_count: run.steps,
      cost_usd: run.cost || null,
      error,
    });
    this.toolCounter.delete(run.runId);
    this.#drop(run);
    // A run just ended: send now. The process may be a short-lived CLI that exits within seconds.
    this.out.kick?.();
  }
}
