// Scrubbing for anything free-form that leaves the machine (error text, and content when it is
// turned on). The server scrubs again; this is the first line of defence.

const PATTERNS = [
  [/sk-[A-Za-z0-9_-]{16,}/g, "[REDACTED]"],
  [/am_[A-Za-z0-9_-]{16,}/g, "[REDACTED]"],
  [/\bey[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}/g, "[REDACTED]"],
  [/\bbearer\s+[A-Za-z0-9._-]{16,}/gi, "[REDACTED]"],
  [
    /((?:api[-_]?key|access[-_]?token|secret|password|passwd|token|authorization)["']?\s*[=:]\s*["']?)[^\s"'&,}\]]{6,}/gi,
    "$1[REDACTED]",
  ],
];

export function scrub(text) {
  let out = String(text);
  for (const [pattern, replacement] of PATTERNS) out = out.replace(pattern, replacement);
  return out;
}

// Scrubbed text cut to `limit` characters, with a marker when something was cut.
export function clean(value, limit) {
  const text = scrub(typeof value === "string" ? value : safeJson(value));
  return text.length > limit
    ? `${text.slice(0, limit)}… [${text.length - limit} more characters]`
    : text;
}

function safeJson(value) {
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}
