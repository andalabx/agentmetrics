import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { getAlertHistory } from "../api/alerts";
import { getRuns } from "../api/runs";
import { getAgentNames } from "../api/agents";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import {
  agentDisplayName,
  fmtDur,
  fmtRunCost,
  parseTime,
  shortId,
  timeSince,
} from "../lib/helpers";
import { METRIC_CONFIG, OP_SYMBOL, fmtValue } from "../lib/alerts";
import {
  PageHeader,
  Card,
  Dot,
  Meta,
  Stat,
  StatStrip,
  Tabs,
  Empty,
  Skeleton,
  th,
} from "../components/ui";

const when = (d) =>
  d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

// What the rule measured, in a sentence a person can check against the runs below.
function explain(e) {
  const label = (METRIC_CONFIG[e.metric]?.label ?? e.metric).toLowerCase();
  const rel =
    { gt: "above", gte: "at or above", lt: "below", lte: "at or below" }[e.operator] ?? "past";
  return `${label} was ${fmtValue(e.metric, e.value)}, ${rel} the threshold of ${fmtValue(e.metric, e.threshold)}, over the ${e.window_minutes} minutes before it fired.`;
}

export default function AlertDetailPage() {
  const { eventId } = useParams();
  const navigate = useNavigate();
  // undefined while loading, null when not found
  const [alert, setAlert] = useState(undefined);
  const [runs, setRuns] = useState(null);
  const [names, setNames] = useState({});
  const [filter, setFilter] = useState("all");

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const [hist, nm] = await Promise.all([
          getAlertHistory(500),
          getAgentNames().catch(() => ({ data: {} })),
        ]);
        if (!live) return;
        setNames(nm.data);
        const found = hist.data.find((x) => String(x.id) === eventId) ?? null;
        setAlert(found);
        if (!found) return;
        const fired = parseTime(found.fired_at);
        const since = new Date(fired.getTime() - found.window_minutes * 60_000);
        const until = new Date(fired.getTime() + 60_000);
        const { data } = await getRuns({
          limit: 100,
          since: since.toISOString(),
          until: until.toISOString(),
          ...(found.agent_id ? { agent_id: found.agent_id } : {}),
        });
        if (!live) return;
        setRuns(data.runs);
        // An error-rate alert is about the failures, so open on those.
        if (found.metric === "error_rate" && data.runs.some((r) => r.status !== "success"))
          setFilter("failed");
      } catch {
        if (live) {
          setAlert((a) => (a === undefined ? null : a));
          setRuns((r) => r ?? []);
        }
      }
    })();
    return () => {
      live = false;
    };
  }, [eventId]);

  const shown = (runs ?? []).filter((r) => filter === "all" || r.status !== "success");
  const failedCount = (runs ?? []).filter((r) => r.status !== "success").length;
  const fired = alert ? parseTime(alert.fired_at) : null;
  const open = (r) =>
    navigate(`/traces/${encodeURIComponent(r.trace_id)}?agent=${encodeURIComponent(r.agent_id)}`);

  return (
    <AppLayout>
      <Seo
        title="Alert | AgentMetrics"
        description="Why an alert fired."
        path={`/alerts/${eventId}`}
        app
        robots="noindex,nofollow"
      />
      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-6 sm:px-6">
        <p className="text-xs text-t3">
          <Link to="/alerts" className="hover:text-t1">
            Alerts
          </Link>
        </p>

        {alert === undefined ? (
          <Skeleton className="h-24" />
        ) : alert === null ? (
          <>
            <PageHeader title="Alert not found" />
            <Card>
              <Empty>This alert is no longer in the history.</Empty>
            </Card>
          </>
        ) : (
          <>
            <PageHeader title={alert.rule_name || "Alert"} />
            <p className="-mt-2 text-[13px] text-t2">{explain(alert)}</p>

            <StatStrip>
              <Stat label="Value" value={fmtValue(alert.metric, alert.value)} tone="bad" />
              <Stat
                label="Threshold"
                value={`${OP_SYMBOL[alert.operator] ?? ""} ${fmtValue(alert.metric, alert.threshold)}`}
              />
              <Stat
                label="Agent"
                value={alert.agent_id ? agentDisplayName(alert.agent_id, names) : "All agents"}
                to={alert.agent_id ? `/agents/${encodeURIComponent(alert.agent_id)}` : undefined}
              />
              <Stat
                label="Fired"
                value={timeSince(alert.fired_at)}
                delta={
                  <Meta
                    items={[
                      when(fired),
                      alert.notified ? "channels notified" : "no channel notified",
                    ]}
                  />
                }
              />
            </StatStrip>

            <Card
              title={`Runs in the ${alert.window_minutes} minutes before`}
              pad={false}
              action={
                runs &&
                runs.length > 0 && (
                  <Tabs
                    value={filter}
                    onChange={setFilter}
                    items={[
                      { id: "all", label: "All", count: runs.length },
                      { id: "failed", label: "Failed", count: failedCount },
                    ]}
                  />
                )
              }
            >
              {runs === null ? (
                <div className="p-4">
                  <Skeleton className="h-16" />
                </div>
              ) : shown.length === 0 ? (
                <Empty>
                  {runs.length === 0
                    ? "No runs in that window. They may have been removed since."
                    : "No failed runs in that window."}
                </Empty>
              ) : (
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr className="border-b border-[var(--border)]">
                        <th className={th}>Run</th>
                        <th className={th}>Agent</th>
                        <th className={th}>Error</th>
                        <th className={`${th} text-right`}>Duration</th>
                        <th className={`${th} text-right`}>Cost</th>
                        <th className={`${th} text-right`}>When</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shown.map((r) => (
                        <tr
                          key={`${r.agent_id}-${r.trace_id}-${r.timestamp}`}
                          onClick={() => open(r)}
                          className="cursor-pointer border-b border-[var(--border-muted)] last:border-0 hover:bg-[var(--surface-2)]"
                        >
                          <td className="px-4 py-2.5">
                            <span className="inline-flex items-center gap-2">
                              <Dot tone={r.status === "success" ? "ok" : "bad"} />
                              <span className="font-mono text-xs text-t1">
                                {shortId(r.trace_id)}
                              </span>
                            </span>
                          </td>
                          <td className="px-4 py-2.5 text-[13px] text-t2">
                            {agentDisplayName(r.agent_id, names)}
                          </td>
                          <td className="max-w-[260px] truncate px-4 py-2.5 text-[13px] text-t2">
                            {r.error_message || "—"}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">
                            {fmtDur(r.duration_ms)}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">
                            {r.cost_usd != null ? fmtRunCost(r, 4) : "—"}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t3">
                            {timeSince(r.timestamp)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          </>
        )}
      </div>
    </AppLayout>
  );
}
