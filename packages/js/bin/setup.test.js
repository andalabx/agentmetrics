// The npx launcher: hands over to the Python wizard, or connects a Node-only app by itself.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { beforeEach, describe, expect, it } from "vitest";

const { main, parseArgs, detectManager, connectionFile } = createRequire(import.meta.url)(
  "./setup.js"
);

const MAIN = "am_main_" + "a".repeat(32);

function makeDeps(dir, over = {}) {
  const log = [];
  const runs = [];
  const keys = { [MAIN]: "admin" };
  const events = [];
  const state = { up: true, oldServer: false };
  const deps = {
    fs,
    env: {},
    platform: "linux",
    home: dir,
    cwd: path.join(dir, "app"),
    tmp: dir,
    interactive: false,
    log: (t = "") => log.push(t),
    run: (cmd, args) => {
      runs.push([cmd, ...args]);
      return over.run ? over.run(cmd, args) : { code: 127, out: "" };
    },
    ask: async () => "",
    request: async (method, url, headers, body) => {
      const p = new URL(url).pathname;
      if (!state.up) return { status: 0, body: null };
      const key = headers["X-API-Key"];
      if (p === "/health") return { status: 200, body: {} };
      if (p === "/v1/auth/me")
        return keys[key]
          ? { status: 200, body: { scope: keys[key] } }
          : { status: 401, body: null };
      if (p === "/v1/keys") {
        if (state.oldServer) return { status: 404, body: null };
        const k = `am_${body.scope}_${Object.keys(keys).length}`.padEnd(40, "x");
        keys[k] = body.scope;
        return { status: 201, body: { api_key: k } };
      }
      if (p === "/v1/events") {
        if (keys[key] === "admin" || keys[key] === "ingest") {
          events.push(body);
          return { status: 201, body: {} };
        }
        return { status: 401, body: null };
      }
      return { status: 404, body: null };
    },
    ...over.deps,
  };
  return { deps, log, runs, keys, events, state };
}

let dir;
beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), "am-setup-"));
  fs.mkdirSync(path.join(dir, "app"));
});

const saved = () =>
  JSON.parse(fs.readFileSync(path.join(dir, ".config", "agentmetrics", "connection.json"), "utf8"));
const text = (t) => t.log.join("\n");

describe("arguments", () => {
  it("passes flags through to Python but keeps the Node-only ones here", () => {
    const o = parseArgs(["--yes", "--url", "http://x:1", "--node-only", "--no-install"]);
    expect(o.rest).toEqual(["--yes", "--url", "http://x:1"]);
    expect(o).toMatchObject({ yes: true, url: "http://x:1", nodeOnly: true, noInstall: true });
  });
  it("finds the package manager from the lockfile", () => {
    fs.writeFileSync(path.join(dir, "app", "pnpm-lock.yaml"), "");
    expect(detectManager(fs, path.join(dir, "app"))).toBe("pnpm");
    expect(detectManager(fs, dir)).toBe("npm");
  });
  it("uses APPDATA on Windows and the config folder elsewhere", () => {
    expect(connectionFile({ APPDATA: "C:\\A" }, "win32", "C:\\H")).toContain("agentmetrics");
    expect(connectionFile({}, "linux", "/h")).toBe(
      path.join("/h", ".config", "agentmetrics", "connection.json")
    );
    expect(connectionFile({ AGENTMETRICS_CONNECTION_FILE: "/x.json" }, "linux", "/h")).toBe(
      "/x.json"
    );
  });
  it("expands ~ and treats an empty variable as unset, like the Python SDK", () => {
    expect(connectionFile({ AGENTMETRICS_CONNECTION_FILE: "~/am.json" }, "linux", "/h")).toBe(
      path.join("/h", "am.json")
    );
    expect(connectionFile({ XDG_CONFIG_HOME: "" }, "linux", "/h")).toBe(
      path.join("/h", ".config", "agentmetrics", "connection.json")
    );
  });
});

describe("the launcher never calls itself", () => {
  const launcher = fileURLToPath(new URL("./agentmetrics.js", import.meta.url));
  it("answers a marked probe with a failure instead of starting setup", () => {
    const r = spawnSync(process.execPath, [launcher, "setup", "--help"], {
      env: { ...process.env, AGENTMETRICS_SETUP_PROBE: "1" },
      encoding: "utf8",
      timeout: 15000,
    });
    expect(r.status).toBe(3);
    expect(r.stdout).toBe("");
  });
});

describe("handing over to Python", () => {
  it("runs the installed agentmetrics command when it has setup", async () => {
    const t = makeDeps(dir, {
      run: (cmd) => (cmd === "agentmetrics" ? { code: 0, out: "" } : { code: 127, out: "" }),
    });
    expect(await main(["--yes", "--agent", "hermes"], t.deps)).toBe(0);
    expect(t.runs).toContainEqual(["agentmetrics", "setup", "--yes", "--agent", "hermes"]);
  });
  it("uses uvx when there is no installed command", async () => {
    const t = makeDeps(dir, {
      run: (cmd) => (cmd === "uvx" ? { code: 0, out: "" } : { code: 127, out: "" }),
    });
    expect(await main(["--yes"], t.deps)).toBe(0);
    expect(t.runs).toContainEqual(["uvx", "agentmetrics", "setup", "--yes"]);
  });
  it("uses pipx when there is no uvx", async () => {
    const t = makeDeps(dir, {
      run: (cmd) => (cmd === "pipx" ? { code: 0, out: "" } : { code: 127, out: "" }),
    });
    await main([], t.deps);
    expect(t.runs).toContainEqual(["pipx", "run", "agentmetrics", "setup"]);
  });
  it("makes a temporary environment from plain Python", async () => {
    const t = makeDeps(dir, {
      run: (cmd, args) => {
        if (cmd === "python3" && args[0] === "-c") return { code: 0, out: "3 12\n" };
        if (cmd === "python3" && args[1] === "venv") return { code: 0, out: "" };
        if (cmd.includes("agentmetrics-setup-")) return { code: 0, out: "" };
        return { code: 127, out: "" };
      },
    });
    expect(await main(["--yes"], t.deps)).toBe(0);
    const last = t.runs[t.runs.length - 1];
    expect(last.slice(1)).toEqual(["-m", "agentmetrics", "setup", "--yes"]);
  });
  it("passes the exit code of the wizard back", async () => {
    const t = makeDeps(dir, {
      run: (cmd, args) =>
        cmd === "agentmetrics"
          ? { code: args.includes("--help") ? 0 : 2, out: "" }
          : { code: 127, out: "" },
    });
    expect(await main(["--yes"], t.deps)).toBe(2);
  });
});

