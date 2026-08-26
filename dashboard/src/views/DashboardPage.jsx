import { useMemo } from "react";
import { Link } from "react-router-dom";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import { useLiveDashboardData } from "../hooks/useLiveDashboardData";
import { useNowTick } from "../hooks/useNowTick";
import { agentDisplayName, timeSince } from "../lib/helpers";

function fmtMoney(value) {
  if (!value) return "$0.00";
  if (value < 0.01) return `$${value.toFixed(3)}`;
  return `$${value.toFixed(2)}`;
}

function healthBadge(rate) {
  if (rate >= 95) return { label: "Healthy", tone: "text-accent bg-accent/10 border-accent/20" };
  if (rate >= 80) return { label: "Watch", tone: "text-yellow-300 bg-yellow-300/10 border-yellow-300/20" };
  return { label: "Critical", tone: "text-red-300 bg-red-300/10 border-red-300/20" };
}

function Metric({ label, value, hint, hintHref, className = "", valueClassName = "text-[28px]", hintClassName = "text-sm" }) {
  return (
    <div className={`cursor-default rounded-sm border border-[var(--border)] bg-[var(--surface)] px-5 py-4 ${className}`}>
      <div className="text-[11px] uppercase tracking-[0.18em] text-[var(--text-3)]">{label}</div>
      <div className={`mt-3 font-semibold tracking-tight text-[var(--text-1)] ${valueClassName}`}>{value}</div>
      {hint ? (
        hintHref ? (
          <Link
            to={hintHref}
            className={`mt-1 inline-flex text-[var(--text-2)] transition-colors hover:text-[var(--text-1)] ${hintClassName}`}
          >
            {hint}
          </Link>
        ) : (
          <div className={`mt-1 text-[var(--text-2)] ${hintClassName}`}>{hint}</div>
        )
      ) : null}
    </div>
  );
}

