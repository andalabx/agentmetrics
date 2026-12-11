import { useState } from "react";
import { getAgents } from "../api/agents";
import { getStoredKey } from "../api/client";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import usePolling from "../hooks/usePolling";
import { timeSince, parseTime } from "../lib/helpers";
import { PageHeader, Card, Dot, Meta } from "../components/ui";

function CopyButton({ text, className = "" }) {
  const [state, setState] = useState("idle");
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("error");
    }
    setTimeout(() => setState("idle"), 2000);
  };
  return (
    <button
      onClick={handleCopy}
      className={`flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-t2 transition-colors hover:text-t1 ${className}`}
    >
      {state === "copied" ? "Copied" : state === "error" ? "Copy failed" : "Copy"}
    </button>
  );
}

function CodeBlock({ code }) {
  return (
    <div className="group relative">
      <pre className="overflow-x-auto rounded-lg border border-[var(--border)] bg-[var(--surface-2)] p-3.5 font-mono text-xs leading-6 text-t2">
        <code>{code}</code>
      </pre>
      <div className="absolute right-3 top-3 opacity-0 transition-opacity group-hover:opacity-100">
        <CopyButton text={code} />
      </div>
    </div>
  );
}

function Step({ number, title, children }) {
  return (
    <div className="flex gap-3">
      <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md border border-[var(--border)] font-mono text-[11px] text-t2">
        {number}
      </span>
      <div className="min-w-0 flex-1 pb-6">
        <p className="text-sm font-medium text-t1">{title}</p>
        <div className="mt-2.5 space-y-2.5">{children}</div>
      </div>
    </div>
  );
}

const Code = ({ children }) => <code className="text-accent">{children}</code>;

// How far each way of connecting has been checked against a real run.
const STATUS = {
  verified: { label: "Verified", hint: "Run end to end against a real agent" },
  untested: { label: "Untested", hint: "Written but not yet run against a real agent" },
};

// Frameworks connect through OpenTelemetry: their own maintained instrumentors emit the spans.
const FRAMEWORKS = {
  langchain: {
    label: "LangChain",
    logo: <img src="/logos/langchain-color.svg" className="h-4 w-4" alt="" />,
    status: "verified",
    pkg: "openinference-instrumentation-langchain",
    code: `from openinference.instrumentation.langchain import LangChainInstrumentor

LangChainInstrumentor().instrument(tracer_provider=provider)`,
    note: "Covers LangGraph agents too. Each agent invocation is one run, with a step for every model call and tool call.",
  },
  "openai-agents": {
    label: "OpenAI Agents",
    logo: <img src="/logos/openai.svg" className="h-4 w-4 dark:invert" alt="" />,
    status: "verified",
    pkg: "openinference-instrumentation-openai-agents",
    code: `from openinference.instrumentation.openai_agents import OpenAIAgentsInstrumentor

OpenAIAgentsInstrumentor().instrument(tracer_provider=provider)`,
    note: "The SDK also sends its traces to OpenAI by default. To stop that, call set_trace_processors([]) from agents.tracing before instrumenting.",
  },
  anthropic: {
    label: "Anthropic",
    logo: <img src="/logos/anthropic.svg" className="h-4 w-4 dark:invert" alt="" />,
    status: "verified",
    pkg: "openinference-instrumentation-anthropic",
    code: `from openinference.instrumentation.anthropic import AnthropicInstrumentor

AnthropicInstrumentor().instrument(tracer_provider=provider)`,
    note: 'A model call with nothing around it is recorded as a run of one call. To make a loop of calls one run, wrap the loop in a span: with trace.get_tracer("agent").start_as_current_span("my-agent"): ...',
  },
  llamaindex: {
    label: "LlamaIndex",
    logo: <img src="/logos/llamaindex.svg" className="h-4 w-4" alt="" />,
    status: "verified",
    pkg: "openinference-instrumentation-llama-index",
    code: `from openinference.instrumentation.llama_index import LlamaIndexInstrumentor

LlamaIndexInstrumentor().instrument(tracer_provider=provider)`,
    note: "Token counts are only recorded for calls that are not streamed, and FunctionAgent streams by default. Pass streaming=False to the agent to get tokens and cost.",
  },
  autogen: {
    label: "AutoGen",
    logo: <img src="/logos/autogen.svg" className="h-4 w-4 rounded-sm" alt="" />,
    status: "verified",
    pkg: "openinference-instrumentation-autogen-agentchat",
    code: `from openinference.instrumentation.autogen_agentchat import AutogenAgentChatInstrumentor

AutogenAgentChatInstrumentor().instrument(tracer_provider=provider)`,
    note: "Set the model name exactly as it is priced (for example gpt-4o-mini) so cost can be worked out. AutoGen also emits its own spans when a tracer provider is set, so tool and agent steps appear twice; totals are not affected.",
  },
  crewai: {
    label: "CrewAI",
    logo: <img src="/logos/crewai.svg" className="h-4 w-4" alt="" />,
    status: "verified",
    pkg: "openinference-instrumentation-crewai openinference-instrumentation-openai",
    code: `from openinference.instrumentation.crewai import CrewAIInstrumentor
from openinference.instrumentation.openai import OpenAIInstrumentor

CrewAIInstrumentor().instrument(tracer_provider=provider)
OpenAIInstrumentor().instrument(tracer_provider=provider)`,
    note: "CrewAI's instrumentor reports the crew, agents and tools; the model calls underneath go through the provider's own SDK, so its instrumentor supplies the model and tokens. For a provider other than OpenAI, use that provider's instrumentor. CrewAI needs Python 3.10 to 3.13.",
  },
};

