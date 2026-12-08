// Replays hook events in the order and shape a live OpenClaw Gateway (2026.11.3) produces them:
//   llm_input -> model_call_started/ended -> after_tool_call -> model call again -> agent_end -> llm_output
// `llm_output` arrives once per run, after `agent_end`, with the usage for the whole run.

import assert from "node:assert/strict";
import { test } from "node:test";
import { Collector, HOOKS } from "../collector.js";
import { loadConfig } from "../config.js";

const RUN = "run-1";
const SESSION = "agent:main:main";

function setup(overrides = {}) {
  const events = [];
  const clock = { now: 1_700_000_000_000 };
  const timers = [];
  const cfg = { ...loadConfig({ apiKey: "am_test_key_1234567890" }, {}), ...overrides };
  const hooks = new Collector(
    cfg,
    { emit: (e) => events.push(e) },
    () => clock.now,
    (fn) => timers.push(fn)
  ).handlers();
  const byName = (name) => events.filter((e) => e.event_name === name);
  // Run the "wait for the tokens" timers, as if the grace period had passed.
  const fire = () => timers.splice(0).forEach((fn) => fn());
  return { events, clock, hooks, byName, fire };
}

const ctx = (extra = {}) => ({
  runId: RUN,
  sessionKey: SESSION,
  agentId: "main",
  channel: "telegram",
  ...extra,
});
const USAGE = { input: 1000, output: 200, cacheRead: 500, cacheWrite: 100, total: 1800 };

function input(h, runId = RUN, context = ctx(), extra = {}) {
  h.llm_input(
    {
      runId,
      sessionId: "s1",
      provider: "anthropic",
      model: "claude-sonnet-4-5",
      prompt: "hello",
      historyMessages: [],
      imagesCount: 0,
      ...extra,
    },
    context
  );
}

function modelCall(
  h,
  clock,
  {
    callId = "c1",
    durationMs = 2500,
    outcome = "completed",
    runId = RUN,
    context = ctx(),
    extra = {},
  } = {}
) {
  h.model_call_started(
    { runId, callId, provider: "anthropic", model: "claude-sonnet-4-5" },
    context
  );
  clock.now += durationMs;
  h.model_call_ended(
    {
      runId,
      callId,
      provider: "anthropic",
      model: "claude-sonnet-4-5",
      durationMs,
      outcome,
      timeToFirstByteMs: 600,
      api: "messages",
      transport: "sse",
      ...extra,
    },
    context
  );
}

function output(h, runId = RUN, context = ctx(), usage = USAGE, extra = {}) {
  h.llm_output(
    {
      runId,
      sessionId: "s1",
      provider: "anthropic",
      model: "claude-sonnet-4-5",
      assistantTexts: ["hi there"],
      usage,
      lastAssistant: { stopReason: "stop", usage: { reasoningTokens: 7 } },
      ...extra,
    },
    context
  );
}

test("a plain run: one model step, and the run carries the tokens that arrive after agent_end", () => {
  const { events, clock, hooks, byName } = setup();
  input(hooks);
  modelCall(hooks, clock);
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 3000 }, ctx());
  assert.equal(byName("agent_end").length, 0, "waits for llm_output, which carries the tokens");
  output(hooks);

  assert.equal(events.length, 2);
  const [chat] = byName("chat");
  const [run] = byName("agent_end");
  assert.equal(chat.kind, "span");
  assert.equal(chat.trace_id, RUN);
  assert.equal(chat.parent_span_id, run.span_id);
  assert.equal(chat.duration_ms, 2500);
  assert.equal(chat.metadata.first_chunk_ms, 600);
  assert.equal(chat.input_tokens, undefined, "OpenClaw gives no per-call tokens");

  assert.equal(run.kind, "run");
  assert.equal(run.status, "success");
  assert.equal(run.agent_id, "main");
  assert.equal(run.platform, "openclaw");
  assert.equal(run.duration_ms, 3000);
  assert.equal(run.input_tokens, 1000);
  assert.equal(run.output_tokens, 200);
  assert.equal(run.cache_read_tokens, 500);
  assert.equal(run.cache_write_tokens, 100);
  assert.equal(run.model, "claude-sonnet-4-5");
  assert.equal(run.llm_calls, 1);
  assert.equal(run.step_count, 1);
  assert.equal(run.metadata.finish_reason, "stop");
  assert.equal(run.metadata.reasoning_tokens, 7);
  assert.equal(run.parent_span_id, undefined);
  assert.equal(run.metadata.input, undefined, "content is off by default");
  assert.notEqual(chat.event_id, run.event_id);
});

test("tokens that arrive before agent_end finish the run at once", () => {
  const { clock, hooks, byName } = setup();
  input(hooks);
  modelCall(hooks, clock);
  output(hooks);
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 10 }, ctx());
  assert.equal(byName("agent_end").length, 1);
});

