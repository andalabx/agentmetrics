// Plugin settings: the plugin's own config block (api.pluginConfig), then the environment.

export const DEFAULT_ENDPOINT = "http://localhost:8099";

const PRIVATE_SUFFIXES = [
  ".localhost",
  ".local",
  ".internal",
  ".lan",
  ".home.arpa",
  ".svc",
  ".cluster.local",
];

// Loopback, private-range and in-network names, where plain HTTP is a normal setup. The same rule
// as the AgentMetrics SDKs.
export function isLocalHost(rawHost) {
  const host = String(rawHost)
    .toLowerCase()
    .replace(/^\[|\]$/g, "");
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

// The server address without a trailing slash, or the default (with a warning) for a bad value.
// Returns null when the address must not be used: it carries a login, or it is plain HTTP to a host
// outside the local network and allowInsecure is not set. The API key and run data would travel
// unencrypted, so the plugin sends nothing rather than guess.
export function cleanEndpoint(value, warn = () => {}, allowInsecure = false) {
  const text = String(value || DEFAULT_ENDPOINT)
    .trim()
    .replace(/\/+$/, "");
  let url;
  try {
    url = new URL(text);
  } catch {
    warn(`endpoint "${text}" is not a URL, using ${DEFAULT_ENDPOINT}`);
    return DEFAULT_ENDPOINT;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    warn(`endpoint "${text}" is not http(s), using ${DEFAULT_ENDPOINT}`);
    return DEFAULT_ENDPOINT;
  }
  if (url.username || url.password) {
    warn("endpoint must not contain a login; set apiKey instead. Nothing will be sent");
    return null;
  }
  if (url.protocol === "http:" && !isLocalHost(url.hostname)) {
    if (!allowInsecure) {
      warn(
        `refusing plain HTTP to ${url.hostname}, which is outside the local network: the API key and run data would not be encrypted. Use https, or set allowInsecure (or AGENTMETRICS_ALLOW_INSECURE=1) to override. Nothing will be sent`
      );
      return null;
    }
    warn(`sending the API key and run data to ${url.hostname} over plain HTTP (allowInsecure)`);
  }
  return text;
}

function number(value, fallback, minimum) {
  const n = Number(value);
  return Number.isFinite(n) ? Math.max(minimum, n) : fallback;
}

function heartbeatMs(value) {
  if (value === undefined || value === null) return 60_000;
  const seconds = Number(value);
  if (!Number.isFinite(seconds)) return 60_000;
  return seconds <= 0 ? 0 : Math.round(Math.max(5, seconds) * 1000);
}

/**
 * @param {Record<string, unknown> | undefined} raw  the plugin's config block
 * @param {Record<string, string | undefined>} [env]
 * @param {(message: string) => void} [warn]
 */
export function loadConfig(raw, env = process.env, warn = () => {}) {
  const cfg = raw ?? {};
  const agentId = String(env.AGENTMETRICS_AGENT_ID || cfg.agentId || "")
    .trim()
    .slice(0, 255);
  const allowInsecure = cfg.allowInsecure === true || env.AGENTMETRICS_ALLOW_INSECURE === "1";
  const endpoint = cleanEndpoint(env.AGENTMETRICS_URL || cfg.endpoint, warn, allowInsecure);
  return {
    // An address that is refused turns the plugin off, so nothing is sent anywhere.
    enabled: cfg.enabled !== false && endpoint !== null,
    endpoint: endpoint ?? DEFAULT_ENDPOINT,
    apiKey: String(env.AGENTMETRICS_API_KEY || cfg.apiKey || "").trim(),
    // Empty means "use the OpenClaw agent's own id".
    agentId,
    environment: String(env.AGENTMETRICS_ENVIRONMENT || cfg.environment || "").slice(0, 100),
    // Off by default: prompts, answers and tool arguments or results can hold private data.
    captureContent: cfg.captureContent === true,
    flushIntervalMs: Math.round(number(cfg.flushIntervalSeconds, 2, 0.2) * 1000),
    batchSize: Math.round(number(cfg.maxBatchSize, 50, 1)),
    queueSize: Math.round(number(cfg.maxQueueSize, 5000, 100)),
    // Seconds between "I am alive" signals, so a quiet but healthy agent is not reported as
    // down. 0 turns them off; anything else is held to at least 5.
    heartbeatIntervalMs: heartbeatMs(cfg.heartbeatIntervalSeconds),
  };
}
