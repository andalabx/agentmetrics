// AgentMetrics for OpenClaw: one trace per agent run. See README.md.

import { Collector, HOOKS } from "./collector.js";
import { loadConfig } from "./config.js";
import { Transport } from "./transport.js";

// A plain entry object: OpenClaw loads plugins with require(), which rules out top-level await,
// and `definePluginEntry` only adds types.
export default {
  id: "agentmetrics",
  name: "AgentMetrics",
  description:
    "Send every OpenClaw run to AgentMetrics, a free, self-hosted dashboard for AI agents. See each run's tokens, cost, timing, tool calls and errors, and get alerts when an agent fails or goes quiet.",
  register(api) {
    const warn = (message) => (api.logger?.warn ?? console.warn)(`agentmetrics: ${message}`);
    const cfg = loadConfig(api.pluginConfig, process.env, warn);
    if (!cfg.enabled) {
      api.logger?.info?.("agentmetrics: disabled, nothing will be sent");
      return;
    }
    if (!cfg.apiKey) {
      warn("no API key; set plugins.entries.agentmetrics.config.apiKey or AGENTMETRICS_API_KEY");
      return;
    }
    // Without this grant OpenClaw silently withholds agent_end and the token usage, so steps would
    // arrive but no run would ever appear. Say so at startup instead of leaving it to the gateway log.
    if (api.config?.plugins?.entries?.agentmetrics?.hooks?.allowConversationAccess !== true) {
      warn(
        "conversation hooks are blocked, so runs will NOT appear (only their steps). Set " +
          "plugins.entries.agentmetrics.hooks.allowConversationAccess to true and restart the gateway"
      );
    }
    const transport = new Transport(cfg, { log: warn });
    const handlers = new Collector(cfg, transport).handlers();
    // A name set in the config is known up front; otherwise agents are reported as their runs appear.
    if (cfg.agentId) transport.heartbeat(cfg.agentId);
    for (const name of HOOKS) api.on(name, handlers[name]);
    // Short-lived processes (the CLI) end without a gateway_stop; flush when the loop drains.
    process.once("beforeExit", () => transport.flush());
    // Send what is still queued when the Gateway stops.
    api.on("gateway_stop", async () => {
      await transport.close();
    });
    api.logger?.info?.(`agentmetrics: sending to ${cfg.endpoint} (${HOOKS.length} hooks)`);
  },
};
