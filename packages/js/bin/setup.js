"use strict";

// `npx agentmetrics setup`. The full wizard is written in Python, so this hands over to it when it
// can. With no Python on the machine it does the one thing a Node-only app needs: connect to a
// server that already runs, save the connection where the SDK looks for it, and install the SDK.

const nodeFs = require("fs");
const nodeOs = require("os");
const nodePath = require("path");
const childProcess = require("child_process");
const readline = require("readline");
const { Writable } = require("stream");

const DEFAULT_URL = "http://localhost:8099";

function parseArgs(argv) {
  const rest = argv.filter((a) => a !== "--node-only" && a !== "--no-install");
  const opts = {
    rest,
    nodeOnly: false,
    yes: false,
    dryRun: false,
    url: null,
    key: null,
    noInstall: false,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--node-only") opts.nodeOnly = true;
    else if (a === "--yes" || a === "-y") opts.yes = true;
    else if (a === "--dry-run") opts.dryRun = true;
    else if (a === "--no-install") opts.noInstall = true;
    else if (a === "--url") opts.url = argv[++i];
    else if (a === "--key") opts.key = argv[++i];
  }
  return opts;
}

function connectionFile(env, platform, home) {
  const file = env.AGENTMETRICS_CONNECTION_FILE;
  if (file) {
    // Same rule as the SDKs: a leading ~ is the home folder.
    return file === "~" || file.startsWith("~/") || file.startsWith("~\\")
      ? nodePath.join(home, file.slice(1))
      : file;
  }
  if (platform === "win32") {
    return nodePath.join(
      env.APPDATA || nodePath.join(home, "AppData", "Roaming"),
      "agentmetrics",
      "connection.json"
    );
  }
  return nodePath.join(
    env.XDG_CONFIG_HOME || nodePath.join(home, ".config"),
    "agentmetrics",
    "connection.json"
  );
}

function detectManager(fs, cwd) {
  for (const [lock, manager] of [
    ["pnpm-lock.yaml", "pnpm"],
    ["yarn.lock", "yarn"],
    ["bun.lockb", "bun"],
  ]) {
    if (fs.existsSync(nodePath.join(cwd, lock))) return manager;
  }
  return "npm";
}

function installCommand(manager, spec) {
  return {
    npm: ["npm", "install", spec],
    pnpm: ["pnpm", "add", spec],
    yarn: ["yarn", "add", spec],
    bun: ["bun", "add", spec],
  }[manager];
}

function defaultDeps() {
  return {
    fs: nodeFs,
    env: process.env,
    platform: process.platform,
    home: nodeOs.homedir(),
    cwd: process.cwd(),
    tmp: nodeOs.tmpdir(),
    interactive: Boolean(process.stdin.isTTY && process.stdout.isTTY),
    log: (text = "") => process.stdout.write(text + "\n"),
    // A program is run with the person's terminal. `capture` returns what it printed instead.
    run: (cmd, args, { capture = false, cwd, env } = {}) => {
      // On Windows npm, pnpm, yarn and bun are .cmd files, which Node can only start through a shell.
      // The arguments then have to be plain words, so nothing can reach the shell as syntax.
      const shim = process.platform === "win32" && ["npm", "pnpm", "yarn", "bun"].includes(cmd);
      if (shim && !args.every((a) => /^[\w@./:~=+,-]+$/.test(a))) return { code: 2, out: "" };
      const done = childProcess.spawnSync(cmd, args, {
        stdio: capture ? "pipe" : "inherit",
        encoding: "utf8",
        cwd,
        env: env ? { ...process.env, ...env } : process.env,
        shell: shim,
      });
      return { code: done.status === null ? 127 : done.status, out: done.stdout || "" };
    },
    ask: (question, { secret = false } = {}) =>
      new Promise((resolve) => {
        // A secret is typed into a stream that shows nothing, so it is not echoed. The question is
        // written to the real terminal first, so it is still seen.
        const hidden = new Writable({ write: (_chunk, _enc, done) => done() });
        const rl = readline.createInterface({
          input: process.stdin,
          output: secret ? hidden : process.stdout,
          terminal: true,
        });
        if (secret) process.stdout.write(question + " ");
        rl.question(secret ? "" : question + " ", (answer) => {
          rl.close();
          if (secret) process.stdout.write("\n");
          resolve(answer.trim());
        });
      }),
    request: async (method, url, headers, body) => {
      try {
        const res = await fetch(url, {
          method,
          headers: { "Content-Type": "application/json", ...headers },
          body: body === undefined ? undefined : JSON.stringify(body),
          signal: AbortSignal.timeout(8000),
        });
        let data = null;
        try {
          data = await res.json();
        } catch {
          /* no body */
        }
        return { status: res.status, body: data };
      } catch {
        return { status: 0, body: null };
      }
    },
  };
}

