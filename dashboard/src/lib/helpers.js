// The API sends UTC times, and SQLite-backed servers send them without a zone marker, which
// `new Date()` would read as local time. Treat an unmarked time as UTC.
export function parseTime(value) {
  if (value == null) return null;
  const text = String(value);
  return new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(text) ? text : `${text.replace(" ", "T")}Z`);
}

export function timeSince(dateStr) {
  const secs = Math.floor((Date.now() - parseTime(dateStr)) / 1000);
  if (secs < 60) return `${secs}s ago`;
  if (secs < 3600) return `${Math.floor(secs / 60)}m ago`;
  if (secs < 86400) return `${Math.floor(secs / 3600)}h ago`;
  return `${Math.floor(secs / 86400)}d ago`;
}

export function fmtMs(ms) {
  if (ms == null) return "N/A";
  if (ms < 1000) return `${ms.toFixed(0)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

export function fmtDur(ms) {
  if (ms == null) return "-";
  if (ms < 1000) return `${ms.toFixed(0)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

export function agentDisplayName(agentId, namesMap) {
  if (namesMap && namesMap[agentId]) return namesMap[agentId];
  if (agentId === "main") return "OpenClaw (main)";
  return agentId;
}

export function healthOf(successRate) {
  if (successRate >= 95) return "healthy";
  if (successRate >= 80) return "degraded";
  return "critical";
}

export function latencyColor(ms) {
  if (ms == null) return "text-t2";
  if (ms < 500) return "text-savings";
  if (ms < 2000) return "text-accent";
  if (ms < 5000) return "text-cost";
  return "text-danger";
}

export function fmtModel(model) {
  if (!model) return "-";
  return model
    .replace(/^claude-/, "")
    .replace(/-\d{8}$/, "")
    .replace(/^(anthropic|openai|google|meta|mistral|cohere|deepseek)\./, "");
}

// Cost cell text for a single run. A bare $0 is ambiguous, so say whether the model is
// free or just missing from the price table. A cost that rests on one reseller's price or an old
// hand-kept one is shown with a leading ~.
export function fmtRunCost(run, digits = 5) {
  const cost = run?.cost_usd || 0;
  if (cost === 0) {
    if (run?.price_status === "free") return "free";
    if (run?.price_status === "unpriced" && (run?.input_tokens || run?.output_tokens))
      return "unpriced";
  }
  const mark = cost > 0 && run?.price_basis === "estimate" ? "~" : "";
  return `${mark}$${cost.toFixed(digits)}`;
}

export function fmtTokens(n) {
  if (n == null) return "—";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(Math.round(n));
}

// A short label for a trace id. Hermes ids look like `<session>:<task>:<turn>`, where only the
// last part tells runs apart, so show that; other ids show their first eight characters.
export function shortId(traceId) {
  const id = String(traceId ?? "");
  const last = id.includes(":") ? id.split(":").pop() : "";
  return (last || id).slice(0, 8);
}
