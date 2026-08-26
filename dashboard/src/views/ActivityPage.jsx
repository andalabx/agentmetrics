import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import { getAgents, getAgentNames, getAgentRuns } from "../api/agents";
import { openActivityStream } from "../api/stream";
import { agentDisplayName } from "../lib/helpers";

const SAMPLE_AGENT_LIMIT = 5;
const SAMPLE_RUN_LIMIT = 10;

function fmtMoney(value) {
  if (!value) return "$0.00";
  if (value < 0.01) return `$${value.toFixed(3)}`;
  return `$${value.toFixed(2)}`;
}

function eventDescriptor(event) {
  const type = event.type || "run";
  const data = event.data || {};
  if (type === "run_end") return { label: data.error ? "Run failed" : "Run completed", tone: data.error ? "error" : "success" };
  if (type === "run_start") return { label: "Run started", tone: "neutral" };
  if (type === "tool_end") return { label: data.error ? "Tool failed" : `Tool ${data.tool_name || "completed"}`, tone: data.error ? "error" : "success" };
  if (type === "llm_end") return { label: data.error ? "LLM call failed" : "LLM response returned", tone: data.error ? "error" : "success" };
  if (type === "gateway_start") return { label: "Gateway started", tone: "neutral" };
  if (type === "gateway_stop") return { label: "Gateway stopped", tone: "error" };
  return { label: type.replace(/_/g, " "), tone: "neutral" };
}

function toneClass(tone) {
  if (tone === "success") return "text-accent bg-accent/10 border-accent/20";
  if (tone === "error") return "text-red-300 bg-red-300/10 border-red-300/20";
  return "text-[var(--text-2)] bg-[var(--surface-2)] border-[var(--border)]";
}

