import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { test } from "node:test";
import plugin from "../index.js";
import { HOOKS } from "../collector.js";
import { cleanEndpoint, loadConfig } from "../config.js";
import { clean, scrub } from "../redact.js";
import { Transport } from "../transport.js";

async function server(statuses = []) {
  const requests = [];
  const queue = [...statuses];
  const httpd = createServer((req, res) => {
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      const parsed = JSON.parse(body);
      requests.push({ url: req.url, headers: req.headers, body: parsed });
      const status = queue.length ? queue.shift() : 201;
      res.writeHead(status, { "Content-Type": "application/json" });
      res.end(
        JSON.stringify({ status: "accepted", accepted: (parsed.events ?? []).length, rejected: 0 })
      );
    });
  });
  await new Promise((resolve) => httpd.listen(0, "127.0.0.1", resolve));
  return {
    requests,
    url: `http://127.0.0.1:${httpd.address().port}`,
    close: () => new Promise((r) => httpd.close(r)),
  };
}

const transport = (url, extra = {}, options = {}) =>
  new Transport(
    {
      endpoint: url,
      apiKey: "am_test_key_1234567890",
      flushIntervalMs: 20,
      batchSize: 50,
      queueSize: 5000,
      ...extra,
    },
    { backoff: [10, 10], ...options }
  );

test("events are batched and sent with the key", async () => {
  const s = await server();
  const t = transport(s.url, { batchSize: 10 });
  for (let i = 0; i < 25; i += 1) t.emit({ trace_id: `t${i}`, event_name: "agent_end" });
  await t.flush();
  assert.equal(t.sent, 25);
  assert.equal(t.dropped, 0);
  const sizes = s.requests.map((r) => r.body.events.length);
  assert.equal(
    sizes.reduce((a, b) => a + b, 0),
    25
  );
  assert.ok(Math.max(...sizes) <= 10);
  assert.equal(s.requests[0].url, "/v1/events/batch");
  assert.equal(s.requests[0].headers.authorization, "Bearer am_test_key_1234567890");
  await s.close();
});

// A server that answers every request with a redirect to `target`, and records what it was asked.
async function redirector(target, status) {
  const hits = [];
  const httpd = createServer((req, res) => {
    hits.push(req.url);
    req.resume();
    res.writeHead(status, { Location: `${target}${req.url}` });
    res.end();
  });
  await new Promise((resolve) => httpd.listen(0, "127.0.0.1", resolve));
  return {
    hits,
    url: `http://127.0.0.1:${httpd.address().port}`,
    close: () => new Promise((r) => httpd.close(r)),
  };
}

test("a redirect is never followed, so the key and the run data stay put", async () => {
  for (const status of [301, 302, 303, 307, 308]) {
    const landing = await server();
    const hop = await redirector(landing.url, status);
    const t = transport(hop.url, { heartbeatIntervalMs: 60_000 });
    t.heartbeat("agent-1");
    t.emit({ trace_id: "t", event_name: "agent_end" });
    await t.flush();
    await new Promise((r) => setTimeout(r, 100));
    assert.ok(hop.hits.includes("/v1/events/batch"), `batch asked for ${status}`);
    assert.ok(hop.hits.includes("/v1/heartbeat"), `heartbeat asked for ${status}`);
    assert.equal(landing.requests.length, 0, `nothing followed the ${status}`);
    assert.equal(t.sent, 0);
    t.stopped = true;
    clearInterval(t.beatTimer);
    await hop.close();
    await landing.close();
  }
});

test("kick sends at once instead of waiting for the flush timer", async () => {
  const s = await server();
  const t = transport(s.url, { flushIntervalMs: 60_000, batchSize: 1000 });
  t.emit({ trace_id: "t" });
  t.kick();
  await t.flush();
  assert.equal(s.requests.length, 1);
  assert.equal(t.sent, 1);
  await s.close();
});

test("a server error is retried", async () => {
  const s = await server([500, 201]);
  const t = transport(s.url);
  t.emit({ trace_id: "t" });
  await t.flush();
  assert.equal(t.sent, 1);
  assert.equal(s.requests.length, 2);
  await s.close();
});

test("a rejected key drops the batch without retrying", async () => {
  const s = await server([401]);
  const t = transport(s.url);
  t.emit({ trace_id: "t" });
  await t.flush();
  assert.equal(t.dropped, 1);
  assert.equal(s.requests.length, 1);
  await s.close();
});

test("an unreachable server never blocks and drops after the retries", async () => {
  const t = transport("http://127.0.0.1:9");
  t.emit({ trace_id: "t" });
  await t.flush();
  assert.equal(t.dropped, 1);
});

test("a full queue drops new events instead of blocking", () => {
  const t = transport("http://127.0.0.1:9", {
    queueSize: 100,
    flushIntervalMs: 60_000,
    batchSize: 1000,
  });
  for (let i = 0; i < 130; i += 1) t.emit({ n: i });
  assert.equal(t.dropped, 30);
  t.stopped = true;
  clearTimeout(t.timer);
});

