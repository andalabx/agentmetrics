import { logWarn } from "./log";

const MAX_ERROR_LEN = 500;

function sanitizeError(msg: unknown): string {
  const s = msg instanceof Error ? msg.message : String(msg ?? "");
  return s.length > MAX_ERROR_LEN ? s.slice(0, MAX_ERROR_LEN) + "…" : s;
}

function backoff(attempt: number, base = 1000, cap = 16000): number {
  return Math.random() * Math.min(cap, base * 2 ** attempt);
}

type RequestBody = string | Uint8Array;

function _tryGzip(data: string): { body: RequestBody; encoding?: string } {
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- loaded lazily so a runtime without zlib still sends uncompressed
    const zlib = require("zlib") as { gzipSync: (buf: Buffer) => Buffer };
    const compressed = zlib.gzipSync(Buffer.from(data));
    return { body: compressed, encoding: "gzip" };
  } catch {
    return { body: data };
  }
}

const PRIVATE_SUFFIXES = [
  ".localhost",
  ".local",
  ".internal",
  ".lan",
  ".home.arpa",
  ".svc",
  ".cluster.local",
];

function isPrivateHost(rawHost: string): boolean {
  const host = rawHost.toLowerCase().replace(/^\[|\]$/g, "");
  if (host === "localhost" || PRIVATE_SUFFIXES.some((suffix) => host.endsWith(suffix))) return true;

  const v4 = host.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
  if (v4) {
    const [a, b] = [Number(v4[1]), Number(v4[2])];
    return (
      a === 10 ||
      a === 127 ||
      (a === 169 && b === 254) ||
      (a === 172 && b >= 16 && b <= 31) ||
      (a === 192 && b === 168) ||
      // 100.64.0.0/10 is the carrier-grade NAT range that Tailscale-style overlay networks use.
      (a === 100 && b >= 64 && b <= 127)
    );
  }
  if (host.includes(":")) return host === "::1" || /^f[cd]/.test(host) || host.startsWith("fe80:");
  // A bare name such as "agentmetrics" is a docker/compose service or an intranet host.
  return !host.includes(".");
}

// Returns baseUrl if it is safe to send telemetry and the API key to, otherwise throws.
//
// Event payloads and the API key would travel in clear text over HTTP to a public host, and a
// mistyped or injected URL would send them anywhere, so only https is accepted outside the
// local network. allowInsecure or AGENTMETRICS_ALLOW_INSECURE=1 opts out.
export function validateBaseUrl(baseUrl: string, allowInsecure = false): string {
  let parsed: URL;
  try {
    parsed = new URL(baseUrl);
  } catch {
    throw new Error(`agentmetrics: baseUrl must be an http(s) URL with a host, got "${baseUrl}"`);
  }
  if ((parsed.protocol !== "http:" && parsed.protocol !== "https:") || !parsed.hostname) {
    throw new Error(`agentmetrics: baseUrl must be an http(s) URL with a host, got "${baseUrl}"`);
  }
  if (parsed.username || parsed.password) {
    throw new Error("agentmetrics: baseUrl must not contain credentials; pass apiKey instead");
  }
  const insecureOk = allowInsecure || process.env["AGENTMETRICS_ALLOW_INSECURE"] === "1";
  if (parsed.protocol === "http:" && !isPrivateHost(parsed.hostname) && !insecureOk) {
    throw new Error(
      `agentmetrics: refusing plain HTTP to "${parsed.hostname}", which is outside the local network; ` +
        "use https, or set allowInsecure (or AGENTMETRICS_ALLOW_INSECURE=1) to override"
    );
  }
  return baseUrl;
}

export class HttpClient {
  private readonly apiKey: string;
  private readonly baseUrl: string;
  private readonly compress: boolean;
  private pending: Promise<void>[] = [];

  constructor(options: {
    apiKey: string;
    baseUrl: string;
    compress?: boolean;
    allowInsecure?: boolean;
  }) {
    validateBaseUrl(options.baseUrl, options.allowInsecure ?? false);
    this.apiKey = options.apiKey;
    // Normalise: strip trailing slash and any /v1 suffix so callers can pass
    // either "http://localhost:8099" or "http://localhost:8099/v1"
    // and the versioned path is always constructed here.
    this.baseUrl = options.baseUrl.replace(/\/$/, "").replace(/\/v1$/, "");
    this.compress = options.compress ?? false;
  }

  // The server address as sent to, without a trailing slash or /v1.
  get url(): string {
    return this.baseUrl;
  }

  fireAndForget(payload: Record<string, unknown>): void {
    const safe =
      payload["error"] != null ? { ...payload, error: sanitizeError(payload["error"]) } : payload;
    this._track(this._post(`${this.baseUrl}/v1/events`, safe));
  }

  fireAndForgetBatch(events: Record<string, unknown>[]): void {
    if (!events.length) return;
    const safe = events.map((e) =>
      e["error"] != null ? { ...e, error: sanitizeError(e["error"]) } : e
    );
    this._track(this._post(`${this.baseUrl}/v1/events/batch`, { events: safe }));
  }

  private _track(p: Promise<void>): void {
    const tracked = p.catch((err) => {
      logWarn(
        `[agentmetrics] unexpected delivery error: ${err instanceof Error ? err.message : String(err)}`
      );
    });
    this.pending.push(tracked);
    void tracked.finally(() => {
      this.pending = this.pending.filter((x) => x !== tracked);
    });
  }

  private async _post(url: string, payload: Record<string, unknown>, retries = 3): Promise<void> {
    const raw = JSON.stringify(payload);
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (this.apiKey) headers["Authorization"] = `Bearer ${this.apiKey}`;
    let body: RequestBody = raw;
    if (this.compress && raw.length > 1024) {
      const { body: compressed, encoding } = _tryGzip(raw);
      body = compressed;
      if (encoding) headers["Content-Encoding"] = encoding;
    }
    for (let attempt = 0; attempt < retries; attempt++) {
      try {
        const resp = await fetch(url, {
          method: "POST",
          headers,
          body,
          // A redirect would carry the key and the run data to wherever it points, so it is an error.
          redirect: "error",
          signal: AbortSignal.timeout(5000),
        });
        if (resp.ok) return;
        if (attempt === retries - 1) {
          logWarn(
            `[agentmetrics] failed to deliver event after ${retries} attempts (HTTP ${resp.status}): ${url}`
          );
        }
      } catch (err) {
        if (attempt < retries - 1) {
          await new Promise((r) => setTimeout(r, backoff(attempt)));
        } else {
          logWarn(
            `[agentmetrics] failed to deliver event after ${retries} attempts: ${err instanceof Error ? err.message : String(err)}`
          );
        }
      }
    }
  }

  // Tell the server this agent is alive ("running") or shutting down on purpose ("stopped").
  // One attempt, never throws: a missed heartbeat is simply followed by the next one.
  async sendHeartbeat(agentId: string, state: "running" | "stopped" = "running"): Promise<boolean> {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (this.apiKey) headers["Authorization"] = `Bearer ${this.apiKey}`;
    try {
      const resp = await fetch(`${this.baseUrl}/v1/heartbeat`, {
        method: "POST",
        headers,
        body: JSON.stringify({ agent_id: agentId, state }),
        redirect: "error",
        signal: AbortSignal.timeout(5000),
      });
      if (resp.status === 404) {
        logWarn("agentmetrics: server has no /heartbeat; upgrade it to enable agent-down alerts.");
      }
      return resp.status === 200 || resp.status === 204;
    } catch {
      return false;
    }
  }

  async flush(): Promise<void> {
    await Promise.allSettled(this.pending);
  }
}