describe("Node only (scenario 3)", () => {
  it("connects to an existing server with a send-only key", async () => {
    fs.writeFileSync(path.join(dir, "app", "package.json"), "{}");
    const t = makeDeps(dir);
    const code = await main(["--yes", "--url", "http://server:8099/", "--key", MAIN], t.deps);
    expect(code).toBe(0);
    const c = saved();
    expect(c.url).toBe("http://server:8099");
    expect(t.keys[c.api_key]).toBe("ingest");
    expect(t.events[0].agent_id).toBe("agentmetrics-setup");
    expect(t.runs).toContainEqual(["npm", "install", "agentmetrics"]);
    if (process.platform !== "win32") {
      expect(
        fs.statSync(path.join(dir, ".config", "agentmetrics", "connection.json")).mode & 0o077
      ).toBe(0);
    }
    expect(text(t)).toContain('import agentmetrics from "agentmetrics"');
  });
  it("uses the lockfile's manager", async () => {
    fs.writeFileSync(path.join(dir, "app", "package.json"), "{}");
    fs.writeFileSync(path.join(dir, "app", "yarn.lock"), "");
    const t = makeDeps(dir);
    await main(["--yes", "--url", "http://s:1", "--key", MAIN], t.deps);
    expect(t.runs).toContainEqual(["yarn", "add", "agentmetrics"]);
  });
  it("only prints the install command when there is no package.json", async () => {
    const t = makeDeps(dir);
    await main(["--yes", "--url", "http://s:1", "--key", MAIN], t.deps);
    expect(t.runs.filter((r) => r[0] === "npm")).toEqual([]);
    expect(text(t)).toContain("npm install agentmetrics");
  });
  it("saves the main key with a note when the server is too old to make keys", async () => {
    const t = makeDeps(dir);
    t.state.oldServer = true;
    expect(await main(["--yes", "--url", "http://s:1", "--key", MAIN], t.deps)).toBe(0);
    expect(saved().api_key).toBe(MAIN);
    expect(text(t)).toContain("could not make a send-only key");
  });
  it("reads the address and key from the environment", async () => {
    const t = makeDeps(dir, {
      deps: { env: { AGENTMETRICS_URL: "http://e:1", AGENTMETRICS_API_KEY: MAIN } },
    });
    expect(await main(["--yes"], t.deps)).toBe(0);
    expect(saved().url).toBe("http://e:1");
  });
  it("stops clearly with no address and no terminal", async () => {
    const t = makeDeps(dir);
    expect(await main(["--yes"], t.deps)).toBe(2);
    expect(text(t)).toContain("--url");
  });
  it("stops clearly when the server is down", async () => {
    const t = makeDeps(dir);
    t.state.up = false;
    expect(await main(["--yes", "--url", "http://s:1", "--key", MAIN], t.deps)).toBe(2);
    expect(text(t)).toContain("no server answers");
    expect(fs.existsSync(path.join(dir, ".config"))).toBe(false);
  });
  it("refuses a key the server does not know", async () => {
    const t = makeDeps(dir);
    expect(await main(["--yes", "--url", "http://s:1", "--key", "am_bad"], t.deps)).toBe(2);
    expect(fs.existsSync(path.join(dir, ".config"))).toBe(false);
  });
  it("changes nothing on a dry run", async () => {
    fs.writeFileSync(path.join(dir, "app", "package.json"), "{}");
    const t = makeDeps(dir);
    expect(await main(["--dry-run", "--url", "http://s:1", "--key", MAIN], t.deps)).toBe(0);
    expect(text(t)).toContain("This would:");
    expect(fs.existsSync(path.join(dir, ".config"))).toBe(false);
    expect(t.runs.filter((r) => r[0] === "npm")).toEqual([]);
    expect(Object.keys(t.keys)).toEqual([MAIN]);
  });
  it("asks in a terminal and honors a no", async () => {
    const answers = ["http://s:1", MAIN, "n"];
    const t = makeDeps(dir, { deps: { interactive: true, ask: async () => answers.shift() } });
    expect(await main(["--node-only"], t.deps)).toBe(0);
    expect(text(t)).toContain("Nothing was changed");
    expect(fs.existsSync(path.join(dir, ".config"))).toBe(false);
  });
  it("is safe to run twice", async () => {
    const t = makeDeps(dir);
    await main(["--yes", "--url", "http://s:1", "--key", MAIN], t.deps);
    expect(await main(["--yes", "--url", "http://s:1", "--key", MAIN], t.deps)).toBe(0);
    expect(t.keys[saved().api_key]).toBe("ingest");
  });
});