test("config precedence and endpoint checks", () => {
  const raw = {
    endpoint: "http://localhost:8099/",
    apiKey: "am_from_file_12345678",
    agentId: "from-file",
  };
  const cfg = loadConfig(raw, {
    AGENTMETRICS_AGENT_ID: "from-env",
    AGENTMETRICS_URL: "https://am.example.com/",
  });
  assert.equal(cfg.agentId, "from-env");
  assert.equal(cfg.endpoint, "https://am.example.com");
  assert.equal(cfg.apiKey, "am_from_file_12345678");
  assert.equal(cleanEndpoint("ftp://x"), "http://localhost:8099");
  assert.equal(loadConfig({}, {}).captureContent, false);
  assert.equal(loadConfig({ captureContent: true }, {}).captureContent, true);
  assert.equal(
    loadConfig({ flushIntervalSeconds: -3, maxBatchSize: "x" }, {}).flushIntervalMs,
    200
  );
});

test("plain HTTP is fine inside the local network", () => {
  for (const host of [
    "localhost",
    "127.0.0.1",
    "[::1]",
    "192.168.1.20",
    "10.0.0.5",
    "172.16.0.9",
    "100.64.1.2",
    "169.254.3.4",
    "agentmetrics",
    "metrics.local",
    "am.internal",
    "am.svc.cluster.local",
  ]) {
    const warnings = [];
    assert.equal(
      cleanEndpoint(`http://${host}:8099`, (m) => warnings.push(m)),
      `http://${host}:8099`
    );
    assert.deepEqual(warnings, [], host);
  }
});

test("plain HTTP to a remote host is refused, and the plugin sends nothing", () => {
  for (const url of [
    "http://am.example.com",
    "http://8.8.8.8:8099",
    "http://[2606:4700:4700::1111]:8099",
  ]) {
    const warnings = [];
    assert.equal(
      cleanEndpoint(url, (m) => warnings.push(m)),
      null,
      url
    );
    assert.equal(warnings.length, 1);
    assert.match(warnings[0], /refusing plain HTTP.*Nothing will be sent/);
    const cfg = loadConfig({ endpoint: url, apiKey: "am_test_key_1234567890" }, {});
    assert.equal(cfg.enabled, false, url);
    assert.equal(cfg.endpoint, "http://localhost:8099");
  }
});

test("https to a remote host is fine, and a login in the address is never", () => {
  assert.equal(cleanEndpoint("https://am.example.com/"), "https://am.example.com");
  const cfg = loadConfig({ endpoint: "https://u:p@am.example.com", apiKey: "k" }, {});
  assert.equal(cfg.enabled, false);
  assert.equal(cleanEndpoint("http://u:p@localhost:8099"), null);
});

test("allowInsecure, or AGENTMETRICS_ALLOW_INSECURE=1, allows it with a warning", () => {
  const url = "http://am.example.com";
  for (const [raw, env] of [
    [{ allowInsecure: true }, {}],
    [{}, { AGENTMETRICS_ALLOW_INSECURE: "1" }],
  ]) {
    const warnings = [];
    const cfg = loadConfig({ ...raw, endpoint: url, apiKey: "k" }, env, (m) => warnings.push(m));
    assert.equal(cfg.enabled, true);
    assert.equal(cfg.endpoint, url);
    assert.match(warnings.join(" "), /over plain HTTP/);
  }
});

test("only a real true, or the value 1 in the environment, counts as the override", () => {
  const raw = { endpoint: "http://am.example.com", apiKey: "k" };
  for (const value of ["true", "yes", 1, null]) {
    assert.equal(loadConfig({ ...raw, allowInsecure: value }, {}).enabled, false, String(value));
  }
  assert.equal(loadConfig(raw, { AGENTMETRICS_ALLOW_INSECURE: "true" }).enabled, false);
});

test("register hooks nothing for a refused address", () => {
  const saved = { ...process.env };
  delete process.env.AGENTMETRICS_ALLOW_INSECURE;
  process.env.AGENTMETRICS_URL = "http://am.example.com";
  try {
    const api = fakeApi({ apiKey: "am_test_key_1234567890" });
    plugin.register(api);
    assert.deepEqual(Object.keys(api.hooks), []);
    const warned = api.logs.filter(([level]) => level === "warn").map(([, m]) => m);
    assert.match(warned.join(" "), /refusing plain HTTP/);
  } finally {
    for (const key of ["AGENTMETRICS_URL", "AGENTMETRICS_ALLOW_INSECURE"]) {
      if (saved[key] === undefined) delete process.env[key];
      else process.env[key] = saved[key];
    }
  }
});

test("scrub and clean", () => {
  assert.equal(scrub("key sk-abcdefghijklmnopqrstuv here"), "key [REDACTED] here");
  assert.ok(!scrub("password=hunter2hunter2").includes("hunter2hunter2"));
  assert.ok(
    !scrub("Authorization: Bearer abcdefghijklmnopqrstuvwxyz").includes(
      "abcdefghijklmnopqrstuvwxyz"
    )
  );
  assert.match(clean("x".repeat(10), 4), /6 more characters/);
  assert.equal(clean({ a: 1 }, 50), '{"a":1}');
});

