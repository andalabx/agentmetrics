import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { XAxis, YAxis, CartesianGrid, ResponsiveContainer, Tooltip as RTooltip, AreaChart, Area } from "recharts";
import { RecAction, RecEvidence } from "../components/RecParts";
import { getAgents, getAgentNames, getRecommendations, updateRecommendation, getDailyCost } from "../api/agents";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import usePolling from "../hooks/usePolling";
import { agentDisplayName } from "../lib/helpers";
import { PageHeader, Card, Stat, StatStrip, Spend, Tabs, Button, Empty, Skeleton, th } from "../components/ui";

function fmtCost(v) {
  if (!v) return "$0";
  if (v < 0.01) return `$${v.toFixed(4)}`;
  if (v < 1) return `$${v.toFixed(3)}`;
  return `$${v.toFixed(2)}`;
}

const TABS = [
  { id: "cost", label: "Spend" },
  { id: "optimize", label: "Optimize" },
];

function SpendTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  const d = payload[0]?.payload ?? {};
  return (
    <div className="rounded-md border border-[var(--border)] bg-surface px-2.5 py-1.5 text-xs">
      <p className="text-t3">{label}</p>
      <p className="font-mono text-t1">{fmtCost(d.cost_usd)}</p>
      <p className="font-mono text-t3">{d.runs ?? 0} runs</p>
    </div>
  );
}

