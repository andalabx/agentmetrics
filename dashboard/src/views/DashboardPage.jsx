import { useCallback, useEffect, useState } from "react";
import { useNavigate, Link } from "react-router-dom";
import { getAgents, getRecommendations, updateRecommendation, getAgentNames, getMonthlyStats, getWeekComparison } from "../api/agents";
import { getAlertHistory } from "../api/alerts";
import { getRuns } from "../api/runs";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import usePolling from "../hooks/usePolling";
import OnboardingOverlay from "../components/OnboardingOverlay";
import { RecAction, RecEvidence } from "../components/RecParts";
import { PageHeader, Card, Dot, Stat, StatStrip, Button, Tabs, Empty, Skeleton, th } from "../components/ui";
import { fmtDur, fmtRunCost, timeSince, parseTime, shortId } from "../lib/helpers";

function healthOf(a) {
  if (a.success_rate >= 95) return "healthy";
  if (a.success_rate >= 80) return "degraded";
  return "critical";
}

const TONE = { healthy: "ok", degraded: "warn", critical: "bad" };

function ago(dateStr) {
  if (!dateStr) return "never";
  const s = Math.floor((Date.now() - parseTime(dateStr)) / 1000);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

function displayName(id, map) {
  if (map[id]) return map[id];
  if (id === "main") return "OpenClaw (main)";
  return id;
}

function fmtCost(v) {
  if (!v) return "$0";
  if (v < 0.01) return `$${v.toFixed(4)}`;
  if (v < 1) return `$${v.toFixed(3)}`;
  return `$${v.toFixed(2)}`;
}

function pctDelta(cur, prev) {
  if (!prev) return null;
  const d = ((cur - prev) / prev) * 100;
  return `${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(0)}% vs last month`;
}

function EmptyState() {
  const [platform, setPlatform] = useState("python");
  const [snippetCopied, setSnippetCopied] = useState(false);

  const platforms = [
    {
      id: "python", label: "Python",
      icon: (
        <svg viewBox="0 0 24 24" className="h-3.5 w-3.5 shrink-0" fill="currentColor">
          <path d="M11.914 0C5.82 0 6.2 2.656 6.2 2.656l.007 2.752h5.814v.826H3.887S0 5.789 0 11.969c0 6.18 3.403 5.96 3.403 5.96h2.034v-2.867s-.109-3.402 3.35-3.402h5.766s3.24.052 3.24-3.13V3.13S18.28 0 11.914 0zM8.708 1.81a1.05 1.05 0 11-.001 2.1 1.05 1.05 0 010-2.1z"/>
          <path d="M12.086 24c6.094 0 5.714-2.656 5.714-2.656l-.007-2.752h-5.814v-.826h8.134S24 18.211 24 12.031c0-6.18-3.403-5.96-3.403-5.96h-2.034v2.867s.109 3.402-3.35 3.402H9.447s-3.24-.052-3.24 3.13v5.37S5.72 24 12.086 24zm3.206-1.81a1.05 1.05 0 110-2.1 1.05 1.05 0 010 2.1z"/>
        </svg>
      ),
      snippet: `pip install agentmetrics\n\nimport agentmetrics\nagentmetrics.configure(base_url="http://localhost:8099")\n\n@agentmetrics.track(agent_id="my-agent")\ndef my_agent(task):\n    return result`,
    },
    {
      id: "javascript", label: "JavaScript",
      icon: (
        <svg viewBox="0 0 24 24" className="h-3.5 w-3.5 shrink-0" fill="currentColor">
          <path d="M0 0h24v24H0V0zm22.034 18.276c-.175-1.095-.888-2.015-3.003-2.873-.736-.345-1.554-.585-1.797-1.14-.091-.33-.105-.51-.046-.705.15-.646.915-.84 1.515-.66.39.12.75.42.976.9 1.034-.676 1.034-.676 1.755-1.125-.27-.42-.404-.601-.586-.78-.63-.705-1.469-1.065-2.834-1.034l-.705.089c-.676.165-1.32.525-1.71 1.005-1.14 1.291-.811 3.541.569 4.471 1.365 1.02 3.361 1.244 3.616 2.205.24 1.17-.87 1.545-1.966 1.41-.811-.18-1.26-.586-1.755-1.336l-1.83 1.051c.21.48.45.689.81 1.109 1.74 1.756 6.09 1.666 6.871-1.004.029-.09.24-.705.074-1.65l.046.067zm-8.983-7.245h-2.248c0 1.938-.009 3.864-.009 5.805 0 1.232.063 2.363-.138 2.711-.33.689-1.18.601-1.566.48-.396-.196-.597-.466-.83-.855-.063-.105-.11-.196-.127-.196l-1.825 1.125c.305.63.75 1.172 1.324 1.517.855.51 2.004.675 3.207.405.783-.226 1.458-.691 1.811-1.411.51-.93.402-2.07.397-3.346.012-2.054 0-4.109 0-6.179l.004-.056z"/>
        </svg>
      ),
      snippet: `npm install agentmetrics\n\nimport agentmetrics from "agentmetrics";\nagentmetrics.configure({ baseUrl: "http://localhost:8099" });\n\nconst myAgent = agentmetrics.track("my-agent",\n  async (task) => await callLLM(task)\n);`,
    },
    {
      id: "openclaw", label: "OpenClaw",
      icon: <img src="/logos/openclaw.svg" className="h-3.5 w-3.5 shrink-0" alt="" />,
      snippet: `openclaw plugins install --link ./packages/integrations/openclaw --accept-capabilities\n\n# ~/.openclaw/openclaw.json: plugins.entries.agentmetrics =\n#   { enabled: true, hooks: { allowConversationAccess: true },\n#     config: { endpoint: "http://localhost:8099", apiKey: "am_your_key" } }\n\nopenclaw gateway restart`,
    },
    {
      id: "langchain", label: "LangChain",
      icon: <img src="/logos/langchain-color.svg" className="h-3.5 w-3.5 shrink-0" alt="" />,
      snippet: `pip install agentmetrics langchain\n\nimport agentmetrics\nagentmetrics.configure(base_url="http://localhost:8099")\n\n@agentmetrics.track(agent_id="my-langchain-agent")\ndef run_agent(task: str) -> str:\n    return agent_executor.invoke({"input": task})["output"]`,
    },
    {
      id: "crewai", label: "CrewAI",
      icon: <img src="/logos/crewai.svg" className="h-3.5 w-3.5 shrink-0" alt="" />,
      snippet: `pip install agentmetrics crewai\n\nimport agentmetrics\nagentmetrics.configure(base_url="http://localhost:8099")\n\n@agentmetrics.track(agent_id="my-crew")\ndef run_crew(task_input: str) -> str:\n    return crew.kickoff()`,
    },
    {
      id: "llamaindex", label: "LlamaIndex",
      icon: <img src="/logos/llamaindex.svg" className="h-3.5 w-3.5 shrink-0" alt="" />,
      snippet: `pip install agentmetrics llama-index\n\nimport agentmetrics\nagentmetrics.configure(base_url="http://localhost:8099")\n\n@agentmetrics.track(agent_id="my-llama-agent")\ndef run_query(question: str) -> str:\n    return str(query_engine.query(question))`,
    },
  ];

  const fullSnippet = platforms.find((p) => p.id === platform)?.snippet ?? "";

  const copySnippet = () => {
    navigator.clipboard.writeText(fullSnippet);
    setSnippetCopied(true);
    setTimeout(() => setSnippetCopied(false), 2000);
  };

  return (
    <div className="mx-auto w-full max-w-xl pt-10">
      <h2 className="text-lg font-semibold tracking-tight text-t1">Connect your first agent</h2>
      <p className="mt-1 text-[13px] text-t2">Add the snippet, run your agent, and it shows up here.</p>
      <Card className="mt-5" pad={false}>
        <div className="flex items-center justify-between border-b border-[var(--border)] p-2">
          <Tabs value={platform} onChange={setPlatform} items={platforms.map((p) => ({ id: p.id, label: p.label }))} />
          <Button onClick={copySnippet}>{snippetCopied ? "Copied" : "Copy"}</Button>
        </div>
        <pre className="overflow-x-auto p-4 font-mono text-xs leading-6 text-t2">{fullSnippet}</pre>
      </Card>
      <p className="mt-3 flex items-center gap-2 text-xs text-t3">
        <Dot tone="live" pulse />Waiting for the first event
        <Link to="/connect" className="ml-auto text-t2 hover:text-t1">Setup guide</Link>
      </p>
    </div>
  );
}

// How many agents feed the fleet-wide lists; keeps the Overview to a handful of requests.
const FLEET_SAMPLE = 8;

/** The newest runs across the fleet and recent alerts. */
function useFleetActivity(active) {
  const [state, setState] = useState({ runs: [], alerts: [] });

  // Re-runs when the first agent appears, so the first fetch is not skipped while agents load.
  useEffect(() => {
    if (!active) return undefined;
    let live = true;
    const load = async () => {
      const [runs, alerts] = await Promise.all([
        getRuns({ limit: 6 }).then((r) => r.data.runs).catch(() => []),
        getAlertHistory().then((r) => r.data ?? []).catch(() => []),
      ]);
      if (live) setState({ runs, alerts: alerts.slice(0, 4) });
    };
    load();
    const timer = setInterval(load, 15_000);
    return () => { live = false; clearInterval(timer); };
  }, [active]);

  return state;
}

function RecentRuns({ runs, namesMap }) {
  const navigate = useNavigate();
  if (runs.length === 0) return <Empty>No runs yet</Empty>;
  const href = (r) => `/traces/${encodeURIComponent(r.trace_id)}?agent=${encodeURIComponent(r.agent_id)}`;
  return (
    <div className="overflow-x-auto">
      <table className="w-full">
        <thead>
          <tr className="border-b border-[var(--border)]">
            <th className={th}>Run</th>
            <th className={th}>Agent</th>
            <th className={`${th} text-right`}>Steps</th>
            <th className={`${th} text-right`}>Duration</th>
            <th className={`${th} text-right`}>Cost</th>
            <th className={`${th} text-right`}>When</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr
              key={`${r.agent_id}-${r.trace_id}-${r.timestamp}`}
              onClick={() => r.trace_id && navigate(href(r))}
              className={`border-b border-[var(--border-muted)] last:border-0 hover:bg-[var(--surface-2)] ${r.trace_id ? "cursor-pointer" : ""}`}
            >
              <td className="px-4 py-2.5">
                <span className="inline-flex items-center gap-2">
                  <Dot tone={r.status === "success" ? "ok" : "bad"} />
                  {r.trace_id ? (
                    <Link to={href(r)} className="font-mono text-xs text-t1 no-underline">{shortId(r.trace_id)}</Link>
                  ) : <span className="font-mono text-xs text-t1">—</span>}
                </span>
              </td>
              <td className="px-4 py-2.5 text-[13px] text-t2">{displayName(r.agent_id, namesMap)}</td>
              <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">{r.span_count || r.step_count || "—"}</td>
              <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">{fmtDur(r.duration_ms)}</td>
              <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">{r.cost_usd != null ? fmtRunCost(r, 4) : "—"}</td>
              <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t3">{r.timestamp ? timeSince(r.timestamp) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RecentAlerts({ alerts }) {
  return (
    <Card title="Recent alerts" action={<Link to="/alerts" className="text-xs text-t2 hover:text-t1">Rules</Link>} pad={false}>
      {alerts.length === 0 ? (
        <Empty>No alerts fired</Empty>
      ) : (
        <ul className="mt-2">
          {alerts.map((e) => (
            <li key={e.id} className="border-b border-[var(--border-muted)] last:border-0">
              <Link
                to={`/alerts/${e.id}`}
                className="flex items-center justify-between gap-3 px-4 py-2.5 no-underline transition-colors hover:bg-[var(--surface-2)]"
              >
                <span className="inline-flex min-w-0 items-center gap-2 text-[13px] text-t1">
                  <Dot tone="bad" />
                  <span className="truncate">{e.rule_name || "Alert"}</span>
                </span>
                <span className="shrink-0 font-mono text-xs text-t3">{ago(e.fired_at)}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// The primary button goes to where the problem can be seen or fixed; dismissing is the quiet
// alternative. A recommendation is never "resolved" by hand: it clears when the data improves.
function Recommendation({ rec, onChange }) {
  const [busy, setBusy] = useState(false);

  const move = async (status) => {
    setBusy(true);
    try { await onChange(rec, status); } finally { setBusy(false); }
  };

  return (
    <Card
      title={rec.status === "in_progress" ? "In progress" : "Recommended action"}
      action={<Link to="/cost?tab=optimize" className="text-xs text-t2 hover:text-t1">All</Link>}
    >
      <p className="text-sm font-medium text-t1">{rec.title}</p>
      <p className="mt-1 line-clamp-3 text-[13px] text-t2">{rec.description}</p>
      <RecEvidence rec={rec} />
      {rec.estimated_savings_usd > 0 && (
        <p className="mt-3 font-mono text-sm text-t1">{fmtCost(rec.estimated_savings_usd)}<span className="text-t3"> on spend so far</span></p>
      )}
      <div className="mt-3 flex items-center gap-2">
        <RecAction rec={rec} onFollow={(r) => r.id && move("in_progress")} />
        {rec.id && <Button onClick={() => move("dismissed")} disabled={busy}>Dismiss</Button>}
      </div>
    </Card>
  );
}

export default function DashboardPage() {
  const navigate = useNavigate();
  const [agents, setAgents] = useState([]);
  const [namesMap, setNamesMap] = useState({});
  const [recommendations, setRecs] = useState([]);
  const [monthly, setMonthly] = useState(null);
  const [weekCmp, setWeekCmp] = useState(null);
  const [loading, setLoading] = useState(true);
  const [showOnboarding, setShowOnboarding] = useState(() => {
    if (typeof window === "undefined") return false;
    return new URLSearchParams(window.location.search).get("welcome") === "1";
  });

  const fetchData = useCallback(async () => {
    try {
      const [agentsRes, recsRes, namesRes, monthlyRes, weekRes] = await Promise.all([
        getAgents(),
        getRecommendations(),
        getAgentNames(),
        getMonthlyStats(),
        getWeekComparison().catch(() => ({ data: null })),
      ]);
      setAgents(agentsRes.data);
      setRecs(recsRes.data);
      setNamesMap(namesRes.data);
      setMonthly(monthlyRes.data);
      if (weekRes.data) setWeekCmp(weekRes.data);
    } catch (err) {
      if (err.response?.status === 404 || err.response?.status === 401) {
        setAgents([]); setRecs([]);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  usePolling(fetchData, 10_000);

  const totalRuns = agents.reduce((s, a) => s + a.total_calls, 0);
  const totalFailed = agents.reduce((s, a) => s + a.failed, 0);
  const totalCost = agents.reduce((s, a) => s + (a.total_cost ?? 0), 0);
  const success = totalRuns > 0 ? ((totalRuns - totalFailed) / totalRuns) * 100 : 100;
  const attention = agents.filter((a) => healthOf(a) !== "healthy").length;

  // The API returns every status (the Insights tabs need them); the Overview shows only active ones.
  const topRec = recommendations.find((r) => r.status === "open" || r.status === "in_progress") ?? null;
  const changeRec = async (rec, status) => {
    await updateRecommendation(rec.id, status);
    setRecs((rs) => rs.map((r) => (r.id === rec.id ? { ...r, status } : r)));
  };

  const fleet = useFleetActivity(agents.length > 0);
  const rows = [...agents].sort((a, b) => (parseTime(b.last_seen)?.getTime() ?? 0) - (parseTime(a.last_seen)?.getTime() ?? 0));
  const thisMonth = monthly?.this_month?.total_cost_usd ?? totalCost;
  const open = (id) => navigate(`/agents/${encodeURIComponent(id)}`);

  return (
    <AppLayout>
      <Seo
        title="Overview | AgentMetrics"
        description="Agent health overview across your AI agents."
        path="/dashboard"
        app
        robots="noindex,nofollow"
      />
      {showOnboarding && (
        <OnboardingOverlay onDismiss={() => {
          setShowOnboarding(false);
          const url = new URL(window.location.href);
          url.searchParams.delete("welcome");
          window.history.replaceState({}, "", url);
        }} />
      )}

      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-6 sm:px-6">
        <PageHeader title="Overview" />

        {loading ? (
          <Skeleton className="h-24" />
        ) : agents.length === 0 ? (
          <EmptyState />
        ) : (
          <>
            <StatStrip>
              <Stat
                label="Runs"
                to="/traces"
                value={totalRuns.toLocaleString()}
                delta={weekCmp?.runs?.pct_change != null ? `${weekCmp.runs.pct_change >= 0 ? "+" : "−"}${Math.abs(weekCmp.runs.pct_change).toFixed(0)}% vs last week` : null}
              />
              <Stat
                label="Success rate"
                to={totalFailed > 0 ? "/traces?status=failed" : "/traces"}
                value={`${success.toFixed(1)}%`}
                tone={success < 80 ? "bad" : success < 95 ? "warn" : undefined}
                delta={totalFailed > 0 ? `${totalFailed} failed` : null}
              />
              <Stat
                label="Spend this month"
                to="/cost"
                value={fmtCost(thisMonth)}
                delta={pctDelta(thisMonth, monthly?.last_month?.total_cost_usd)}
              />
              <Stat
                label="Need attention"
                to={attention === 0 ? "/agents" : agents.some((a) => healthOf(a) === "critical") ? "/agents?status=critical" : "/agents?status=degraded"}
                value={attention}
                tone={attention > 0 ? "bad" : undefined}
              />
            </StatStrip>

            <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
              <div className="flex min-w-0 flex-col gap-4">
              <Card title="Agents" pad={false} action={<Link to="/agents" className="text-xs text-t2 hover:text-t1">View all</Link>}>
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr className="border-b border-[var(--border)]">
                        <th className={th}>Agent</th>
                        <th className={`${th} text-right`}>Runs</th>
                        <th className={`${th} text-right`}>Success</th>
                        <th className={`${th} text-right`}>Cost</th>
                        <th className={`${th} text-right`}>Seen</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((a) => (
                        <tr
                          key={a.agent_id}
                          onClick={() => open(a.agent_id)}
                          className="cursor-pointer border-b border-[var(--border-muted)] last:border-0 hover:bg-[var(--surface-2)]"
                        >
                          <td className="px-4 py-2.5 text-[13px] text-t1">
                            <span className="inline-flex items-center gap-2.5">
                              <Dot tone={TONE[healthOf(a)]} />
                              {displayName(a.agent_id, namesMap)}
                            </span>
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-[13px] tabular-nums text-t2">{a.total_calls}</td>
                          <td className={`px-4 py-2.5 text-right font-mono text-[13px] tabular-nums ${a.success_rate < 80 ? "text-danger" : a.success_rate < 95 ? "text-cost" : "text-t1"}`}>
                            {a.success_rate.toFixed(1)}%
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-[13px] tabular-nums text-t2">{a.total_cost ? fmtCost(a.total_cost) : "—"}</td>
                          <td className="px-4 py-2.5 text-right font-mono text-[13px] tabular-nums text-t3">{ago(a.last_seen)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>

                <Card title="Recent runs" pad={false} action={<Link to="/traces" className="text-xs text-t2 hover:text-t1">View all</Link>}>
                  <div className="mt-2">
                    <RecentRuns runs={fleet.runs} namesMap={namesMap} />
                  </div>
                </Card>
              </div>

              {/* What needs a decision comes first: alerts, then the top recommendation. */}
              <div className="flex flex-col gap-4">
                <RecentAlerts alerts={fleet.alerts} />
                {topRec ? <Recommendation rec={topRec} onChange={changeRec} /> : (
                  <Card title="Recommendations"><Empty>Nothing to act on</Empty></Card>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </AppLayout>
  );
}