function fakeApi(config) {
  const hooks = {};
  const logs = [];
  return {
    hooks,
    logs,
    pluginConfig: config,
    logger: { info: (m) => logs.push(["info", m]), warn: (m) => logs.push(["warn", m]) },
    on: (name, fn) => {
      hooks[name] = fn;
    },
  };
}

test("register hooks every observed event plus gateway_stop", () => {
  const api = fakeApi({ apiKey: "am_test_key_1234567890" });
  plugin.register(api);
  assert.deepEqual(Object.keys(api.hooks).sort(), [...HOOKS, "gateway_stop"].sort());
});

test("register warns when conversation access is not granted, and stays quiet when it is", () => {
  const withAccess = (granted) => ({
    plugins: { entries: { agentmetrics: { hooks: { allowConversationAccess: granted } } } },
  });
  const warnings = (api) => api.logs.filter(([level]) => level === "warn").map(([, m]) => m);

  const blocked = fakeApi({ apiKey: "am_test_key_1234567890" });
  blocked.config = withAccess(false);
  plugin.register(blocked);
  assert.equal(warnings(blocked).length, 1);
  assert.match(warnings(blocked)[0], /runs will NOT appear.*allowConversationAccess/);

  const missing = fakeApi({ apiKey: "am_test_key_1234567890" });
  plugin.register(missing);
  assert.equal(warnings(missing).length, 1);

  const granted = fakeApi({ apiKey: "am_test_key_1234567890" });
  granted.config = withAccess(true);
  plugin.register(granted);
  assert.equal(warnings(granted).length, 0);
});

test("register does nothing when disabled or without a key", () => {
  for (const config of [{ enabled: false, apiKey: "am_test_key_1234567890" }, {}]) {
    const saved = process.env.AGENTMETRICS_API_KEY;
    delete process.env.AGENTMETRICS_API_KEY;
    const api = fakeApi(config);
    plugin.register(api);
    assert.deepEqual(Object.keys(api.hooks), []);
    if (saved !== undefined) process.env.AGENTMETRICS_API_KEY = saved;
  }
});

test("the manifest and package describe the same plugin", () => {
  const manifest = JSON.parse(readFileSync(new URL("../openclaw.plugin.json", import.meta.url)));
  const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url)));
  assert.equal(manifest.id, plugin.id);
  assert.deepEqual(pkg.openclaw.extensions, ["./index.js"]);
  const schemaKeys = Object.keys(manifest.configSchema.properties).sort();
  assert.deepEqual(schemaKeys, [
    "agentId",
    "allowInsecure",
    "apiKey",
    "captureContent",
    "enabled",
    "endpoint",
    "environment",
    "flushIntervalSeconds",
    "heartbeatIntervalSeconds",
    "maxBatchSize",
    "maxQueueSize",
  ]);
});

const beats = (s, state) =>
  s.requests
    .filter((r) => r.url === "/v1/heartbeat" && (!state || r.body.state === state))
    .map((r) => r.body);
const waitFor = async (cond, ms = 2000) => {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (cond()) return true;
    await new Promise((r) => setTimeout(r, 20));
  }
  return false;
};

test("heartbeat beats at once per agent, and a clean close says stopped", async () => {
  const s = await server();
  const t = transport(s.url, { heartbeatIntervalMs: 60_000 });
  t.heartbeat("bot");
  t.heartbeat("bot");
  t.heartbeat("other");
  assert.ok(await waitFor(() => beats(s, "running").length === 2));
  assert.deepEqual(
    beats(s, "running")
      .map((b) => b.agent_id)
      .sort(),
    ["bot", "other"]
  );
  await t.close();
  assert.deepEqual(
    beats(s, "stopped")
      .map((b) => b.agent_id)
      .sort(),
    ["bot", "other"]
  );
  await s.close();
});

test("heartbeat repeats on its interval", async () => {
  const s = await server();
  const t = transport(s.url, { heartbeatIntervalMs: 30 });
  t.heartbeat("bot");
  assert.ok(await waitFor(() => beats(s, "running").length >= 3));
  await t.close();
  await s.close();
});

test("heartbeat off sends nothing", async () => {
  const s = await server();
  const t = transport(s.url, { heartbeatIntervalMs: 0 });
  t.heartbeat("bot");
  await t.close();
  assert.equal(beats(s).length, 0);
  await s.close();
});

test("a dead server never breaks heartbeat or close", async () => {
  const t = transport("http://127.0.0.1:9", { heartbeatIntervalMs: 60_000 });
  t.heartbeat("bot");
  await t.close();
});

test("heartbeat interval config", () => {
  assert.equal(loadConfig({}, {}).heartbeatIntervalMs, 60_000);
  assert.equal(loadConfig({ heartbeatIntervalSeconds: 0 }, {}).heartbeatIntervalMs, 0);
  assert.equal(loadConfig({ heartbeatIntervalSeconds: 1 }, {}).heartbeatIntervalMs, 5000);
  assert.equal(loadConfig({ heartbeatIntervalSeconds: "x" }, {}).heartbeatIntervalMs, 60_000);
});