test("a tool turn: two model calls, one tool, one set of run totals", () => {
  const { clock, hooks, byName } = setup();
  input(hooks);
  modelCall(hooks, clock, { callId: "c1" });
  hooks.after_tool_call(
    {
      toolName: "exec",
      params: { cmd: "ls" },
      runId: RUN,
      toolCallId: "t1",
      result: "a b",
      durationMs: 800,
    },
    ctx({ toolName: "exec" })
  );
  hooks.after_tool_call(
    {
      toolName: "exec",
      params: {},
      runId: RUN,
      toolCallId: "t2",
      error: "permission denied",
      durationMs: 5,
    },
    ctx({ toolName: "exec" })
  );
  modelCall(hooks, clock, { callId: "c2" });
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 9000 }, ctx());
  output(hooks);

  const chats = byName("chat");
  assert.equal(chats.length, 2);
  const [ok, bad] = byName("execute_tool");
  assert.equal(ok.status, "success");
  assert.equal(ok.duration_ms, 800);
  assert.deepEqual(ok.tool_names, ["exec"]);
  assert.equal(ok.metadata.tool_call_id, "t1");
  assert.equal(bad.status, "failed");
  assert.equal(bad.error, "permission denied");

  const run = byName("agent_end")[0];
  assert.equal(run.llm_calls, 2);
  assert.equal(run.tool_calls, 2);
  assert.equal(run.tool_errors, 1);
  assert.equal(run.step_count, 4);
  assert.equal(run.input_tokens, 1000, "usage is counted once, not once per model call");
  assert.equal(new Set([...chats, ok, bad].map((e) => e.span_id)).size, 4);
});

test("the configured agent id wins over the OpenClaw agent id", () => {
  const { events, hooks } = setup({ agentId: "ops-bot" });
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 10 }, ctx());
  assert.equal(events[0].agent_id, "ops-bot");
});

test("without conversation access there is no llm_output, so the run does not wait", () => {
  const { clock, hooks, byName } = setup();
  modelCall(hooks, clock);
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 10 }, ctx());
  const run = byName("agent_end")[0];
  assert.ok(run, "closed at once");
  assert.equal(run.input_tokens, undefined);
  assert.equal(run.llm_calls, 1);
});

test("a run whose tokens never arrive is closed after the grace period, without them", () => {
  const { clock, hooks, byName, fire } = setup();
  input(hooks);
  modelCall(hooks, clock);
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 400 }, ctx());
  assert.equal(byName("agent_end").length, 0);
  fire();
  assert.equal(byName("agent_end").length, 1);
  assert.equal(byName("agent_end")[0].input_tokens, undefined);
  output(hooks);
  assert.equal(byName("agent_end").length, 1, "a late llm_output does not bring the run back");
});

test("a failed model call is a failed step and the run still succeeds if another call worked", () => {
  const { clock, hooks, byName } = setup();
  modelCall(hooks, clock, {
    callId: "bad",
    outcome: "error",
    extra: { errorCategory: "rate_limit", failureKind: "timeout" },
  });
  modelCall(hooks, clock, { callId: "good" });
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 6000 }, ctx());
  const [failed, ok] = byName("chat");
  assert.equal(failed.status, "failed");
  assert.match(failed.error, /rate_limit \/ timeout calling anthropic\/claude-sonnet-4-5/);
  assert.equal(ok.status, "success");
  assert.equal(byName("agent_end")[0].status, "success");
});

test("a run where every model call failed is a failed run even if OpenClaw calls it a success", () => {
  const { clock, hooks, byName } = setup();
  modelCall(hooks, clock, {
    callId: "bad",
    outcome: "error",
    extra: { errorCategory: "model_not_found" },
  });
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 5000 }, ctx());
  const run = byName("agent_end")[0];
  assert.equal(run.status, "failed");
  assert.match(run.error, /model_not_found calling anthropic\/claude-sonnet-4-5/);
});

test("a failed run carries its error, scrubbed", () => {
  const { hooks, byName } = setup();
  hooks.agent_end(
    {
      runId: RUN,
      messages: [],
      success: false,
      error: "boom with key sk-abcdefghijklmnopqrstuv",
      durationMs: 50,
    },
    ctx()
  );
  const run = byName("agent_end")[0];
  assert.equal(run.status, "failed");
  assert.match(run.error, /boom/);
  assert.ok(!run.error.includes("sk-abcdefghij"));
});

test("billed cost from OpenClaw is passed on", () => {
  const { clock, hooks, byName } = setup();
  input(hooks);
  modelCall(hooks, clock);
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 10 }, ctx());
  output(hooks, RUN, ctx(), {
    input: 5,
    output: 6,
    cost: { total: 0.0042, totalOrigin: "provider-billed" },
  });
  assert.equal(byName("agent_end")[0].cost_usd, 0.0042);
});

