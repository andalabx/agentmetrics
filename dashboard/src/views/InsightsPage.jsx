import { useMemo } from "react";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import { agentDisplayName } from "../lib/helpers";
import { useLiveCostData } from "../hooks/useLiveCostData";

function fmtMoney(value) {
  if (!value) return "$0.00";
  if (value < 0.01) return `$${value.toFixed(3)}`;
  return `$${value.toFixed(2)}`;
}

function dayLabel(dateString) {
  const date = new Date(dateString);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleDateString([], { weekday: "short" });
}

function aggregateModels(runs) {
  const map = new Map();
  for (const run of runs) {
    const key = run.model || "Unknown";
    const current = map.get(key) || { model: key, calls: 0, spend: 0, success: 0 };
    current.calls += 1;
    current.spend += Number(run.cost_usd || 0);
    if (run.status === "success") current.success += 1;
    map.set(key, current);
  }
  return [...map.values()]
    .map((item) => ({ ...item, successRate: item.calls ? Math.round((item.success / item.calls) * 100) : 0 }))
    .sort((a, b) => b.spend - a.spend);
}

function Stat({ label, value, hint }) {
  return (
    <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-5 py-4">
      <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">{label}</div>
      <div className="mt-3 text-[28px] font-semibold tracking-tight text-[var(--text-1)]">{value}</div>
      {hint ? <div className="mt-1 text-sm text-[var(--text-2)]">{hint}</div> : null}
    </div>
  );
}