const GROUPS = [
  {
    title: "Agent platforms",
    items: [
      {
        id: "hermes",
        label: "Hermes",
        status: "verified",
        logo: <img src="/logos/hermes.png" className="h-4 w-4" alt="" />,
      },
      {
        id: "openclaw",
        label: "OpenClaw",
        status: "verified",
        logo: <img src="/logos/openclaw.svg" className="h-4 w-4" alt="" />,
      },
    ],
  },
  {
    title: "OpenTelemetry",
    items: [
      ...Object.entries(FRAMEWORKS).map(([id, f]) => ({
        id,
        label: f.label,
        status: f.status,
        logo: f.logo,
      })),
      { id: "otlp", label: "Any OTel app", status: "verified", logo: null },
    ],
  },
  {
    title: "SDKs",
    items: [
      {
        id: "python",
        label: "Python",
        status: "verified",
        logo: <img src="/logos/python.svg" className="h-4 w-4" alt="" />,
      },
      {
        id: "javascript",
        label: "JavaScript",
        status: "verified",
        logo: <img src="/logos/javascript.svg" className="h-4 w-4" alt="" />,
      },
    ],
  },
];

function PythonContent() {
  const install = `pip install agentmetrics`;
  const configure = `import agentmetrics

agentmetrics.configure(api_key="am_your_key", base_url="http://localhost:8099")`;
  const track = `@agentmetrics.track(agent_id="my-agent")
def my_agent(task: str) -> str:
    # your agent logic here
    return result`;
  const advanced = `# Auto-capture tokens and cost from OpenAI, Anthropic and other client libraries
agentmetrics.instrument()

# Show steps and tool calls inside the run
@agentmetrics.track(agent_id="my-agent")
def my_agent(task):
    with agentmetrics.step("plan"):
        plan = make_plan(task)
    with agentmetrics.tool("search"):
        found = search(plan)
    return answer(found)`;

  return (
    <div className="space-y-0">
      <p className="mb-5 text-[13px] text-t2">
        For code you write yourself. If you use a framework, the OpenTelemetry route needs no
        changes to your code.
      </p>
      <Step number={1} title="Install the SDK">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Configure with your server URL">
        <CodeBlock code={configure} />
      </Step>
      <Step number={3} title="Wrap your agent function">
        <CodeBlock code={track} />
        <p className="text-xs text-t2">
          Every call to <Code>my_agent()</Code> is tracked: duration, status, cost, and errors.
        </p>
      </Step>
      <Step number={4} title="Optional: auto-capture tokens and trace steps">
        <CodeBlock code={advanced} />
      </Step>
    </div>
  );
}

function JavaScriptContent() {
  const install = `npm install agentmetrics`;
  const configure = `import agentmetrics from "agentmetrics";
import OpenAI from "openai";

// Call once at startup
agentmetrics.configure({ apiKey: "am_your_key", baseUrl: "http://localhost:8099" });
agentmetrics.instrument({ openai: OpenAI }); // pass the libraries you import`;
  const track = `const myAgent = agentmetrics.track("my-agent", async (task) => {
  // Show steps and tool calls inside the run
  const plan = await agentmetrics.step("plan", () => makePlan(task));
  const found = await agentmetrics.tool("search", () => search(plan));
  return answer(found);
});

// Then call normally. All runs are tracked
await myAgent(task);`;

  return (
    <div className="space-y-0">
      <p className="mb-5 text-[13px] text-t2">
        For code you write yourself. Requires Node.js 18 or later.
      </p>
      <Step number={1} title="Install the SDK">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Configure and instrument">
        <CodeBlock code={configure} />
        <p className="text-xs text-t2">
          <Code>instrument()</Code> watches the OpenAI and Anthropic libraries you pass in to
          capture token usage, so your LLM calls need no changes.
        </p>
      </Step>
      <Step number={3} title="Wrap your agent function">
        <CodeBlock code={track} />
      </Step>
    </div>
  );
}

