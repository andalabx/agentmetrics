import { useState } from "react";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import { PageHeader, Card } from "../components/ui";

function CopyButton({ text, className = "" }) {
  const [state, setState] = useState("idle");
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
      setTimeout(() => setState("idle"), 2000);
    } catch {
      setState("error");
      setTimeout(() => setState("idle"), 2000);
    }
  };
  return (
    <button
      onClick={handleCopy}
      className={`flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-t2 transition-colors hover:text-t1 ${className}`}
    >
      {state === "copied" ? (
        <>
          <svg className="h-3.5 w-3.5 text-savings" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
          </svg>
          Copied
        </>
      ) : (
        <>
          <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" />
          </svg>
          Copy
        </>
      )}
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

// Kept as a no-op so the platform guides need no edits; a progress bar added noise.
function StepProgress() {
  return null;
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

const PLATFORMS = [
  {
    id: "python",
    label: "Python",
    badge: "pip",
    icon: <img src="/logos/python.svg" className="h-4 w-4" alt="" />,
  },
  {
    id: "javascript",
    label: "JavaScript",
    badge: "npm",
    icon: <img src="/logos/javascript.svg" className="h-4 w-4" alt="" />,
  },
  {
    id: "openclaw",
    label: "OpenClaw",
    badge: "no code",
    icon: <img src="/logos/openclaw.svg" className="h-4 w-4" alt="OpenClaw" />,
  },
  {
    id: "langchain",
    label: "LangChain",
    badge: "pip",
    icon: <img src="/logos/langchain-color.svg" className="h-4 w-4" alt="LangChain" />,
  },
  {
    id: "crewai",
    label: "CrewAI",
    badge: "pip",
    icon: <img src="/logos/crewai.svg" className="h-4 w-4" alt="CrewAI" />,
  },
  {
    id: "llamaindex",
    label: "LlamaIndex",
    badge: "pip",
    icon: <img src="/logos/llamaindex.svg" className="h-4 w-4" alt="LlamaIndex" />,
  },
  {
    id: "autogen",
    label: "AutoGen",
    badge: "pip",
    icon: <img src="/logos/autogen.svg" className="h-4 w-4 rounded-sm" alt="" />,
  },
  {
    id: "openai-agents",
    label: "OpenAI Agents",
    badge: "pip",
    icon: <img src="/logos/openai.svg" className="h-4 w-4 dark:invert" alt="" />,
  },
  {
    id: "anthropic-py",
    label: "Anthropic",
    badge: "pip",
    icon: <img src="/logos/anthropic.svg" className="h-4 w-4 dark:invert" alt="Anthropic" />,
  },
  {
    id: "anthropic-js",
    label: "Anthropic JS",
    badge: "npm",
    icon: <img src="/logos/anthropic.svg" className="h-4 w-4 dark:invert" alt="Anthropic" />,
  },
  {
    id: "hermes",
    label: "Hermes",
    badge: "plugin",
    icon: <img src="/logos/hermes.png" className="h-4 w-4" alt="Hermes" />,
  },
];

function PythonContent() {
  const install   = `pip install agentmetrics`;
  const configure = `import agentmetrics

agentmetrics.configure(base_url="http://localhost:8099")`;
  const track     = `@agentmetrics.track(agent_id="my-agent")
def my_agent(task: str) -> str:
    # your agent logic here
    return result`;
  const advanced  = `# Auto-capture tokens from OpenAI / Anthropic
agentmetrics.instrument()

# Name individual steps for granular tracing
async def my_agent(task):
    result = await agentmetrics.step("plan", plan_task, task)
    answer = await agentmetrics.step("execute", execute_plan, result)
    return answer`;

  return (
    <div className="space-y-0">
      <StepProgress current={4} total={4} />
      <Step number={1} title="Install the SDK">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Configure with your server URL">
        <CodeBlock code={configure} />
        <p className="text-xs text-t2">Replace <code className="text-accent">http://localhost:8099</code> with your AgentMetrics server URL if it's running elsewhere.</p>
      </Step>
      <Step number={3} title="Wrap your agent function">
        <CodeBlock code={track} />
        <p className="text-xs text-t2">Every call to <code className="text-accent">my_agent()</code> is now tracked: duration, status, cost, and errors.</p>
      </Step>
      <Step number={4} title="Optional: auto-capture tokens and trace steps">
        <CodeBlock code={advanced} />
      </Step>
    </div>
  );
}

function JavaScriptContent() {
  const install   = `npm install agentmetrics`;
  const configure = `import agentmetrics from "agentmetrics";

// Call once at startup
agentmetrics.configure({ baseUrl: "http://localhost:8099" });
agentmetrics.instrument(); // auto-captures OpenAI + Anthropic tokens`;
  const track     = `const myAgent = agentmetrics.track("my-agent", async (task) => {
  // your agent logic here
  return result;
});

// Then call normally. All runs are tracked
await myAgent(task);`;
  const esm       = `// TypeScript / ESM fully supported
import agentmetrics, { type TrackOptions } from "agentmetrics";`;

  return (
    <div className="space-y-0">
      <StepProgress current={4} total={4} />
      <Step number={1} title="Install the SDK">
        <CodeBlock code={install} />
        <p className="text-xs text-t2">Requires Node.js ≥ 18. Works with TypeScript, ESM, and CommonJS.</p>
      </Step>
      <Step number={2} title="Configure and instrument">
        <CodeBlock code={configure} />
        <p className="text-xs text-t2"><code className="text-accent">instrument()</code> monkey-patches the OpenAI and Anthropic SDKs to auto-capture token usage. No changes to your LLM calls needed.</p>
      </Step>
      <Step number={3} title="Wrap your agent function">
        <CodeBlock code={track} />
      </Step>
      <Step number={4} title="TypeScript support">
        <CodeBlock code={esm} />
      </Step>
    </div>
  );
}

function OpenClawContent() {
  const install     = `openclaw plugins install agentmetrics-openclaw`;
  const restart     = `openclaw gateway restart`;
  const verify      = `openclaw plugins list\n# Look for: AgentMetrics | agentmetrics | loaded | 0.3.0`;
  const envTemp     = `export AGENTMETRICS_BASE_URL=http://localhost:8099`;
  const envPermanent = `echo 'export AGENTMETRICS_BASE_URL=http://localhost:8099' >> ~/.bashrc\nsource ~/.bashrc`;
  const allowCli    = `openclaw config set plugins.allow '["agentmetrics"]'`;
  const allowFallback = `# If the CLI command above is not supported, edit directly:\n# /home/<user>/.openclaw/openclaw.json\n{\n  "plugins": {\n    "allow": ["agentmetrics"]\n  }\n}`;
  const agentConfig = `// In your agent's openclaw.json\n{\n  "name": "my-agent"\n}`;
  const optionalConfig = `// In your agent's openclaw.json — all fields optional\n{\n  "name": "my-agent",\n  "agentmetrics": {\n    "redactionMode": "strict",\n    "toolNameExport": "blocklist",\n    "redactToolNames": [],\n    "flushIntervalSeconds": 10,\n    "retryMaxAttempts": 5\n  }\n}`;
  const cliStatus   = `openclaw agentmetrics status\n# Shows: endpoint, sessions tracked, runs in flight\n\nopenclaw agentmetrics test\n# Sends a test event and confirms end-to-end delivery\n\nopenclaw agentmetrics tail\n# Streams the last N real-time activity events\n\nopenclaw agentmetrics flush\n# Force-flush the event queue immediately`;

  return (
    <div className="space-y-0">
      <StepProgress current={5} total={5} />

      <p className="mb-5 text-[13px] text-t2">No code changes. The plugin hooks into every session automatically.</p>

      <div className="mb-6 rounded-2xl border border-cost/25 bg-cost/[0.04] px-4 py-3">
        <p className="text-xs font-semibold text-cost">Upgrading from 0.2.x?</p>
        <p className="mt-1 text-xs text-t2">
          v0.3.0 removes the legacy hook path. If you previously installed <code className="text-accent">agentmetrics-openclaw</code> as both a plugin <em>and</em> a hook, remove the hook installation to avoid duplicate telemetry. Re-install the plugin only — no hook needed.
        </p>
      </div>

      <Step number={1} title="Install the plugin">
        <CodeBlock code={install} />
        <p className="text-xs text-t2">Requires OpenClaw ≥ 2026.3.2 and Node.js ≥ 22. This installs v0.3.0+.</p>
      </Step>

      <Step number={2} title="Restart the gateway">
        <CodeBlock code={restart} />
        <p className="text-xs text-t2">The plugin loads at gateway startup. A restart is required after install or update.</p>
      </Step>

      <Step number={3} title="Verify the plugin loaded">
        <CodeBlock code={verify} />
      </Step>

      <Step number={4} title="Set the server URL (permanent)">
        <CodeBlock code={envPermanent} />
        <p className="text-xs text-t2">Replace <code className="text-accent">http://localhost:8099</code> with your AgentMetrics server URL if it's running elsewhere. For a single session only, use:</p>
        <CodeBlock code={envTemp} />
        <p className="text-xs text-t2">The gateway must be restarted after setting the variable for the first time.</p>
      </Step>

      <Step number={5} title="Trust the plugin (silences install warnings)">
        <CodeBlock code={allowCli} />
        <p className="text-xs text-t2">
          Silences the <em>"plugins.allow is empty"</em> advisory and the <em>"dangerous code patterns"</em> scan. Run once; persists across updates.
        </p>
        <p className="text-xs text-t2 mt-2">If the CLI command isn't supported on your version, edit the file directly:</p>
        <CodeBlock code={allowFallback} />
      </Step>

      <div className="mt-6 rounded-2xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-4 space-y-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-t2">Agent name (recommended)</p>
        <p className="text-xs text-t2">The <code className="text-accent">name</code> field becomes the agent ID in your dashboard. Give each agent a distinct name if you run more than one.</p>
        <CodeBlock code={agentConfig} />
      </div>

      <div className="mt-4 rounded-2xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-4 space-y-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-t2">Optional configuration</p>
        <p className="text-xs text-t2">
          All telemetry is <strong className="text-t1">redacted by default</strong> (strict mode). Tool names and error snippets are scrubbed before leaving your machine. To see full detail during development, set <code className="text-accent">redactionMode: "debug"</code> — it auto-expires after 1 hour.
        </p>
        <CodeBlock code={optionalConfig} />
      </div>

      <div className="mt-4 rounded-2xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-4 space-y-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-t2">Observability CLI</p>
        <p className="text-xs text-t2">Use these commands to inspect the plugin's live state and verify delivery.</p>
        <CodeBlock code={cliStatus} />
      </div>

      <div className="mt-4 rounded-2xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-4 space-y-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-t2">Expected install warnings</p>
        <div className="space-y-2">
          <div>
            <p className="text-xs font-medium text-t1">"dangerous code patterns: Environment variable access combined with network send"</p>
            <p className="text-xs text-t2 mt-0.5">Safe to ignore. OpenClaw flags any plugin that reads env vars and makes network calls. The plugin reads your server URL from <code className="text-accent">AGENTMETRICS_BASE_URL</code> and sends telemetry to it. This is expected behaviour.</p>
          </div>
          <div>
            <p className="text-xs font-medium text-t1">"Plugin manifest id 'agentmetrics' differs from npm package name 'agentmetrics-openclaw'"</p>
            <p className="text-xs text-t2 mt-0.5">Not an error. Use <code className="text-accent">agentmetrics</code> (the manifest id, not the npm name) in <code className="text-accent">plugins.allow</code>.</p>
          </div>
        </div>
      </div>
    </div>
  );
}

function LangChainContent() {
  const install   = `pip install agentmetrics langchain`;
  const configure = `import agentmetrics
from langchain_openai import ChatOpenAI
from langchain.agents import AgentExecutor

agentmetrics.configure(base_url="http://localhost:8099")`;
  const track     = `@agentmetrics.track(agent_id="my-langchain-agent")
def run_agent(task: str) -> str:
    # Your LangChain chain or AgentExecutor call here
    return agent_executor.invoke({"input": task})["output"]`;
  const callback  = `# Auto-capture per-LLM-call tokens with the callback handler
from agentmetrics.integrations.langchain import AgentMetricsCallbackHandler

handler = AgentMetricsCallbackHandler()
llm = ChatOpenAI(callbacks=[handler])`;

  return (
    <div className="space-y-0">
      <StepProgress current={4} total={4} />
      <Step number={1} title="Install dependencies">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Configure AgentMetrics">
        <CodeBlock code={configure} />
      </Step>
      <Step number={3} title="Wrap your chain or agent">
        <CodeBlock code={track} />
        <p className="text-xs text-t2">The decorator tracks total duration, status, cost, and errors for every invocation of <code className="text-accent">run_agent()</code>.</p>
      </Step>
      <Step number={4} title="Optional: per-call token capture">
        <CodeBlock code={callback} />
        <p className="text-xs text-t2">The callback handler reports token counts for each individual LLM call inside the chain.</p>
      </Step>
    </div>
  );
}

function CrewAIContent() {
  const install   = `pip install agentmetrics crewai`;
  const configure = `import agentmetrics
from crewai import Agent, Task, Crew

agentmetrics.configure(base_url="http://localhost:8099")`;
  const track     = `@agentmetrics.track(agent_id="my-crew")
def run_crew(task_input: str) -> str:
    researcher = Agent(role="Researcher", goal="Find facts", backstory="...")
    task = Task(description=task_input, agent=researcher)
    crew = Crew(agents=[researcher], tasks=[task])
    return crew.kickoff()`;
  const multi     = `# Track multiple crews with distinct agent IDs
@agentmetrics.track(agent_id="research-crew")
def research(query): ...

@agentmetrics.track(agent_id="writing-crew")
def write(draft): ...`;

  return (
    <div className="space-y-0">
      <StepProgress current={4} total={4} />
      <Step number={1} title="Install dependencies">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Configure AgentMetrics">
        <CodeBlock code={configure} />
      </Step>
      <Step number={3} title="Wrap your crew kickoff">
        <CodeBlock code={track} />
        <p className="text-xs text-t2">Every <code className="text-accent">crew.kickoff()</code> is tracked as one run. Duration, status, cost, and errors are captured automatically.</p>
      </Step>
      <Step number={4} title="Tracking multiple crews">
        <CodeBlock code={multi} />
        <p className="text-xs text-t2">Give each crew a distinct <code className="text-accent">agent_id</code> to see them separately in your dashboard and compare performance.</p>
      </Step>
    </div>
  );
}

function LlamaIndexContent() {
  const install   = `pip install agentmetrics llama-index`;
  const configure = `import agentmetrics
from llama_index.core import Settings
from llama_index.core.callbacks import CallbackManager
from agentmetrics.integrations.llamaindex import AgentMetricsCallbackHandler

agentmetrics.configure(base_url="http://localhost:8099")

# Register globally — all LlamaIndex queries are tracked automatically
handler = AgentMetricsCallbackHandler(agent_id="my-llama-agent")
Settings.callback_manager = CallbackManager([handler])`;
  const query     = `from llama_index.core import VectorStoreIndex, SimpleDirectoryReader

# No changes needed here. AgentMetrics captures every query automatically
documents = SimpleDirectoryReader("data").load_data()
index = VectorStoreIndex.from_documents(documents)
query_engine = index.as_query_engine()
response = query_engine.query("What are the key findings?")`;
  const decorator = `# Or use the decorator to track a specific function
@agentmetrics.track(agent_id="my-llama-agent")
def run_query(question: str) -> str:
    return str(query_engine.query(question))`;

  return (
    <div className="space-y-0">
      <StepProgress current={4} total={4} />
      <Step number={1} title="Install dependencies">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Register the callback handler">
        <CodeBlock code={configure} />
        <p className="text-xs text-t2">The callback handler hooks into LlamaIndex's global <code className="text-accent">Settings</code> and captures latency, token usage, and errors for every query and retrieval.</p>
      </Step>
      <Step number={3} title="Run your index queries normally">
        <CodeBlock code={query} />
        <p className="text-xs text-t2">No changes to your existing query code. Every call to <code className="text-accent">query_engine.query()</code> is tracked automatically.</p>
      </Step>
      <Step number={4} title="Or track a specific function">
        <CodeBlock code={decorator} />
      </Step>
    </div>
  );
}

function AutoGenContent() {
  const install   = `pip install agentmetrics-autogen`;
  const configure = `from agentmetrics_autogen import AgentMetricsRunStream

tracker = AgentMetricsRunStream(
    agent_id="my-autogen-team",
    base_url="http://localhost:8099",
)`;
  const run       = `# Wrap team.run_stream() — no other changes needed
async with tracker.run(team, task="Analyze this dataset") as stream:
    async for event in stream:
        pass  # handle events as normal

tracker.flush()`;
  const multi     = `# Give each team a distinct agent_id to compare in the dashboard
research_tracker = AgentMetricsRunStream(agent_id="research-team", base_url="http://localhost:8099")
writing_tracker  = AgentMetricsRunStream(agent_id="writing-team",  base_url="http://localhost:8099")`;

  return (
    <div className="space-y-0">
      <StepProgress current={3} total={3} />
      <Step number={1} title="Install the package">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Create a tracker">
        <CodeBlock code={configure} />
      </Step>
      <Step number={3} title="Wrap your team.run_stream() call">
        <CodeBlock code={run} />
        <p className="text-xs text-t2">
          Intercepts <code className="text-accent">ToolCallRequestEvent</code>, <code className="text-accent">ToolCallExecutionEvent</code>, and <code className="text-accent">TaskResult</code>. A run summary is emitted to AgentMetrics on context exit.
        </p>
      </Step>
      <div className="mt-4 rounded-2xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-4 space-y-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-t2">Tracking multiple teams</p>
        <CodeBlock code={multi} />
      </div>
    </div>
  );
}

function OpenAIAgentsContent() {
  const install   = `pip install agentmetrics-openai-agents`;
  const configure = `from agents.tracing import add_trace_processor
from agentmetrics_openai_agents import AgentMetricsProcessor

# Register once at startup — covers all agents in the process
add_trace_processor(AgentMetricsProcessor(
    agent_id="my-openai-agent",
    base_url="http://localhost:8099",
))`;
  const run       = `from agents import Agent, Runner

my_agent = Agent(name="Research Agent", instructions="...")

# Run agents as normal — every trace is tracked automatically
result = await Runner.run(my_agent, "Summarize this document")`;

  return (
    <div className="space-y-0">
      <StepProgress current={3} total={3} />
      <p className="mb-5 text-[13px] text-t2">No code changes. The plugin hooks into every session automatically.</p>
      <Step number={1} title="Install the package">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Register the processor once at startup">
        <CodeBlock code={configure} />
        <p className="text-xs text-t2">
          Implements <code className="text-accent">TracingProcessor</code> from <code className="text-accent">agents.tracing</code>. Call <code className="text-accent">add_trace_processor()</code> before running any agents.
        </p>
      </Step>
      <Step number={3} title="Run your agents as normal">
        <CodeBlock code={run} />
        <p className="text-xs text-t2">Every agent trace emits one event when <code className="text-accent">on_trace_end</code> fires — cost, latency, token usage, tool calls, and errors are aggregated automatically.</p>
      </Step>
    </div>
  );
}

function AnthropicPyContent() {
  const install   = `pip install agentmetrics-anthropic`;
  const configure = `import anthropic
from agentmetrics_anthropic import AgentMetricsSessionTracker

client  = anthropic.Anthropic()
tracker = AgentMetricsSessionTracker(
    agent_id="my-claude-agent",
    base_url="http://localhost:8099",
)`;
  const sync      = `# Sync — auto-tracked, no changes inside the loop
with tracker.stream(client, session_id="sess_...") as stream:
    for event in stream:
        pass  # handle events as normal

tracker.flush()`;
  const async_code = `# Async
async with tracker.astream(client, session_id="sess_...") as stream:
    async for event in stream:
        pass

await tracker.flush()`;

  return (
    <div className="space-y-0">
      <StepProgress current={3} total={3} />
      <Step number={1} title="Install the package">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Create a tracker">
        <CodeBlock code={configure} />
      </Step>
      <Step number={3} title="Stream your session">
        <CodeBlock code={sync} />
        <p className="text-xs text-t2">A run summary is emitted automatically when <code className="text-accent">session.status_terminated</code> is received. Async usage:</p>
        <CodeBlock code={async_code} />
      </Step>
    </div>
  );
}

function AnthropicJsContent() {
  const install   = `npm install agentmetrics-anthropic`;
  const configure = `import Anthropic from "@anthropic-ai/sdk";
import { AgentMetricsSessionTracker } from "agentmetrics-anthropic";

const client  = new Anthropic();
const tracker = new AgentMetricsSessionTracker({
  agentId: "my-claude-agent",
  baseUrl: "http://localhost:8099",
});`;
  const wrap      = `// Wrap an existing event stream
const rawStream = client.beta.sessions.events.stream("sess_...");
const tracked   = tracker.wrap(rawStream, "sess_...");

for await (const event of tracked) {
  // events pass through unchanged — metrics emitted on session end
}`;
  const helper    = `// Or use the higher-level track() helper
await tracker.track(client, "sess_...", async (stream) => {
  for await (const event of stream) {
    // handle events
  }
});`;

  return (
    <div className="space-y-0">
      <StepProgress current={3} total={3} />
      <Step number={1} title="Install the package">
        <CodeBlock code={install} />
      </Step>
      <Step number={2} title="Create a tracker and wrap your session stream">
        <CodeBlock code={configure} />
        <CodeBlock code={wrap} />
      </Step>
      <Step number={3} title="Or use the track() helper">
        <CodeBlock code={helper} />
        <p className="text-xs text-t2">Opens the session stream, wraps it with tracking, and emits a run summary on completion or error. All session events pass through unchanged.</p>
      </Step>
    </div>
  );
}

function HermesContent() {
  const install = `# from a checkout of the AgentMetrics repo
mkdir -p ~/.hermes/plugins
cp -r packages/integrations/hermes/agentmetrics_hermes ~/.hermes/plugins/agentmetrics`;
  const config = `# ~/.hermes/config.yaml
plugins:
  enabled:
    - agentmetrics
  agentmetrics:
    endpoint: http://localhost:8099
    api_key: am_your_key
    agent_id: my-agent        # optional, defaults to "hermes"
    capture_content: false    # true also sends prompts, answers and tool arguments (secrets scrubbed)`;
  const restart = `hermes gateway restart   # or restart the CLI session
hermes plugins list      # agentmetrics should show as enabled`;

  return (
    <div className="space-y-0">
      <p className="mb-5 text-[13px] text-t2">Each turn becomes one run with a step for every model request, tool call and subagent. Nothing to install in Hermes's environment.</p>
      <Step number={1} title="Add the plugin">
        <CodeBlock code={install} />
        <p className="text-xs text-t2">It is a plain plugin directory (<code className="text-accent">plugin.yaml</code> plus Python), so no <code className="text-accent">pip install</code> is needed. A pip package that declares the <code className="text-accent">hermes_agent.plugins</code> entry point also works.</p>
      </Step>
      <Step number={2} title="Enable it and point it at your server">
        <CodeBlock code={config} />
        <p className="text-xs text-t2">General plugins stay off until they are listed under <code className="text-accent">plugins.enabled</code>. <code className="text-accent">AGENTMETRICS_URL</code>, <code className="text-accent">AGENTMETRICS_API_KEY</code> and <code className="text-accent">AGENTMETRICS_AGENT_ID</code> override the file.</p>
      </Step>
      <Step number={3} title="Restart and talk to your agent">
        <CodeBlock code={restart} />
        <p className="text-xs text-t2">The run appears under Traces within a few seconds.</p>
      </Step>
    </div>
  );
}

export default function IntegrationsPage() {
  const [platform, setPlatform] = useState("python");

  return (
    <AppLayout>
      <Seo
        title="Integrations | AgentMetrics"
        description="Connect your AI agents to AgentMetrics with Python, JavaScript, or OpenClaw."
        path="/connect"
        app
        robots="noindex,nofollow"
      />

      <div className="mx-auto flex max-w-4xl flex-col gap-4 px-4 py-6 sm:px-6">
        <PageHeader title="Integrations" />

        <Card pad={false}>
          <div className="overflow-x-auto border-b border-[var(--border)]">
            <div className="flex min-w-max items-center gap-0.5 p-1.5">
              {PLATFORMS.map((p) => (
                <button
                  key={p.id}
                  onClick={() => setPlatform(p.id)}
                  className={`flex items-center gap-2 rounded-md px-2.5 py-1.5 text-[13px] font-medium transition-colors ${
                    platform === p.id ? "bg-[var(--surface-2)] text-t1" : "text-t2 hover:text-t1"
                  }`}
                >
                  {p.icon}
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          <div className="p-5">
            {platform === "python" && <PythonContent />}
            {platform === "javascript" && <JavaScriptContent />}
            {platform === "openclaw" && <OpenClawContent />}
            {platform === "langchain" && <LangChainContent />}
            {platform === "crewai" && <CrewAIContent />}
            {platform === "llamaindex" && <LlamaIndexContent />}
            {platform === "autogen" && <AutoGenContent />}
            {platform === "openai-agents" && <OpenAIAgentsContent />}
            {platform === "anthropic-py" && <AnthropicPyContent />}
            {platform === "anthropic-js" && <AnthropicJsContent />}
            {platform === "hermes" && <HermesContent />}
          </div>
        </Card>
      </div>
    </AppLayout>
  );
}