export default function InsightsPage() {
  const { loading, agents, namesMap, monthly, dailyCost, runs, totals, connection } = useLiveCostData();

  const spendByAgent = useMemo(() => {
    const sorted = [...agents].sort((a, b) => Number(b.total_cost || 0) - Number(a.total_cost || 0));
    const max = sorted[0]?.total_cost || 1;
    return sorted.map((agent) => ({
      agent,
      width: `${Math.max(8, (Number(agent.total_cost || 0) / max) * 100)}%`,
    }));
  }, [agents]);

  const modelRows = useMemo(() => aggregateModels(runs).slice(0, 6), [runs]);
  const weekRows = useMemo(() => {
    const source = dailyCost;
    const max = Math.max(...source.map((row) => Number(row.cost_usd || 0)), 1);
    return source.map((row) => ({
      ...row,
      label: dayLabel(row.date),
      height: `${Math.max(12, (Number(row.cost_usd || 0) / max) * 100)}%`,
    }));
  }, [dailyCost]);

  return (
    <AppLayout>
      <Seo title="Cost | AgentMetrics" description="Cost and spend insights." path="/cost" app robots="noindex,nofollow" />

      <div className="px-5 py-5 sm:px-7 lg:px-10 lg:py-6">
        <div className="mb-6 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <h1 className="text-[34px] font-semibold tracking-tight text-[var(--text-1)]">Cost</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[var(--text-2)]">Monitor workspace spend totals, live 7 day spend, and model breakdowns from real workspace runs.</p>
          </div>
          <div className="flex items-center gap-3 text-sm text-[var(--text-3)]">
            <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-2 ${connection === "connected" ? "border-accent/20 bg-accent/10 text-accent" : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"}`}>
              <span className={`inline-flex h-2 w-2 rounded-full ${connection === "connected" ? "bg-accent" : "bg-[var(--text-3)]"}`} />
              {connection === "connected" ? "Live" : "Reconnecting"}
            </span>
          </div>
        </div>

        <section className="grid gap-4 xl:grid-cols-4 md:grid-cols-2">
          <Stat label="All-time spend" value={loading ? "…" : fmtMoney(totals.totalSpend)} hint="Across all tracked agents" />
          <Stat label="This month" value={loading ? "…" : fmtMoney(totals.monthSpend)} hint={`${monthly?.this_month?.event_count ?? 0} events`} />
          <Stat label="Avg per run" value={loading ? "…" : fmtMoney(totals.avgPerRun)} hint={`${totals.totalRuns.toLocaleString()} runs`} />
          <Stat label="Top spender" value={totals.topAgent ? agentDisplayName(totals.topAgent.agent_id, namesMap) : "—"} hint={totals.topAgent ? fmtMoney(totals.topAgent.total_cost) : "No spend yet"} />
        </section>

        <section className="mt-6 grid gap-6 xl:grid-cols-[1fr,0.9fr]">
          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] p-5">
            <div className="mb-5 flex items-center justify-between">
              <div>
                <h2 className="text-lg font-medium text-[var(--text-1)]">Spend by agent</h2>
                <p className="text-sm text-[var(--text-3)]">Top agents by total recorded spend</p>
              </div>
            </div>
            <div className="space-y-4">
              {spendByAgent.length ? spendByAgent.map(({ agent, width }) => (
                <div key={agent.agent_id}>
                  <div className="mb-2 flex items-center justify-between gap-4 text-sm">
                    <div className="truncate text-[var(--text-1)]">{agentDisplayName(agent.agent_id, namesMap)}</div>
                    <div className="text-[var(--text-2)]">{fmtMoney(agent.total_cost)}</div>
                  </div>
                  <div className="h-2 w-full rounded-full bg-[var(--surface-2)]">
                    <div className="h-2 rounded-full bg-accent" style={{ width }} />
                  </div>
                </div>
              )) : <div className="text-sm text-[var(--text-3)]">No spend data yet.</div>}
            </div>
          </div>

          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] p-5">
            <div>
              <h2 className="text-lg font-medium text-[var(--text-1)]">7 day spend</h2>
              <p className="text-sm text-[var(--text-3)]">Live workspace totals</p>
            </div>
            <div className="mt-8 flex h-[220px] items-end justify-between gap-3">
              {weekRows.length ? weekRows.map((row) => (
                <div key={row.date} className="flex flex-1 flex-col items-center gap-3">
                  <div className="flex h-[170px] w-full items-end rounded-sm bg-[var(--surface-2)] p-2">
                    <div className="w-full rounded-sm bg-accent" style={{ height: row.height }} />
                  </div>
                  <div className="text-center text-xs text-[var(--text-2)]">
                    <div>{row.label}</div>
                    <div className="mt-1 text-[var(--text-3)]">{fmtMoney(Number(row.cost_usd || 0))}</div>
                  </div>
                </div>
              )) : <div className="text-sm text-[var(--text-3)]">No 7-day spend data yet.</div>}
            </div>
          </div>
        </section>

        <section className="mt-6 rounded-sm border border-[var(--border)] bg-[var(--surface)]">
          <div className="border-b border-[var(--border)] px-5 py-4">
            <h2 className="text-lg font-medium text-[var(--text-1)]">By model</h2>
            <p className="text-sm text-[var(--text-3)]">Aggregated from recent workspace runs</p>
          </div>

          <div className="hidden grid-cols-[1.3fr,0.7fr,0.7fr,0.7fr] gap-3 border-b border-[var(--border)] px-5 py-3 text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)] lg:grid">
            <div>Model</div>
            <div>Calls</div>
            <div>Success</div>
            <div>Spend</div>
          </div>

          <div>
            {modelRows.length ? modelRows.map((row) => (
              <div key={row.model} className="grid gap-3 border-b border-[var(--border)] px-5 py-4 last:border-b-0 lg:grid-cols-[1.3fr,0.7fr,0.7fr,0.7fr] lg:items-center">
                <div className="text-sm text-[var(--text-1)]">{row.model}</div>
                <div className="text-sm text-[var(--text-2)]">{row.calls.toLocaleString()}</div>
                <div className="text-sm text-[var(--text-2)]">{row.successRate}%</div>
                <div className="text-sm text-[var(--text-2)]">{fmtMoney(row.spend)}</div>
              </div>
            )) : <div className="px-5 py-10 text-sm text-[var(--text-3)]">No model-level data is available yet.</div>}
          </div>
        </section>
      </div>
    </AppLayout>
  );
}