function OpenClawContent() {
  const install = `# from a checkout of the AgentMetrics repo
openclaw plugins install clawhub:@andalabx/agentmetrics --accept-capabilities`;
  const config = `// ~/.openclaw/openclaw.json (merge into your existing "plugins" block)
{
  "plugins": {
    "entries": {
      "agentmetrics": {
        "enabled": true,
        "hooks": { "allowConversationAccess": true },
        "config": {
          "endpoint": "http://localhost:8099",
          "apiKey": "am_your_key",
          "agentId": "my-agent"
        }
      }
    }
  }
}`;
  const restart = `openclaw gateway restart
openclaw plugins inspect agentmetrics`;

  return (
    <div className="space-y-0">
      <p className="mb-5 text-[13px] text-t2">
        Each agent run becomes one run with a step for every model call, tool call and subagent. No
        code changes.
      </p>
      <Step number={1} title="Install the plugin">
        <CodeBlock code={install} />
        <p className="text-xs text-t2">
          It is plain JavaScript with no build step and no dependencies. Requires OpenClaw 2026.3.2
          or later.
        </p>
      </Step>
      <Step number={2} title="Enable it and point it at your server">
        <CodeBlock code={config} />
        <p className="text-xs text-t2">
          <Code>allowConversationAccess</Code> is required: OpenClaw only delivers{" "}
          <Code>agent_end</Code> and the token usage to plugins that have it. <Code>agentId</Code>{" "}
          is optional; without it the OpenClaw agent's own id is used. <Code>AGENTMETRICS_URL</Code>
          , <Code>AGENTMETRICS_API_KEY</Code> and <Code>AGENTMETRICS_AGENT_ID</Code> override the
          file.
        </p>
      </Step>
      <Step number={3} title="Restart the gateway and run your agent">
        <CodeBlock code={restart} />
        <p className="text-xs text-t2">
          The run appears under Traces within a few seconds. Set <Code>captureContent: true</Code>{" "}
          in the plugin config to also send prompts, answers and tool arguments (secrets scrubbed).
        </p>
      </Step>
    </div>
  );
}

function HermesContent() {
  const install = `hermes plugins install agentmetrics --enable`;
  const config = `# ~/.hermes/config.yaml
plugins:
  agentmetrics:
    endpoint: http://localhost:8099
    agent_id: my-agent        # optional, defaults to "hermes"
    capture_content: false    # true also sends prompts, answers and tool arguments (secrets scrubbed)`;
  const restart = `hermes gateway restart   # or restart the CLI session
hermes plugins list      # agentmetrics should show as enabled`;

  return (
    <div className="space-y-0">
      <p className="mb-5 text-[13px] text-t2">
        Each turn becomes one run with a step for every model request, tool call and subagent.
        Nothing to install in Hermes's environment.
      </p>
      <Step number={1} title="Install the plugin">
        <CodeBlock code={install} />
        <p className="text-xs text-t2">
          Hermes fetches it, installs it into <Code>~/.hermes/plugins/agentmetrics</Code>, enables
          it and asks for your send-only API key (Account, Access keys), which it keeps in its own{" "}
          <Code>.env</Code>. Change it with <Code>hermes plugins config agentmetrics</Code>. Update
          with <Code>hermes plugins update agentmetrics</Code>.
        </p>
      </Step>
      <Step number={2} title="Point it at your server">
        <CodeBlock code={config} />
        <p className="text-xs text-t2">
          <Code>AGENTMETRICS_URL</Code> and <Code>AGENTMETRICS_AGENT_ID</Code> override the file.
        </p>
      </Step>
      <Step number={3} title="Restart and talk to your agent">
        <CodeBlock code={restart} />
        <p className="text-xs text-t2">The run appears under Traces within a few seconds.</p>
      </Step>
    </div>
  );
}

const SETUP_TRACING = `from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "my-agent"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)`;

function OpenTelemetryContent({ framework, endpoint }) {
  const env = `export OTEL_EXPORTER_OTLP_ENDPOINT=${endpoint}
export OTEL_EXPORTER_OTLP_HEADERS="x-api-key=am_your_key"`;
  const install = framework
    ? `pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http ${framework.pkg}`
    : "pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http";

  return (
    <div className="space-y-0">
      <p className="mb-5 text-[13px] text-t2">
        {framework
          ? `${framework.label}'s own OpenTelemetry instrumentor reports to AgentMetrics. Nothing of ours to install in your agent.`
          : "AgentMetrics accepts OpenTelemetry traces, so any app that already exports them can report here."}
      </p>
      <Step number={1} title="Install the exporter">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Point it at this server">
        <CodeBlock code={env} />
        <p className="text-xs text-t2">
          The agent shows up under its <Code>service.name</Code>, or under a{" "}
          <Code>agentmetrics.agent_id</Code> resource attribute if you set one. The endpoint takes
          protobuf or JSON over HTTP at <Code>/v1/traces</Code>.
        </p>
      </Step>
      <Step number={3} title="Turn tracing on">
        <CodeBlock code={SETUP_TRACING} />
      </Step>
      {framework && (
        <Step number={4} title={`Instrument ${framework.label}`}>
          <CodeBlock code={framework.code} />
          <p className="text-xs text-t2">{framework.note}</p>
        </Step>
      )}
      <p className="text-xs text-t2">
        Prompts, answers and tool arguments are never read from the spans. Only names, ids, token
        counts, timings and outcomes are stored.
      </p>
    </div>
  );
}

