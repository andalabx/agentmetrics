import PropTypes from "prop-types";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getAgentRuns } from "../api/agents";
import AgentMonitoring from "./AgentMonitoring";
import AgentRecommendations from "./AgentRecommendations";
import { BarChart, Bar, XAxis, YAxis, Tooltip as RTooltip, ResponsiveContainer } from "recharts";
import { useAgentData, useAgentRename } from "../hooks/useAgentData";
import { Dot, Button, Empty, Meta, Skeleton, th } from "./ui";
import {
  fmtMs,
  fmtDur,
  fmtRunCost,
  timeSince,
  agentDisplayName,
  healthOf,
  shortId,
} from "../lib/helpers";

const TONE = { healthy: "ok", degraded: "warn", critical: "bad" };

function MiniStat({ label, value, valueClass = "text-t1" }) {
  return (
    <div className="px-3 py-2.5">
      <p className="text-xs text-t3">{label}</p>
      <p className={`mt-0.5 font-mono text-base tabular-nums ${valueClass}`}>{value}</p>
    </div>
  );
}

MiniStat.propTypes = {
  label: PropTypes.string.isRequired,
  value: PropTypes.oneOfType([PropTypes.string, PropTypes.number]).isRequired,
  valueClass: PropTypes.string,
};

function MiniRunsTable({ runs, agentId }) {
  if (!runs?.length) return <Empty>No runs yet</Empty>;
  return (
    <div className="overflow-x-auto rounded-lg border border-[var(--border)]">
      <table className="w-full">
        <thead>
          <tr className="border-b border-[var(--border)]">
            <th className={th}>Trace</th>
            <th className={th}>Status</th>
            <th className={`${th} text-right`}>Duration</th>
            <th className={`${th} text-right`}>Cost</th>
            <th className={`${th} text-right`}>Time</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr
              key={run.trace_id}
              className="border-b border-[var(--border-muted)] last:border-0 hover:bg-[var(--surface-2)]"
            >
              <td className="px-4 py-2">
                <Link
                  to={`/traces/${encodeURIComponent(run.trace_id)}?agent=${encodeURIComponent(run.agent_id || agentId)}`}
                  className="font-mono text-xs text-t1 hover:underline"
                >
                  {shortId(run.trace_id)}
                </Link>
              </td>
              <td className="px-4 py-2">
                <span className="inline-flex items-center gap-1.5 text-xs text-t2">
                  <Dot tone={run.status === "success" ? "ok" : "bad"} />
                  {run.status}
                </span>
              </td>
              <td className="px-4 py-2 text-right font-mono text-xs tabular-nums text-t2">
                {fmtDur(run.duration_ms)}
              </td>
              <td className="px-4 py-2 text-right font-mono text-xs tabular-nums text-t2">
                {run.cost_usd != null ? fmtRunCost(run, 4) : "—"}
              </td>
              <td className="px-4 py-2 text-right font-mono text-xs tabular-nums text-t3">
                {run.timestamp ? timeSince(run.timestamp) : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

MiniRunsTable.propTypes = {
  agentId: PropTypes.string,
  runs: PropTypes.arrayOf(
    PropTypes.shape({
      trace_id: PropTypes.string.isRequired,
      status: PropTypes.string.isRequired,
      duration_ms: PropTypes.number,
      cost_usd: PropTypes.number,
      timestamp: PropTypes.string,
    })
  ),
};

export default function AgentDetailPanel({ agentId, onClose }) {
  const { agent, namesMap, setNamesMap, hourlyData, loading, error } = useAgentData(
    agentId,
    10_000
  );
  const { renaming, nameInput, setNameInput, savingName, startRename, saveRename, cancelRename } =
    useAgentRename(agentId, namesMap, setNamesMap);

  const [runs, setRuns] = useState([]);

  useEffect(() => {
    if (!agentId) return;
    getAgentRuns(agentId, { limit: 10 })
      .then((res) => setRuns(res.data?.runs ?? []))
      .catch(() => {});
  }, [agentId]);

  if (!agentId) return null;

  const h = agent ? healthOf(agent.success_rate) : null;
  const displayName = agentDisplayName(agentId, namesMap);

  return (
    <div className="flex h-full flex-col bg-surface">
      <div className="flex items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
        <div className="min-w-0">
          {!renaming ? (
            <div className="flex items-center gap-2">
              {h && <Dot tone={TONE[h]} />}
              <h2 className="truncate text-sm font-semibold text-t1">{displayName}</h2>
              {agent && (
                <button
                  onClick={startRename}
                  title="Rename"
                  aria-label="Rename"
                  className="rounded-md p-1 text-t3 hover:bg-[var(--surface-2)] hover:text-t1"
                >
                  <svg
                    className="h-3 w-3"
                    fill="none"
                    viewBox="0 0 24 24"
                    stroke="currentColor"
                    strokeWidth={1.8}
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M15.2 5.2l3.6 3.6M16.7 3.7a2.5 2.5 0 113.6 3.6L6.5 21H3v-3.6L16.7 3.7z"
                    />
                  </svg>
                </button>
              )}
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <input
                autoFocus
                value={nameInput}
                onChange={(e) => setNameInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") saveRename();
                  if (e.key === "Escape") cancelRename();
                }}
                placeholder="Display name"
                className="h-7 w-40 rounded-md border border-[var(--border-strong)] bg-transparent px-2 text-[13px] text-t1 focus:border-accent focus:outline-none"
              />
              <Button onClick={() => saveRename()} disabled={savingName} className="h-7">
                {savingName ? "…" : "Save"}
              </Button>
            </div>
          )}
          <Meta
            className="mt-0.5 font-mono text-[11px] text-t3"
            items={[
              namesMap[agentId] && !renaming && agentId,
              agent?.last_seen && `seen ${timeSince(agent.last_seen)}`,
            ]}
          />
        </div>
        <button
          onClick={onClose}
          title="Close"
          aria-label="Close"
          className="rounded-md p-1.5 text-t3 hover:bg-[var(--surface-2)] hover:text-t1"
        >
          <svg
            className="h-4 w-4"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={1.8}
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>

      <div className="flex flex-1 flex-col gap-4 overflow-y-auto p-4">
        {loading ? (
          <Skeleton className="h-24" />
        ) : error ? (
          <p className="rounded-lg border border-danger/30 px-3 py-2 text-[13px] text-danger">
            {error}
          </p>
        ) : agent ? (
          <>
            <div className="grid grid-cols-3 divide-x divide-[var(--border)] rounded-lg border border-[var(--border)]">
              <MiniStat
                label="Success"
                value={`${agent.success_rate.toFixed(1)}%`}
                valueClass={
                  agent.success_rate >= 95
                    ? "text-t1"
                    : agent.success_rate >= 80
                      ? "text-cost"
                      : "text-danger"
                }
              />
              <MiniStat label="Runs" value={agent.total_calls.toLocaleString()} />
              <MiniStat
                label="Failed"
                value={agent.failed.toLocaleString()}
                valueClass={agent.failed > 0 ? "text-danger" : "text-t1"}
              />
            </div>
            <div className="grid grid-cols-2 divide-x divide-[var(--border)] rounded-lg border border-[var(--border)]">
              <MiniStat
                label="Cost"
                value={agent.total_cost ? `$${agent.total_cost.toFixed(4)}` : "—"}
              />
              <MiniStat label="p95 latency" value={fmtMs(agent.latency?.p95)} />
            </div>

            {hourlyData.length > 0 && (
              <div>
                <p className="mb-2 text-xs text-t3">Runs, last 24h</p>
                <ResponsiveContainer width="100%" height={100}>
                  <BarChart
                    data={hourlyData}
                    margin={{ top: 2, right: 2, left: 0, bottom: 0 }}
                    barCategoryGap="20%"
                  >
                    <XAxis
                      dataKey="hour"
                      tick={{ fill: "var(--text-3)", fontSize: 10 }}
                      tickLine={false}
                      axisLine={false}
                      interval="preserveStartEnd"
                    />
                    <YAxis
                      tick={{ fill: "var(--text-3)", fontSize: 10 }}
                      tickLine={false}
                      axisLine={false}
                      allowDecimals={false}
                      width={22}
                    />
                    <RTooltip
                      content={({ active, payload, label }) => {
                        if (!active || !payload?.length) return null;
                        return (
                          <div className="rounded-md border border-[var(--border)] bg-surface px-2.5 py-1.5 text-xs">
                            <p className="text-t3">{label}</p>
                            <p className="font-mono text-t1">{payload[0]?.value} runs</p>
                            {payload[1]?.value > 0 && (
                              <p className="font-mono text-danger">{payload[1].value} failed</p>
                            )}
                          </div>
                        );
                      }}
                      cursor={{ fill: "var(--surface-2)" }}
                    />
                    <Bar
                      dataKey="runs"
                      radius={[2, 2, 0, 0]}
                      fill="var(--accent)"
                      fillOpacity={0.85}
                    />
                    <Bar dataKey="failed" radius={[2, 2, 0, 0]} fill="var(--danger)" />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}

            <AgentMonitoring agentId={agentId} />

            <AgentRecommendations agentId={agentId} />

            <div>
              <p className="mb-2 text-xs text-t3">Recent runs</p>
              <MiniRunsTable runs={runs} agentId={agentId} />
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}

AgentDetailPanel.propTypes = {
  agentId: PropTypes.string,
  onClose: PropTypes.func.isRequired,
};
