// One representative run, in the order a live OpenClaw produces it: a model call, a tool call, a
// subagent with its own steps, a second model call, then agent_end and the run-level llm_output.
// The collector's output for it is stored in golden-events.json; the API tests post that file.

import { Collector } from "../collector.js";
import { loadConfig } from "../config.js";

export function runScenario() {
  const events = [];
  const clock = { now: 1_700_000_000_000 };
  const cfg = loadConfig({ apiKey: "am_test_key_1234567890", agentId: "openclaw-demo" }, {});
  const h = new Collector(
    cfg,
    { emit: (e) => events.push(e) },
    () => clock.now,
    () => {}
  ).handlers();
  const SESSION = "agent:main:main";
  const CHILD = "agent:helper:subagent:1";
  const ctx = { runId: "run-golden", sessionKey: SESSION, agentId: "main", channel: "telegram" };
  const kid = { runId: "run-child", sessionKey: CHILD, agentId: "helper" };
  const base = { provider: "anthropic", model: "claude-sonnet-4-5" };

  const call = (callId, runId, context, ms) => {
    h.model_call_started({ runId, callId, ...base }, context);
    clock.now += ms;
    h.model_call_ended(
      { runId, callId, ...base, durationMs: ms, outcome: "completed", timeToFirstByteMs: 500 },
      context
    );
  };

  h.llm_input(
    {
      runId: "run-golden",
      sessionId: "s",
      ...base,
      prompt: "hi",
      historyMessages: [],
      imagesCount: 0,
    },
    ctx
  );
  call("c1", "run-golden", ctx, 2000);
  clock.now += 300;
  h.after_tool_call(
    {
      toolName: "exec",
      params: { cmd: "ls" },
      runId: "run-golden",
      toolCallId: "t1",
      durationMs: 300,
    },
    ctx
  );
  h.subagent_spawned(
    {
      childSessionKey: CHILD,
      agentId: "helper",
      label: "researcher",
      mode: "run",
      runId: "run-child",
      threadRequested: false,
    },
    { requesterSessionKey: SESSION, childSessionKey: CHILD }
  );
  h.llm_input(
    {
      runId: "run-child",
      sessionId: "k",
      ...base,
      prompt: "sub",
      historyMessages: [],
      imagesCount: 0,
    },
    kid
  );
  call("cc1", "run-child", kid, 2000);
  h.agent_end({ runId: "run-child", messages: [], success: true, durationMs: 2500 }, kid);
  h.llm_output(
    {
      runId: "run-child",
      sessionId: "k",
      ...base,
      assistantTexts: ["done"],
      usage: { input: 1_000_000, output: 100_000 },
    },
    kid
  );
  clock.now += 100;
  h.subagent_ended(
    {
      targetSessionKey: CHILD,
      targetKind: "subagent",
      reason: "completed",
      outcome: "ok",
      runId: "run-child",
      endedAt: clock.now,
    },
    { requesterSessionKey: SESSION }
  );
  call("c2", "run-golden", ctx, 2000);
  h.agent_end({ runId: "run-golden", messages: [], success: true, durationMs: 7400 }, ctx);
  h.llm_output(
    {
      runId: "run-golden",
      sessionId: "s",
      ...base,
      assistantTexts: ["ok"],
      usage: { input: 2_000_000, output: 200_000 },
      lastAssistant: { stopReason: "stop" },
    },
    ctx
  );
  return events;
}
