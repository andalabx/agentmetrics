// Where the SDK learns the server address and key when the code does not say.
//
// Order: what the code passes, then AGENTMETRICS_URL and AGENTMETRICS_API_KEY, then a private file
// that `agentmetrics setup` writes. The Python SDK reads the same file, so setting up once
// connects every language on the machine. Runtimes without a file system just skip the file.

export const DEFAULT_URL = "http://localhost:8099";

export interface Connection {
  url?: string;
  apiKey?: string;
}

interface Node {
  fs: { readFileSync: (p: string, enc: "utf8") => string };
  os: { homedir: () => string; platform: () => string };
  path: { join: (...p: string[]) => string };
  env: Record<string, string | undefined>;
}

function node(): Node | null {
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- Node only; other runtimes have no file to read
    const fs = require("fs") as Node["fs"];
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- Node only
    const os = require("os") as Node["os"];
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- Node only
    const path = require("path") as Node["path"];
    return { fs, os, path, env: typeof process !== "undefined" ? process.env : {} };
  } catch {
    return null;
  }
}

export function connectionPath(n: Node | null = node()): string | null {
  if (!n) return null;
  // Same rules as the Python SDK: an empty variable counts as unset, and a leading ~ is the home.
  const override = n.env["AGENTMETRICS_CONNECTION_FILE"];
  if (override) {
    return override === "~" || override.startsWith("~/") || override.startsWith("~\\")
      ? n.path.join(n.os.homedir(), override.slice(1))
      : override;
  }
  if (n.os.platform() === "win32") {
    const base = n.env["APPDATA"] || n.path.join(n.os.homedir(), "AppData", "Roaming");
    return n.path.join(base, "agentmetrics", "connection.json");
  }
  const base = n.env["XDG_CONFIG_HOME"] || n.path.join(n.os.homedir(), ".config");
  return n.path.join(base, "agentmetrics", "connection.json");
}

export function loadConnection(n: Node | null = node()): Connection {
  const file = connectionPath(n);
  if (!n || !file) return {};
  try {
    const data: unknown = JSON.parse(n.fs.readFileSync(file, "utf8"));
    if (typeof data !== "object" || data === null) return {};
    const { url, api_key: key } = data as Record<string, unknown>;
    return {
      ...(typeof url === "string" && url ? { url } : {}),
      ...(typeof key === "string" && key ? { apiKey: key } : {}),
    };
  } catch {
    return {};
  }
}

export function resolveConnection(
  apiKey?: string,
  baseUrl?: string
): { apiKey: string; baseUrl: string } {
  const n = node();
  const env = n?.env ?? {};
  const stored = loadConnection(n);
  return {
    apiKey: apiKey || env["AGENTMETRICS_API_KEY"] || stored.apiKey || "",
    baseUrl: baseUrl || env["AGENTMETRICS_URL"] || stored.url || DEFAULT_URL,
  };
}