function ConnectCard({ agents, loaded }) {
  const [shown, setShown] = useState(false);
  const key = getStoredKey();
  const endpoint = typeof window === "undefined" ? "" : window.location.origin;
  const latest = agents.reduce(
    (max, a) => Math.max(max, parseTime(a.last_seen)?.getTime() ?? 0),
    0
  );
  const masked = key ? `${key.slice(0, 6)}${"•".repeat(10)}` : "";

  return (
    <Card>
      <div className="grid gap-4 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
        <Field label="Server" value={endpoint} />
        <Field
          label="API key"
          value={shown ? key : masked}
          copyValue={key}
          action={
            <button onClick={() => setShown((s) => !s)} className="text-xs text-t2 hover:text-t1">
              {shown ? "Hide" : "Show"}
            </button>
          }
        />
        <div className="flex items-center gap-2 text-[13px] text-t2 sm:pb-1.5">
          {loaded && (
            <>
              <Dot tone={agents.length ? "ok" : "idle"} />
              {agents.length ? (
                <Meta
                  items={[
                    `${agents.length} agent${agents.length === 1 ? "" : "s"} reporting`,
                    `last run ${timeSince(new Date(latest).toISOString())}`,
                  ]}
                />
              ) : (
                "Waiting for the first run"
              )}
            </>
          )}
        </div>
      </div>
    </Card>
  );
}

function Field({ label, value, copyValue, action }) {
  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between">
        <p className="text-xs text-t3">{label}</p>
        {action}
      </div>
      <div className="mt-1 flex items-center gap-2">
        <code className="min-w-0 flex-1 truncate rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 font-mono text-xs text-t1">
          {value || "—"}
        </code>
        <CopyButton text={copyValue ?? value} />
      </div>
    </div>
  );
}

export default function IntegrationsPage() {
  const [platform, setPlatform] = useState("hermes");
  const [agents, setAgents] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const endpoint = typeof window === "undefined" ? "http://localhost:8099" : window.location.origin;

  usePolling(async () => {
    try {
      const { data } = await getAgents();
      setAgents(data);
    } catch {
      // The connection line stays as it was; the rest of the page does not depend on it.
    } finally {
      setLoaded(true);
    }
  }, 10_000);

  return (
    <AppLayout>
      <Seo
        title="Integrations | AgentMetrics"
        description="Connect your AI agents to AgentMetrics: Hermes, OpenClaw, or any framework through OpenTelemetry."
        path="/connect"
        app
        robots="noindex,nofollow"
      />

      <div className="mx-auto flex max-w-4xl flex-col gap-4 px-4 py-6 sm:px-6">
        <PageHeader title="Integrations" />
        <ConnectCard agents={agents} loaded={loaded} />

        <Card pad={false}>
          <div className="space-y-3 border-b border-[var(--border)] p-3">
            {GROUPS.map((group) => (
              <div key={group.title} className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
                <p className="w-32 shrink-0 text-xs text-t3">{group.title}</p>
                {group.items.map((p) => (
                  <button
                    key={p.id}
                    onClick={() => setPlatform(p.id)}
                    title={STATUS[p.status].hint}
                    className={`flex items-center gap-2 rounded-md px-2.5 py-1.5 text-[13px] font-medium transition-colors ${
                      platform === p.id ? "bg-[var(--surface-2)] text-t1" : "text-t2 hover:text-t1"
                    }`}
                  >
                    {p.logo}
                    {p.label}
                    {p.status !== "verified" && (
                      <span className="rounded border border-[var(--border)] px-1 text-[10px] font-normal text-t3">
                        {STATUS[p.status].label}
                      </span>
                    )}
                  </button>
                ))}
              </div>
            ))}
          </div>

          <div className="p-5">
            {platform === "hermes" && <HermesContent />}
            {platform === "openclaw" && <OpenClawContent />}
            {platform === "otlp" && <OpenTelemetryContent endpoint={endpoint} />}
            {FRAMEWORKS[platform] && (
              <OpenTelemetryContent framework={FRAMEWORKS[platform]} endpoint={endpoint} />
            )}
            {platform === "python" && <PythonContent />}
            {platform === "javascript" && <JavaScriptContent />}
          </div>
        </Card>
      </div>
    </AppLayout>
  );
}
