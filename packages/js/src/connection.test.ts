import { mkdtempSync, writeFileSync } from "fs";
import { homedir, tmpdir } from "os";
import { join } from "path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentMetrics } from "./tracker.js";
import { connectionPath, loadConnection, resolveConnection } from "./connection.js";

let dir: string;
let file: string;

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "am-conn-"));
  file = join(dir, "connection.json");
  vi.stubEnv("AGENTMETRICS_CONNECTION_FILE", file);
  vi.stubEnv("AGENTMETRICS_URL", "");
  vi.stubEnv("AGENTMETRICS_API_KEY", "");
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("the connection", () => {
  it("is found where the environment says, or in the config folder", () => {
    expect(connectionPath()).toBe(file);
    vi.stubEnv("AGENTMETRICS_CONNECTION_FILE", "");
    vi.stubEnv("XDG_CONFIG_HOME", dir);
    vi.stubEnv("APPDATA", dir);
    expect(connectionPath()).toBe(join(dir, "agentmetrics", "connection.json"));
  });

  it("expands ~ and treats an empty variable as unset, like the Python SDK", () => {
    vi.stubEnv("AGENTMETRICS_CONNECTION_FILE", "~/am.json");
    expect(connectionPath()).toBe(join(homedir(), "am.json"));
    vi.stubEnv("AGENTMETRICS_CONNECTION_FILE", "");
    vi.stubEnv("XDG_CONFIG_HOME", "");
    vi.stubEnv("APPDATA", "");
    const base =
      process.platform === "win32"
        ? join(homedir(), "AppData", "Roaming")
        : join(homedir(), ".config");
    expect(connectionPath()).toBe(join(base, "agentmetrics", "connection.json"));
  });

  it("is empty when the file is missing, broken or odd", () => {
    expect(loadConnection()).toEqual({});
    writeFileSync(file, "not json");
    expect(loadConnection()).toEqual({});
    writeFileSync(file, JSON.stringify({ url: 5, api_key: "k", other: "x" }));
    expect(loadConnection()).toEqual({ apiKey: "k" });
  });

  it("goes arguments, then environment, then file, then the default", () => {
    expect(resolveConnection()).toEqual({ apiKey: "", baseUrl: "http://localhost:8099" });
    writeFileSync(file, JSON.stringify({ url: "http://file:1", api_key: "from-file" }));
    expect(resolveConnection()).toEqual({ apiKey: "from-file", baseUrl: "http://file:1" });
    vi.stubEnv("AGENTMETRICS_API_KEY", "from-env");
    vi.stubEnv("AGENTMETRICS_URL", "http://env:2");
    expect(resolveConnection()).toEqual({ apiKey: "from-env", baseUrl: "http://env:2" });
    expect(resolveConnection("from-code", "http://code:3")).toEqual({
      apiKey: "from-code",
      baseUrl: "http://code:3",
    });
  });
});

describe("the SDK with no options", () => {
  it("configures itself from the file", async () => {
    vi.stubEnv("AGENTMETRICS_OTEL", "0");
    writeFileSync(file, JSON.stringify({ url: "http://localhost:8099", api_key: "from-file" }));
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const am = new AgentMetrics();
    am.configure();
    expect(am.isConfigured).toBe(true);
    const run = am.track("my-agent", async () => "ok");
    await run();
    await am.flush();
    const headers = (fetchMock.mock.calls[0]?.[1] as { headers: Record<string, string> }).headers;
    expect(JSON.stringify(headers)).toContain("from-file");
  });

  it("reports without configure() when a key exists", () => {
    vi.stubEnv("AGENTMETRICS_API_KEY", "from-env");
    expect(new AgentMetrics().isConfigured).toBe(true);
  });

  it("stays unconfigured with no key anywhere, and does not look twice", () => {
    const am = new AgentMetrics();
    expect(am.isConfigured).toBe(false);
    writeFileSync(file, JSON.stringify({ api_key: "late" }));
    expect(am.isConfigured).toBe(false);
  });
});