function CostTab({ agents, namesMap, onAgent }) {
  const sorted = [...agents].sort((a, b) => b.total_cost - a.total_cost);
  const totalCost = agents.reduce((s, a) => s + a.total_cost, 0);
  const totalRuns = agents.reduce((s, a) => s + a.total_calls, 0);
  const top = sorted[0];

  const [windowDays, setWindowDays] = useState(30);
  const [daily, setDaily] = useState([]);

  useEffect(() => {
    getDailyCost(windowDays)
      .then(({ data }) => setDaily(data.map((r) => ({
        ...r,
        label: new Date(r.date + "T00:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }),
      }))))
      .catch(() => setDaily([]));
  }, [windowDays]);

  const hasSpend = daily.some((d) => d.cost_usd > 0);

  return (
    <div className="flex flex-col gap-4">
      <StatStrip>
        <Stat label="Total spend" value={<Spend cost={totalCost} runs={totalRuns} format={fmtCost} />} />
        <Stat label="Per run" value={<Spend cost={totalRuns ? totalCost / totalRuns : 0} runs={totalRuns} format={fmtCost} />} />
        <Stat label="Top spender" value={top && top.total_cost > 0 ? agentDisplayName(top.agent_id, namesMap) : "—"} delta={top && top.total_cost > 0 ? fmtCost(top.total_cost) : null} />
        <Stat label="Agents" value={agents.length} />
      </StatStrip>

      <Card
        title="Daily spend"
        action={<Tabs value={String(windowDays)} onChange={(v) => setWindowDays(Number(v))} items={[7, 30, 90].map((d) => ({ id: String(d), label: `${d}d` }))} />}
      >
        {hasSpend ? (
          <ResponsiveContainer width="100%" height={180}>
            <AreaChart data={daily} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id="spendFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="var(--accent)" stopOpacity={0.2} />
                  <stop offset="95%" stopColor="var(--accent)" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="var(--border-muted)" vertical={false} />
              <XAxis dataKey="label" tick={{ fill: "var(--text-3)", fontSize: 10 }} tickLine={false} axisLine={false} interval="preserveStartEnd" />
              <YAxis tick={{ fill: "var(--text-3)", fontSize: 10 }} tickLine={false} axisLine={false} tickFormatter={fmtCost} width={52} />
              <RTooltip content={<SpendTooltip />} cursor={{ stroke: "var(--border-strong)" }} />
              <Area type="monotone" dataKey="cost_usd" stroke="var(--accent)" strokeWidth={1.5} fill="url(#spendFill)" dot={false} />
            </AreaChart>
          </ResponsiveContainer>
        ) : (
          <Empty>No spend in this period</Empty>
        )}
      </Card>

      <Card title="By agent" pad={false}>
        <div className="mt-2 overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-[var(--border)]">
                <th className={th}>Agent</th>
                <th className={`${th} w-1/3`}>Share</th>
                <th className={`${th} text-right`}>Per run</th>
                <th className={`${th} text-right`}>Total</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((a) => {
                const share = totalCost > 0 ? (a.total_cost / totalCost) * 100 : 0;
                return (
                  <tr key={a.agent_id} onClick={() => onAgent(a.agent_id)} className="cursor-pointer border-b border-[var(--border-muted)] last:border-0 hover:bg-[var(--surface-2)]">
                    <td className="px-4 py-2.5 text-[13px] text-t1">{agentDisplayName(a.agent_id, namesMap)}</td>
                    <td className="px-4 py-2.5">
                      <div className="h-1 overflow-hidden rounded-full bg-[var(--surface-2)]">
                        <div className="h-full rounded-full bg-accent" style={{ width: `${share}%` }} />
                      </div>
                    </td>
                    <td className="px-4 py-2.5 text-right font-mono text-[13px] tabular-nums text-t2">{a.avg_cost ? fmtCost(a.avg_cost) : "—"}</td>
                    <td className="px-4 py-2.5 text-right font-mono text-[13px] tabular-nums text-t1">{a.total_cost ? fmtCost(a.total_cost) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}

const ACTIONS = {
  open: [["Dismiss", "dismissed"]],
  in_progress: [["Dismiss", "dismissed"]],
  resolved: [["Reopen", "open"]],
  dismissed: [["Reopen", "open"]],
};

const PRIORITY_TEXT = { high: "text-danger", medium: "text-cost", low: "text-t3" };

function RecRow({ rec, onStatusChange }) {
  const [busy, setBusy] = useState(false);
  const go = async (next) => {
    setBusy(true);
    try { await onStatusChange(rec.id, next); } finally { setBusy(false); }
  };
  return (
    <li className="flex flex-col gap-3 border-b border-[var(--border-muted)] px-4 py-3.5 last:border-0 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <p className="text-sm font-medium text-t1">
          {rec.title}
          <span className={`ml-2 text-xs font-normal ${PRIORITY_TEXT[rec.priority] ?? "text-t3"}`}>{rec.priority}</span>
        </p>
        {rec.description && <p className="mt-1 text-[13px] text-t2">{rec.description}</p>}
        <RecEvidence rec={rec} />
        {rec.estimated_savings_usd > 0 && (
          <p className="mt-1.5 font-mono text-xs text-t1">{fmtCost(rec.estimated_savings_usd)}<span className="text-t3"> on spend so far</span></p>
        )}
      </div>
      <div className="flex shrink-0 gap-2">
        {(rec.status === "open" || rec.status === "in_progress") && <RecAction rec={rec} onFollow={() => go("in_progress")} />}
        {(ACTIONS[rec.status] || []).map(([label, next]) => (
          <Button key={next} onClick={() => go(next)} disabled={busy}>{label}</Button>
        ))}
      </div>
    </li>
  );
}

const REC_TABS = ["open", "in_progress", "resolved", "dismissed", "all"];
const REC_LABEL = { open: "Open", in_progress: "In progress", resolved: "Resolved", dismissed: "Dismissed", all: "All" };

function OptimizeTab() {
  const [recs, setRecs] = useState([]);
  const [tab, setTab] = useState("open");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const fetchRecs = useCallback(async () => {
    try {
      const { data } = await getRecommendations();
      setRecs(data);
      setError(null);
    } catch (err) {
      if (![404, 401].includes(err?.response?.status)) {
        setRecs((prev) => { if (prev.length > 0) setError("Failed to refresh recommendations"); return prev; });
      }
    } finally {
      setLoading(false);
    }
  }, []);

  usePolling(fetchRecs, 30_000);

  const handleStatusChange = async (id, status) => {
    await updateRecommendation(id, status);
    setRecs((prev) => prev.map((r) => (r.id === id ? { ...r, status } : r)));
  };

  const filtered = tab === "all" ? recs : recs.filter((r) => r.status === tab);
  const savings = recs
    .filter((r) => r.status === "open" || r.status === "in_progress")
    .reduce((s, r) => s + (r.estimated_savings_usd || 0), 0);

  if (loading) return <Skeleton className="h-32" />;

  return (
    <div className="flex flex-col gap-4">
      {savings > 0 && (
        <StatStrip>
          <Stat label="Potential savings" value={<>{fmtCost(savings)}<span className="text-sm text-t3">/mo</span></>} />
        </StatStrip>
      )}
      {error && <p className="rounded-lg border border-danger/30 px-3 py-2 text-[13px] text-danger">{error}</p>}
      <div>
        <Tabs
          value={tab}
          onChange={setTab}
          items={REC_TABS.map((t) => ({
            id: t,
            label: REC_LABEL[t],
            count: (t === "all" ? recs : recs.filter((r) => r.status === t)).length || null,
          }))}
        />
      </div>
      <Card pad={false}>
        {filtered.length === 0 ? <Empty>Nothing here</Empty> : (
          <ul>{filtered.map((rec) => <RecRow key={rec.id} rec={rec} onStatusChange={handleStatusChange} />)}</ul>
        )}
      </Card>
    </div>
  );
}

export default function InsightsPage() {
  const navigate = useNavigate();
  const [agents, setAgents] = useState([]);
  const [namesMap, setNames] = useState({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [tab, setTab] = useState(() => {
    if (typeof window !== "undefined") {
      const p = new URLSearchParams(window.location.search).get("tab");
      if (p && TABS.some((t) => t.id === p)) return p;
    }
    return "cost";
  });

  const fetchData = useCallback(async () => {
    try {
      const [aRes, nRes] = await Promise.allSettled([getAgents(), getAgentNames()]);
      if (aRes.status === "fulfilled") { setAgents(aRes.value.data); setError(null); }
      else if (![404, 401].includes(aRes.reason?.response?.status)) {
        setAgents((prev) => { if (prev.length > 0) setError("Failed to refresh data."); return prev; });
      }
      if (nRes.status === "fulfilled") setNames(nRes.value.data ?? {});
    } finally {
      setLoading(false);
    }
  }, []);

  usePolling(fetchData, 15_000);

  const switchTab = (id) => {
    setTab(id);
    window.history.replaceState(null, "", id === "cost" ? "/cost" : `/cost?tab=${id}`);
  };

  return (
    <AppLayout>
      <Seo title="Cost | AgentMetrics" description="Spend and optimization across your agents." path="/cost" app robots="noindex,nofollow" />

      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-6 sm:px-6">
        <PageHeader title="Cost">
          <Tabs value={tab} onChange={switchTab} items={TABS} />
        </PageHeader>

        {error && <p className="rounded-lg border border-danger/30 px-3 py-2 text-[13px] text-danger">{error}</p>}

        {tab === "cost" && loading ? (
          <Skeleton className="h-40" />
        ) : tab === "cost" && agents.length === 0 ? (
          <Card><Empty>No agents yet.</Empty></Card>
        ) : tab === "cost" ? (
          <CostTab agents={agents} namesMap={namesMap} onAgent={(id) => navigate(`/agents/${encodeURIComponent(id)}`)} />
        ) : (
          <OptimizeTab />
        )}
      </div>
    </AppLayout>
  );
}