// Python can be 3.9 or newer for the wizard itself. The server is checked inside it.
function findPython(deps) {
  for (const py of deps.platform === "win32" ? ["python", "py"] : ["python3", "python"]) {
    const r = deps.run(py, ["-c", "import sys;print(sys.version_info[0], sys.version_info[1])"], {
      capture: true,
    });
    if (r.code !== 0) continue;
    const [major, minor] = r.out.trim().split(/\s+/).map(Number);
    if (major > 3 || (major === 3 && minor >= 9)) return py;
  }
  return null;
}

// The ways to reach the Python wizard, from least to most to install.
function delegate(deps, args) {
  const has = (cmd, probe, env) => deps.run(cmd, probe, { capture: true, env }).code === 0;
  // Under npx the `agentmetrics` on the PATH can be this very launcher. It answers a probe
  // marked like this with a failure, so only the Python command passes.
  if (has("agentmetrics", ["setup", "--help"], { AGENTMETRICS_SETUP_PROBE: "1" })) {
    return deps.run("agentmetrics", ["setup", ...args]).code;
  }
  if (has("uvx", ["--version"])) return deps.run("uvx", ["agentmetrics", "setup", ...args]).code;
  if (has("pipx", ["--version"]))
    return deps.run("pipx", ["run", "agentmetrics", "setup", ...args]).code;
  const py = findPython(deps);
  if (!py) return null;
  let dir;
  try {
    // A fresh private folder, so nobody else can have prepared it.
    dir = deps.fs.mkdtempSync(nodePath.join(deps.tmp, "agentmetrics-setup-"));
  } catch {
    return null;
  }
  const bin = nodePath.join(dir, deps.platform === "win32" ? "Scripts" : "bin");
  try {
    deps.log("Getting the setup program (one moment)...");
    if (deps.run(py, ["-m", "venv", dir], { capture: true }).code !== 0) return null;
    const exe = nodePath.join(bin, deps.platform === "win32" ? "python.exe" : "python");
    const sdk = deps.env.AGENTMETRICS_SETUP_SDK_SPEC_INSTALL || "agentmetrics";
    const installed = deps.run(exe, ["-m", "pip", "install", "--quiet", sdk], { capture: true });
    if (installed.code !== 0) return null;
    return deps.run(exe, ["-m", "agentmetrics", "setup", ...args]).code;
  } finally {
    try {
      deps.fs.rmSync(dir, { recursive: true, force: true });
    } catch {
      /* temp folder, harmless */
    }
  }
}

