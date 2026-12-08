// Plugin settings: the plugin's own config block (api.pluginConfig), then the environment.

export const DEFAULT_ENDPOINT = "http://localhost:8099";

// The server address without a trailing slash, or the default (with a warning) for a bad value.
export function cleanEndpoint(value, warn = () => {}) {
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
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol === "http:" && !local) {
    warn(
      `${url.hostname} is plain HTTP to a remote host; the API key and run data are not encrypted`
    );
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
  return {
    enabled: cfg.enabled !== false,
    endpoint: cleanEndpoint(env.AGENTMETRICS_URL || cfg.endpoint, warn),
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
