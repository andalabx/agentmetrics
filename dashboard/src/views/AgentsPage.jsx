import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import { useLiveDashboardData } from "../hooks/useLiveDashboardData";
import { useNowTick } from "../hooks/useNowTick";
import { agentDisplayName, timeSince } from "../lib/helpers";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "healthy", label: "Healthy" },
  { id: "watch", label: "Watch" },
  { id: "critical", label: "Critical" },
];

function fmtMoney(value) {
  if (!value) return "$0.00";
  if (value < 0.01) return `$${value.toFixed(3)}`;
  return `$${value.toFixed(2)}`;
}

function getState(rate) {
  if (rate >= 95) return { id: "healthy", label: "Healthy", tone: "text-accent bg-accent/10 border-accent/20" };
  if (rate >= 80) return { id: "watch", label: "Watch", tone: "text-yellow-300 bg-yellow-300/10 border-yellow-300/20" };
  return { id: "critical", label: "Critical", tone: "text-red-300 bg-red-300/10 border-red-300/20" };
}

function HeaderStat({ label, value }) {
  return (
    <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-4 py-3">
      <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">{label}</div>
      <div className="mt-2 text-2xl font-semibold text-[var(--text-1)]">{value}</div>
    </div>
  );
}

export default function AgentsPage() {
  const now = useNowTick(1000);
  const { agentId } = useParams();
  const selectedId = agentId ? decodeURIComponent(agentId) : null;
  const { loading, agents, namesMap } = useLiveDashboardData();
  const [filter, setFilter] = useState("all");

  const counts = useMemo(() => {
    const stats = { all: agents.length, healthy: 0, watch: 0, critical: 0 };
    for (const agent of agents) stats[getState(agent.success_rate || 0).id] += 1;
    return stats;
  }, [agents]);

  const filtered = useMemo(() => {
    const list = [...agents].sort((a, b) => b.total_cost - a.total_cost);
    if (filter === "all") return list;
    return list.filter((agent) => getState(agent.success_rate || 0).id === filter);
  }, [agents, filter]);

  const totalRuns = agents.reduce((sum, agent) => sum + Number(agent.total_calls || 0), 0);
  const totalSpend = agents.reduce((sum, agent) => sum + Number(agent.total_cost || 0), 0);

  return (
    <AppLayout>
      <Seo title="Agents | AgentMetrics" description="Tracked agents in AgentMetrics." path="/agents" app robots="noindex,nofollow" />

      <div className="px-5 py-5 sm:px-7 lg:px-10 lg:py-6">
        <div className="mb-6 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <h1 className="text-[34px] font-semibold tracking-tight text-[var(--text-1)]">Agents</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[var(--text-2)]">Track reliability, run volume, and spend for every monitored agent.</p>
          </div>
          <div className="text-sm text-[var(--text-3)]">{agents.length} agents tracked</div>
        </div>

        <section className="grid gap-4 md:grid-cols-3">
          <HeaderStat label="Tracked agents" value={loading ? "…" : agents.length.toLocaleString()} />
          <HeaderStat label="Total runs" value={loading ? "…" : totalRuns.toLocaleString()} />
          <HeaderStat label="Total spend" value={loading ? "…" : fmtMoney(totalSpend)} />
        </section>

        <section className="mt-6 rounded-sm border border-[var(--border)] bg-[var(--surface)]">
          <div className="flex flex-col gap-4 border-b border-[var(--border)] px-5 py-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap gap-2">
              {FILTERS.map((item) => {
                const active = filter === item.id;
                return (
                  <button
                    key={item.id}
                    onClick={() => setFilter(item.id)}
                    className={`rounded-full px-4 py-2 text-sm transition-colors ${active ? "bg-[var(--surface-2)] text-[var(--text-1)]" : "text-[var(--text-2)] hover:text-[var(--text-1)]"}`}
                  >
                    {item.label} <span className="ml-1 text-[var(--text-3)]">{counts[item.id]}</span>
                  </button>
                );
              })}
            </div>
            <div className="text-sm text-[var(--text-3)]">Sorted by spend</div>
          </div>

          <div className="hidden grid-cols-[1.5fr,0.8fr,0.8fr,0.8fr,0.7fr] gap-3 border-b border-[var(--border)] px-5 py-3 text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)] lg:grid">
            <div>Agent</div>
            <div>Runs</div>
            <div>Success</div>
            <div>Spend</div>
            <div>Status</div>
          </div>

          <div>
            {filtered.length ? filtered.map((agent) => {
              const state = getState(agent.success_rate || 0);
              const isSelected = selectedId === agent.agent_id;
              return (
                <Link
                  key={agent.agent_id}
                  to={`/agents/${encodeURIComponent(agent.agent_id)}`}
                  className={`grid gap-3 border-b border-[var(--border)] px-5 py-4 transition-colors last:border-b-0 hover:bg-[var(--surface-2)]/70 lg:grid-cols-[1.5fr,0.8fr,0.8fr,0.8fr,0.7fr] lg:items-center ${isSelected ? "bg-[var(--surface-2)]/70" : ""}`}
                >
                  <div className="min-w-0">
                    <div className="truncate text-base font-medium text-[var(--text-1)]">{agentDisplayName(agent.agent_id, namesMap)}</div>
                    <div className="mt-1 text-sm text-[var(--text-3)]">{agent.last_seen ? `Last event ${timeSince(agent.last_seen, now)}` : "No recent activity"}</div>
                  </div>
                  <div className="text-sm text-[var(--text-2)]">{agent.total_calls.toLocaleString()}</div>
                  <div className="text-sm text-[var(--text-2)]">{Math.round(agent.success_rate || 0)}%</div>
                  <div className="text-sm text-[var(--text-2)]">{fmtMoney(agent.total_cost)}</div>
                  <div>
                    <span className={`inline-flex rounded-full border px-2.5 py-1 text-xs ${state.tone}`}>{state.label}</span>
                  </div>
                </Link>
              );
            }) : (
              <div className="px-5 py-10 text-sm text-[var(--text-3)]">No agents match this filter.</div>
            )}
          </div>
        </section>
      </div>
    </AppLayout>
  );
}