async function nodeOnly(deps, opts) {
  const { log, env } = deps;
  log(
    "AgentMetrics setup (no Python found, so this connects an app to a server that already runs)"
  );
  let url = opts.url || env.AGENTMETRICS_URL;
  let key = opts.key || env.AGENTMETRICS_API_KEY;
  if (!url) {
    if (!deps.interactive || opts.yes) {
      log(
        "Stopped: I need the address of your AgentMetrics server. Run again with --url http://host:8099 --key am_..."
      );
      return 2;
    }
    url = (await deps.ask(`Server address [${DEFAULT_URL}]:`)) || DEFAULT_URL;
  }
  url = url.replace(/\/+$/, "");
  if (!key) {
    if (!deps.interactive || opts.yes) {
      log("Stopped: I need your key. Run again with --key am_..., or set AGENTMETRICS_API_KEY.");
      return 2;
    }
    key = await deps.ask("Paste your AgentMetrics key:", { secret: true });
  }
  const health = await deps.request("GET", url + "/health", {});
  if (health.status !== 200) {
    log(`Stopped: no server answers at ${url}. Check the address, and that the server is running.`);
    return 2;
  }
  const me = await deps.request("GET", url + "/v1/auth/me", { "X-API-Key": key });
  if (me.status !== 200 && me.status !== 403) {
    log("Stopped: that key was not accepted by the server.");
    return 2;
  }
  const manager = detectManager(deps.fs, deps.cwd);
  const hasPackage = deps.fs.existsSync(nodePath.join(deps.cwd, "package.json"));
  const file = connectionFile(env, deps.platform, deps.home);
  log("");
  log(opts.dryRun ? "This would:" : "This will:");
  log(`  1. Make a key that can only send runs, if your key is the main one`);
  log(`  2. Save the connection to ${file} (only you can read it)`);
  if (hasPackage && !opts.noInstall)
    log(`  3. ${installCommand(manager, "agentmetrics").join(" ")}`);
  if (opts.dryRun) return 0;
  if (deps.interactive && !opts.yes) {
    const answer = (await deps.ask("Go ahead? [Y/n]")).toLowerCase();
    if (answer && answer !== "y" && answer !== "yes") {
      log("Nothing was changed.");
      return 0;
    }
  }
  let sendKey = key;
  if (me.status === 200 && me.body && me.body.scope === "admin") {
    const made = await deps.request(
      "POST",
      url + "/v1/keys",
      { "X-API-Key": key },
      { name: `SDK on ${nodeOs.hostname()}`, scope: "ingest" }
    );
    if (made.status === 201 && made.body && made.body.api_key) sendKey = made.body.api_key;
    else
      log(
        "Note: this server could not make a send-only key, so the main key was saved. Update the server and run setup again."
      );
  }
  const sent = await deps.request(
    "POST",
    url + "/v1/events",
    { "X-API-Key": sendKey },
    {
      trace_id: "agentmetrics-setup-node",
      event_id: "agentmetrics-setup-node",
      agent_id: "agentmetrics-setup",
      event_name: "agent_end",
      status: "success",
      duration_ms: 1,
    }
  );
  if (![200, 201, 202].includes(sent.status)) {
    log(`Stopped: a test run was not accepted (HTTP ${sent.status || "no answer"}).`);
    return 2;
  }
  deps.fs.mkdirSync(nodePath.dirname(file), { recursive: true });
  const tmp = file + ".tmp";
  deps.fs.writeFileSync(tmp, JSON.stringify({ url, api_key: sendKey }, null, 2) + "\n", {
    mode: 0o600,
  });
  deps.fs.renameSync(tmp, file);
  try {
    deps.fs.chmodSync(file, 0o600);
  } catch {
    /* not supported on this system */
  }
  log("");
  log("Done.");
  log(`Changed:\n  connection saved to ${file}`);
  if (hasPackage && !opts.noInstall) {
    const [cmd, ...args] = installCommand(manager, "agentmetrics");
    if (deps.run(cmd, args, { cwd: deps.cwd }).code !== 0) {
      log(`Note: ${cmd} failed. Install it yourself:  ${[cmd, ...args].join(" ")}`);
    }
  } else {
    log(
      `Next: install the SDK in your project:  ${installCommand(manager, "agentmetrics").join(" ")}`
    );
  }
  log(
    'Add to your agent:\n      import agentmetrics from "agentmetrics";\n      import OpenAI from "openai"; // the libraries you use\n      agentmetrics.configure();\n      agentmetrics.instrument({ openai: OpenAI }); // also anthropic: Anthropic'
  );
  log("A test run named agentmetrics-setup was sent. It should appear under Traces.");
  return 0;
}

async function main(argv, deps = defaultDeps()) {
  const opts = parseArgs(argv);
  if (!opts.nodeOnly) {
    const code = delegate(deps, opts.rest);
    if (code !== null) return code;
  }
  return nodeOnly(deps, opts);
}

module.exports = { main, parseArgs, connectionFile, detectManager, installCommand, findPython };
