import { describe, it, expect, vi, afterEach } from "vitest";
import { AgentMetrics, observeStream } from "./tracker.js";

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


describe("observeStream", () => {
  async function* chunks() {
    yield { id: 1 };
    yield { id: 2, usage: { prompt_tokens: 7, completion_tokens: 3 } };
  }

  it("shows the caller every chunk and reports usage once the stream ends", async () => {
    const stream = Object.assign(chunks(), { controller: "kept" });
    let usage: { prompt_tokens: number } | undefined;
    const ended = vi.fn();
    observeStream<{ id: number; usage?: { prompt_tokens: number } }>(
      stream,
      (chunk) => { if (chunk.usage) usage = chunk.usage; },
      ended,
    );

    const seen: number[] = [];
    for await (const chunk of stream) seen.push(chunk.id);

    expect(seen).toEqual([1, 2]);
    expect(usage?.prompt_tokens).toBe(7);
    expect(ended).toHaveBeenCalledTimes(1);
    expect(stream.controller).toBe("kept");
  });

  it("still reports when the reader stops early", async () => {
    const stream = chunks();
    const ended = vi.fn();
    observeStream(stream, () => {}, ended);
    for await (const _chunk of stream) break;
    expect(ended).toHaveBeenCalledTimes(1);
  });
});
