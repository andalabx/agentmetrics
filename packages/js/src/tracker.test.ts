import { describe, it, expect, vi, afterEach } from "vitest";
import { AgentMetrics } from "./tracker.js";

function sentEvents(fetchMock: ReturnType<typeof vi.fn>): Record<string, unknown>[] {
  return fetchMock.mock.calls.flatMap(([, init]) => {
    const body = JSON.parse((init as { body: string }).body) as { events?: Record<string, unknown>[] };
    return body.events ?? [];
  });
}

describe("AgentMetrics", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("reports each step and tool call as a step of the run, without counting them again", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const am = new AgentMetrics();
    am.configure({ apiKey: "k", baseUrl: "http://localhost:8099" });

    const agent = am.track("my-agent", async () => {
      await am.step("plan", () => "ok");
      await am.tool("lookup", () => "ok");
      return "done";
    });
    await agent();
    await am.flush();

    const events = sentEvents(fetchMock);
    const run = events.find((e) => e["event_name"] === "agent_end");
    const step = events.find((e) => e["event_name"] === "step");
    const tool = events.find((e) => e["event_name"] === "execute_tool");

    expect(run?.["kind"]).toBeUndefined();
    expect(run?.["tool_calls"]).toBe(1);
    expect(step?.["kind"]).toBe("span");
    expect(step?.["trace_id"]).toBe(run?.["trace_id"]);
    expect(tool?.["tool_names"]).toEqual(["lookup"]);
    expect(String(step?.["event_id"])).toMatch(/-step-0$/);
  });
});