export default function DashboardPage() {
  const now = useNowTick(1000);
  const { loading, agents, namesMap, monthly, fleetHealth } = useLiveDashboardData({
    includeMonthly: true,
    includeFleetHealth: true,
  });

  const totals = useMemo(() => {
    const totalRuns = agents.reduce((sum, agent) => sum + Number(agent.total_calls || 0), 0);
    const totalFailed = agents.reduce((sum, agent) => sum + Number(agent.failed || 0), 0);
    const totalCost = Number(monthly?.all_time?.total_cost_usd ?? monthly?.alltime?.total_cost_usd ?? agents.reduce((sum, agent) => sum + Number(agent.total_cost || 0), 0));
    return { totalRuns, totalFailed, totalCost };
  }, [agents, monthly]);

  const aggregateSuccessRate = useMemo(() => {
    const successful = agents.reduce((sum, agent) => sum + Number(agent.successful || 0), 0);
    const total = agents.reduce((sum, agent) => sum + Number(agent.total_calls || 0), 0);
    return total ? (successful / total) * 100 : 0;
  }, [agents]);

  const topAgents = [...agents].sort((a, b) => b.total_cost - a.total_cost).slice(0, 5);

  return (
    <AppLayout>
      <Seo title="Overview | AgentMetrics" description="AgentMetrics overview dashboard." path="/dashboard" app robots="noindex,nofollow" />

      <div className="px-5 py-5 sm:px-7 lg:px-10 lg:py-6">
        <div className="mb-6">
          <div>
            <h1 className="text-[34px] font-semibold tracking-tight text-[var(--text-1)]">Overview</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[var(--text-2)]">
              A snapshot of agent health, activity, and cost.
            </p>
          </div>
        </div>

        <section className="grid gap-4 xl:grid-cols-3">
          <Metric
            label="Agents health"
            value={loading ? "…" : `${aggregateSuccessRate.toFixed(1)}%`}
            hint={`${fleetHealth?.healthy_count ?? 0} healthy ${(fleetHealth?.healthy_count ?? 0) === 1 ? "agent" : "agents"}`}
            hintHref="/agents"
            className="min-h-[152px]"
            valueClassName="text-[34px]"
            hintClassName="text-[15px]"
          />
          <Metric
            label="Total runs"
            value={loading ? "…" : totals.totalRuns.toLocaleString()}
            hint={`${totals.totalFailed.toLocaleString()} failed`}
            hintHref="/activity?filter=failed"
            className="min-h-[152px]"
            valueClassName="text-[26px]"
          />
          <Metric
            label="All-time spend"
            value={loading ? "…" : fmtMoney(totals.totalCost)}
            hint="View spend breakdown"
            hintHref="/cost"
            className="min-h-[152px]"
            valueClassName="text-[26px]"
          />
        </section>

        <section className="mt-6 grid gap-6 xl:grid-cols-[1.3fr,0.7fr]">
          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)]">
            <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-4">
              <div>
                <h2 className="text-lg font-medium text-[var(--text-1)]">Top agents</h2>
                <p className="text-sm text-[var(--text-3)]">Sorted by total spend</p>
              </div>
              <Link to="/agents" className="text-sm text-[var(--text-2)] transition-colors hover:text-[var(--text-1)]">View all</Link>
            </div>

            <div>
              {topAgents.length ? topAgents.map((agent) => {
                const badge = healthBadge(agent.success_rate || 0);
                return (
                  <Link
                    key={agent.agent_id}
                    to={`/agents/${encodeURIComponent(agent.agent_id)}`}
                    className="grid gap-3 border-b border-[var(--border)] px-5 py-4 transition-colors last:border-b-0 hover:bg-[var(--surface-2)]/70 lg:grid-cols-[1.5fr,0.8fr,0.8fr,0.7fr] lg:items-center"
                  >
                    <div className="min-w-0">
                      <div className="truncate text-base font-medium text-[var(--text-1)]">{agentDisplayName(agent.agent_id, namesMap)}</div>
                      <div className="mt-1 text-sm text-[var(--text-3)]">{agent.last_seen ? `Last event ${timeSince(agent.last_seen, now)}` : "No recent activity"}</div>
                    </div>
                    <div className="text-sm text-[var(--text-2)]">{agent.total_calls.toLocaleString()} runs</div>
                    <div className="text-sm text-[var(--text-2)]">{fmtMoney(agent.total_cost)}</div>
                    <div>
                      <span className={`inline-flex rounded-full border px-2.5 py-1 text-xs ${badge.tone}`}>{badge.label}</span>
                    </div>
                  </Link>
                );
              }) : (
                <div className="px-5 py-10 text-sm text-[var(--text-3)]">No agents recorded yet.</div>
              )}
            </div>
          </div>

          <div className="space-y-6">
            <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] p-5">
              <div className="text-[11px] uppercase tracking-[0.18em] text-[var(--text-3)]">Health snapshot</div>
              <div className="mt-6 space-y-4">
                {[
                  { label: "Healthy", value: fleetHealth?.healthy_count ?? 0, tone: "bg-accent" },
                  { label: "Degraded", value: fleetHealth?.degraded_count ?? 0, tone: "bg-yellow-300" },
                  { label: "Critical", value: fleetHealth?.critical_count ?? 0, tone: "bg-red-300" },
                ].map((item) => (
                  <div key={item.label} className="flex items-center justify-between text-sm">
                    <div className="flex items-center gap-3 text-[var(--text-2)]">
                      <span className={`inline-flex h-2.5 w-2.5 rounded-full ${item.tone}`} />
                      {item.label}
                    </div>
                    <span className="text-[var(--text-1)]">{item.value}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] p-5">
              <div className="text-[11px] uppercase tracking-[0.18em] text-[var(--text-3)]">Workspace summary</div>
              <dl className="mt-5 space-y-4 text-sm">
                <div className="flex items-center justify-between gap-4">
                  <dt className="text-[var(--text-2)]">This month</dt>
                  <dd className="text-[var(--text-1)]">{fmtMoney(monthly?.this_month?.total_cost_usd ?? 0)}</dd>
                </div>
                <div className="flex items-center justify-between gap-4">
                  <dt className="text-[var(--text-2)]">Events this month</dt>
                  <dd className="text-[var(--text-1)]">{(monthly?.this_month?.event_count ?? 0).toLocaleString()}</dd>
                </div>
              </dl>
            </div>
          </div>
        </section>
      </div>
    </AppLayout>
  );
}