function formatTime(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function fromRun(agentId, run) {
  return {
    id: `${run.trace_id}-${run.timestamp}`,
    ts: run.timestamp,
    agent_id: agentId,
    type: "run_end",
    data: {
      error: run.status !== "success" ? run.error_message || true : null,
      cost_usd: run.cost_usd,
      duration_ms: run.duration_ms,
      model: run.model,
    },
  };
}

export default function ActivityPage() {
  const [searchParams] = useSearchParams();
  const [loading, setLoading] = useState(true);
  const [namesMap, setNamesMap] = useState({});
  const [seedEvents, setSeedEvents] = useState([]);
  const [liveEvents, setLiveEvents] = useState([]);
  const [connection, setConnection] = useState("reconnecting");
  const filter = searchParams.get("filter") || "all";

  useEffect(() => {
    let cancelled = false;

    async function loadSeed() {
      setLoading(true);
      try {
        const [agentsRes, namesRes] = await Promise.allSettled([getAgents(), getAgentNames()]);
        const agents = agentsRes.status === "fulfilled" ? (agentsRes.value.data?.agents ?? agentsRes.value.data ?? []) : [];
        const names = namesRes.status === "fulfilled" ? (namesRes.value.data ?? {}) : {};

        const runResults = await Promise.allSettled(
          agents.slice(0, SAMPLE_AGENT_LIMIT).map((agent) => getAgentRuns(agent.agent_id, { limit: SAMPLE_RUN_LIMIT, offset: 0 }))
        );

        if (cancelled) return;
        setNamesMap(names);

        const runs = runResults.flatMap((result, index) => {
          if (result.status !== "fulfilled") return [];
          const agent = agents[index];
          const list = result.value.data?.runs ?? result.value.data ?? [];
          return list.map((run) => fromRun(agent.agent_id, run));
        });

        runs.sort((a, b) => new Date(b.ts) - new Date(a.ts));
        setSeedEvents(runs.slice(0, 40));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    loadSeed();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const stream = openActivityStream(
      (event) => {
        if (["dashboard_update", "alert_event", "alert_rule_update"].includes(event?.type)) return;
        setLiveEvents((prev) => [event, ...prev].slice(0, 60));
      },
      () => {},
      (status) => setConnection(status)
    );

    return () => stream.cleanup();
  }, []);

  const rows = useMemo(() => {
    const merged = [...liveEvents, ...seedEvents];
    const seen = new Set();
    const unique = [];
    for (const item of merged) {
      const key = item.id || `${item.agent_id}-${item.type}-${item.ts}-${JSON.stringify(item.data || {})}`;
      if (seen.has(key)) continue;
      seen.add(key);
      unique.push(item);
    }
    return unique.sort((a, b) => new Date(b.ts) - new Date(a.ts));
  }, [liveEvents, seedEvents]);

  const filteredRows = useMemo(() => {
    if (filter !== "failed") return rows;
    return rows.filter((item) => eventDescriptor(item).tone === "error");
  }, [filter, rows]);

  const todayCount = filteredRows.filter((item) => new Date(item.ts).toDateString() === new Date().toDateString()).length;
  const liveCount = liveEvents.length;

  return (
    <AppLayout>
      <Seo title="Activity | AgentMetrics" description="Recent agent activity." path="/activity" app robots="noindex,nofollow" />

      <div className="px-5 py-5 sm:px-7 lg:px-10 lg:py-6">
        <div className="mb-6 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <h1 className="text-[34px] font-semibold tracking-tight text-[var(--text-1)]">Activity</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[var(--text-2)]">A realtime feed of live events plus a recent sampled history from up to {SAMPLE_AGENT_LIMIT} agents.</p>
          </div>
          <div className="flex items-center gap-3 text-sm text-[var(--text-2)]">
            {filter === "failed" ? (
              <Link to="/activity" className="inline-flex items-center rounded-full border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-[var(--text-2)] transition-colors hover:text-[var(--text-1)]">
                Failed only
              </Link>
            ) : null}
            <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-2 ${connection === "connected" ? "border-accent/20 bg-accent/10 text-accent" : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"}`}>
              <span className={`inline-flex h-2 w-2 rounded-full ${connection === "connected" ? "bg-accent" : "bg-[var(--text-3)]"}`} />
              {connection === "connected" ? "Live" : "Reconnecting"}
            </span>
          </div>
        </div>

        <section className="grid gap-4 md:grid-cols-3">
          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-4 py-3">
            <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">Events loaded</div>
            <div className="mt-2 text-2xl font-semibold text-[var(--text-1)]">{loading ? "…" : filteredRows.length.toLocaleString()}</div>
            <div className="mt-1 text-sm text-[var(--text-2)]">{filter === "failed" ? "Failed events only" : "Live feed plus sampled history"}</div>
          </div>
          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-4 py-3">
            <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">Today</div>
            <div className="mt-2 text-2xl font-semibold text-[var(--text-1)]">{todayCount.toLocaleString()}</div>
            <div className="mt-1 text-sm text-[var(--text-2)]">From the currently loaded sample</div>
          </div>
          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-4 py-3">
            <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">Live buffer</div>
            <div className="mt-2 text-2xl font-semibold text-[var(--text-1)]">{liveCount.toLocaleString()}</div>
            <div className="mt-1 text-sm text-[var(--text-2)]">Realtime stream events</div>
          </div>
        </section>

        <section className="mt-6 rounded-sm border border-[var(--border)] bg-[var(--surface)]">
          <div className="hidden grid-cols-[0.8fr,1.2fr,1.6fr,0.8fr,0.7fr] gap-3 border-b border-[var(--border)] px-5 py-3 text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)] lg:grid">
            <div>Time</div>
            <div>Agent</div>
            <div>Event</div>
            <div>Model / Cost</div>
            <div>Status</div>
          </div>

          <div>
            {filteredRows.length ? filteredRows.map((event) => {
              const descriptor = eventDescriptor(event);
              const model = event.data?.model || "—";
              const cost = event.data?.cost_usd != null ? fmtMoney(Number(event.data.cost_usd || 0)) : null;
              return (
                <div key={event.id || `${event.agent_id}-${event.ts}-${event.type}`} className="grid gap-3 border-b border-[var(--border)] px-5 py-4 last:border-b-0 lg:grid-cols-[0.8fr,1.2fr,1.6fr,0.8fr,0.7fr] lg:items-center">
                  <div className="text-sm text-[var(--text-2)]">{formatTime(event.ts)}</div>
                  <div className="min-w-0 text-sm text-[var(--text-1)]">{agentDisplayName(event.agent_id || "unknown", namesMap)}</div>
                  <div>
                    <div className="text-sm text-[var(--text-1)]">{descriptor.label}</div>
                    <div className="mt-1 text-sm text-[var(--text-3)]">{event.type?.replace(/_/g, " ")}</div>
                  </div>
                  <div className="text-sm text-[var(--text-2)]">{model}{cost ? ` · ${cost}` : ""}</div>
                  <div>
                    <span className={`inline-flex rounded-full border px-2.5 py-1 text-xs ${toneClass(descriptor.tone)}`}>{descriptor.tone}</span>
                  </div>
                </div>
              );
            }) : (
              <div className="px-5 py-10 text-sm text-[var(--text-3)]">{filter === "failed" ? "No failed activity in the current feed or sample." : "No activity has been recorded yet."}</div>
            )}
          </div>
        </section>
      </div>
    </AppLayout>
  );
}
