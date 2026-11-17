import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { HttpClient, validateBaseUrl } from "./http-client.js";

describe("HttpClient", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("strips trailing slash and /v1 suffix from baseUrl", () => {
    const c1 = new HttpClient({ apiKey: "k", baseUrl: "http://localhost:8099/" });
    const c2 = new HttpClient({ apiKey: "k", baseUrl: "http://localhost:8099/v1" });
    // Both should post to the same URL (verified indirectly via fireAndForget)
    const mockFetch = vi.mocked(fetch);
    mockFetch.mockResolvedValue(new Response(null, { status: 200 }));

    c1.fireAndForget({ event_id: "1" });
    c2.fireAndForget({ event_id: "2" });

    expect(mockFetch).toHaveBeenCalledTimes(2);
    const [url1] = mockFetch.mock.calls[0] as [string, ...unknown[]];
    const [url2] = mockFetch.mock.calls[1] as [string, ...unknown[]];
    expect(url1).toBe("http://localhost:8099/v1/events");
    expect(url2).toBe("http://localhost:8099/v1/events");
  });

  it("sends Authorization header when apiKey is set", async () => {
    const mockFetch = vi.mocked(fetch);
    mockFetch.mockResolvedValue(new Response(null, { status: 200 }));

    const client = new HttpClient({ apiKey: "test-key", baseUrl: "http://localhost:8099" });
    client.fireAndForget({ event_id: "1" });
    await client.flush();

    const [, init] = mockFetch.mock.calls[0] as [string, RequestInit];
    expect((init.headers as Record<string, string>)["Authorization"]).toBe("Bearer test-key");
  });

  it("fireAndForgetBatch skips empty array", () => {
    const mockFetch = vi.mocked(fetch);
    const client = new HttpClient({ apiKey: "k", baseUrl: "http://localhost:8099" });
    client.fireAndForgetBatch([]);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("flush resolves when all pending requests settle", async () => {
    const mockFetch = vi.mocked(fetch);
    mockFetch.mockResolvedValue(new Response(null, { status: 200 }));

    const client = new HttpClient({ apiKey: "k", baseUrl: "http://localhost:8099" });
    client.fireAndForget({ event_id: "a" });
    client.fireAndForget({ event_id: "b" });
    await expect(client.flush()).resolves.toBeUndefined();
  });
});

describe("validateBaseUrl", () => {
  afterEach(() => {
    delete process.env["AGENTMETRICS_ALLOW_INSECURE"];
  });

  it.each([
    "http://localhost:8099",
    "http://127.0.0.1:8099",
    "http://[::1]:8099",
    "http://192.168.1.20:8099",
    "http://10.0.0.5",
    "http://172.16.4.2:8099",
    "http://100.101.102.103:8099",
    "http://agentmetrics:8099",
    "http://metrics.internal:8099",
    "https://metrics.example.com",
  ])("accepts %s", (url) => {
    expect(validateBaseUrl(url)).toBe(url);
  });

  it.each(["http://metrics.example.com", "http://93.184.216.34:8099", "http://172.32.0.1"])(
    "refuses plain HTTP to %s",
    (url) => {
      expect(() => validateBaseUrl(url)).toThrow(/plain HTTP/);
    },
  );

  it.each(["ftp://metrics.example.com", "file:///etc/passwd", "metrics.example.com", ""])(
    "refuses %j",
    (url) => {
      expect(() => validateBaseUrl(url)).toThrow(/http/);
    },
  );

  it("refuses credentials in the URL", () => {
    expect(() => validateBaseUrl("https://user:pw@metrics.example.com")).toThrow(/credentials/);
  });

  it("honours the explicit and environment opt-outs", () => {
    expect(validateBaseUrl("http://metrics.example.com", true)).toBe("http://metrics.example.com");
    process.env["AGENTMETRICS_ALLOW_INSECURE"] = "1";
    expect(validateBaseUrl("http://metrics.example.com")).toBe("http://metrics.example.com");
  });

  it("is enforced when constructing the client", () => {
    expect(() => new HttpClient({ apiKey: "k", baseUrl: "http://metrics.example.com" })).toThrow();
  });
});