test("a subagent nests under the run and its usage rolls up into it", () => {
  const { clock, hooks, byName, events } = setup();
  const CHILD = "agent:helper:subagent:1";
  input(hooks);
  modelCall(hooks, clock);
  hooks.subagent_spawned(
    {
      childSessionKey: CHILD,
      agentId: "helper",
      label: "researcher",
      mode: "run",
      runId: "child-run",
      threadRequested: false,
    },
    { requesterSessionKey: SESSION, childSessionKey: CHILD, runId: "child-run" }
  );

  const kid = { runId: "child-run", sessionKey: CHILD, agentId: "helper" };
  input(hooks, "child-run", kid);
  modelCall(hooks, clock, { callId: "cc", durationMs: 700, runId: "child-run", context: kid });
  hooks.after_tool_call(
    { toolName: "grep", params: {}, runId: "child-run", toolCallId: "ct", durationMs: 20 },
    kid
  );
  hooks.agent_end({ runId: "child-run", messages: [], success: true, durationMs: 900 }, kid);
  output(hooks, "child-run", kid, { input: 300, output: 30 });

  clock.now += 1000;
  hooks.subagent_ended(
    {
      targetSessionKey: CHILD,
      targetKind: "subagent",
      reason: "completed",
      outcome: "ok",
      runId: "child-run",
      endedAt: clock.now,
    },
    { requesterSessionKey: SESSION, childSessionKey: CHILD }
  );
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 5000 }, ctx());
  output(hooks);

  assert.equal(byName("agent_end").length, 1, "the subagent's own run is not a second run");
  const run = byName("agent_end")[0];
  const sub = byName("invoke_agent")[0];
  assert.equal(sub.trace_id, RUN);
  assert.equal(sub.parent_span_id, run.span_id);
  assert.equal(sub.status, "success");
  assert.equal(sub.metadata.child_role, "researcher");
  const childSteps = events.filter((e) => e.parent_span_id === sub.span_id);
  assert.deepEqual(childSteps.map((e) => e.event_name).sort(), ["chat", "execute_tool"]);
  assert.ok(childSteps.every((e) => e.trace_id === RUN));
  assert.equal(run.llm_calls, 2);
  assert.equal(run.tool_calls, 1);
  assert.equal(run.subagents_spawned, 1);
  assert.equal(run.input_tokens, 1300);
});

test("subagent outcomes map to statuses", () => {
  for (const [outcome, status] of [
    ["error", "failed"],
    ["timeout", "timeout"],
    ["killed", "cancelled"],
  ]) {
    const { hooks, byName } = setup();
    hooks.model_call_started({ runId: RUN, callId: "x", provider: "p", model: "m" }, ctx());
    hooks.subagent_spawned(
      { childSessionKey: "k", agentId: "a", mode: "run", runId: "r2", threadRequested: false },
      { requesterSessionKey: SESSION }
    );
    hooks.subagent_ended(
      { targetSessionKey: "k", targetKind: "subagent", reason: "r", outcome, error: "bad" },
      {}
    );
    assert.equal(byName("invoke_agent")[0].status, status);
  }
});

test("content is sent scrubbed and cut only when enabled", () => {
  const { clock, hooks, byName } = setup({ captureContent: true });
  input(hooks, RUN, ctx(), { prompt: "my key is sk-abcdefghijklmnopqrstuvwx" });
  modelCall(hooks, clock);
  hooks.after_tool_call(
    {
      toolName: "t",
      params: { password: "hunter2hunter2" },
      runId: RUN,
      toolCallId: "c",
      result: "x".repeat(5000),
      durationMs: 1,
    },
    ctx()
  );
  output(hooks);
  hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 10 }, ctx());
  const run = byName("agent_end")[0];
  const tool = byName("execute_tool")[0];
  assert.match(run.metadata.input, /\[REDACTED\]/);
  assert.ok(!run.metadata.input.includes("sk-abcdefghij"));
  assert.equal(run.metadata.output, "hi there");
  assert.ok(!tool.metadata.args.includes("hunter2hunter2"));
  assert.ok(tool.metadata.result.length < 1100);
  assert.equal(run.redaction_policy_version, "v2-content");
});

test("a finished run is not ended twice and replays give the same ids", () => {
  const ids = [];
  for (let i = 0; i < 2; i += 1) {
    const { events, clock, hooks } = setup();
    input(hooks);
    modelCall(hooks, clock);
    output(hooks);
    hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 1 }, ctx());
    hooks.agent_end({ runId: RUN, messages: [], success: true, durationMs: 1 }, ctx());
    ids.push(events.map((e) => e.event_id));
    assert.equal(events.filter((e) => e.kind === "run").length, 1);
  }
  assert.deepEqual(ids[0], ids[1]);
});

test("hooks never throw and always return undefined", () => {
  const { hooks } = setup();
  for (const [name, hook] of Object.entries(hooks)) {
    assert.equal(hook(), undefined, name);
    assert.equal(hook(null, null), undefined, name);
    assert.equal(
      hook({ runId: {}, usage: "x", durationMs: "y", params: 1 }, { sessionKey: 5 }),
      undefined,
      name
    );
  }
});

test("the collector handles exactly the hooks the plugin registers", () => {
  const { hooks } = setup();
  assert.deepEqual(Object.keys(hooks).sort(), [...HOOKS].sort());
});
