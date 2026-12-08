import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getRuns, downloadRuns } from "../api/runs";
import { getAgents, getAgentNames } from "../api/agents";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import usePolling from "../hooks/usePolling";
import {
  agentDisplayName,
  fmtDur,
  fmtRunCost,
  fmtTokens,
  timeSince,
  shortId,
} from "../lib/helpers";
import { PageHeader, Card, Dot, Tabs, Button, Empty, Skeleton, th } from "../components/ui";

const PAGE = 50;

export default function TracesPage() {
  const navigate = useNavigate();
  const [runs, setRuns] = useState([]);
  const [total, setTotal] = useState(0);
  const [agents, setAgents] = useState([]);
  const [names, setNames] = useState({});
  const [agent, setAgent] = useState(
    () => new URLSearchParams(window.location.search).get("agent") || ""
  );
  // Overview links arrive with ?status=failed so the list opens already filtered.
  const [status, setStatus] = useState(
    () => new URLSearchParams(window.location.search).get("status") || "all"
  );
  const [loading, setLoading] = useState(true);
  const [more, setMore] = useState(false);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState(null);

  const params = useCallback(
    (offset) => ({
      limit: PAGE,
      offset,
      ...(agent ? { agent_id: agent } : {}),
      ...(status !== "all" ? { status } : {}),
    }),
    [agent, status]
  );

  const refresh = useCallback(async () => {
    try {
      const { data } = await getRuns(params(0));
      // Keep anything the user already paged in below the first page.
      setRuns((prev) => [...data.runs, ...prev.slice(PAGE)]);
      setTotal(data.total);
      setError(null);
    } catch {
      setError("Failed to load traces");
    } finally {
      setLoading(false);
    }
  }, [params]);

  // A filter change starts over and fetches at once instead of waiting for the next poll.
  useEffect(() => {
    setLoading(true);
    setRuns([]);
    refresh();
  }, [refresh]);

  usePolling(refresh, 10_000);

  useEffect(() => {
    Promise.all([getAgents(), getAgentNames()])
      .then(([a, n]) => {
        setAgents(a.data);
        setNames(n.data);
      })
      .catch(() => {});
  }, []);

  const loadMore = async () => {
    setMore(true);
    try {
      const { data } = await getRuns(params(runs.length));
      setRuns((prev) => [...prev, ...data.runs]);
      setTotal(data.total);
    } finally {
      setMore(false);
    }
  };

  const exportAs = async (format) => {
    setExporting(format);
    try {
      const { limit: _l, offset: _o, ...filters } = params(0);
      await downloadRuns(filters, format);
    } catch {
      setError("The export failed. Try again.");
    } finally {
      setExporting("");
    }
  };

  const open = (r) =>
    navigate(`/traces/${encodeURIComponent(r.trace_id)}?agent=${encodeURIComponent(r.agent_id)}`);

  return (
    <AppLayout>
      <Seo
        title="Traces | AgentMetrics"
        description="Every run your agents made, with the steps inside it."
        path="/traces"
        app
        robots="noindex,nofollow"
      />

      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-6 sm:px-6">
        <PageHeader title="Traces" />

        <div className="flex flex-wrap items-center gap-2">
          <Tabs
            value={status}
            onChange={setStatus}
            items={[
              { id: "all", label: "All" },
              { id: "failed", label: "Failed" },
            ]}
          />
          <select
            value={agent}
            onChange={(e) => setAgent(e.target.value)}
            aria-label="Agent"
            className="ml-auto h-8 rounded-lg border border-[var(--border)] bg-surface pl-2 pr-6 text-[13px] text-t2 focus:border-accent focus:outline-none"
          >
            <option value="">All agents</option>
            {agents.map((a) => (
              <option key={a.agent_id} value={a.agent_id}>
                {agentDisplayName(a.agent_id, names)}
              </option>
            ))}
          </select>
          {/* Exports what the filters above select, up to 10,000 runs. JSON includes each run's steps. */}
          <Button onClick={() => exportAs("csv")} disabled={!!exporting || total === 0}>
            {exporting === "csv" ? "Preparing…" : "Export CSV"}
          </Button>
          <Button onClick={() => exportAs("jsonl")} disabled={!!exporting || total === 0}>
            {exporting === "jsonl" ? "Preparing…" : "Export JSON"}
          </Button>
        </div>

        {error && (
          <p className="rounded-lg border border-danger/30 px-3 py-2 text-[13px] text-danger">
            {error}
          </p>
        )}

        <Card pad={false}>
          {loading ? (
            <div className="space-y-2 p-4">
              {[...Array(4)].map((_, i) => (
                <Skeleton key={i} className="h-9" />
              ))}
            </div>
          ) : runs.length === 0 ? (
            <Empty>No traces yet.</Empty>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-[var(--border)]">
                    <th className={th}>Run</th>
                    <th className={th}>Agent</th>
                    <th className={`${th} text-right`}>Steps</th>
                    <th className={`${th} text-right`}>Duration</th>
                    <th className={`${th} text-right`}>Tokens</th>
                    <th className={`${th} text-right`}>Cost</th>
                    <th className={`${th} text-right`}>When</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((r) => (
                    <tr
                      key={`${r.agent_id}:${r.trace_id}:${r.timestamp}`}
                      onClick={() => open(r)}
                      className="cursor-pointer border-b border-[var(--border-muted)] last:border-0 hover:bg-[var(--surface-2)]"
                    >
                      <td className="px-4 py-2.5">
                        <span className="inline-flex items-center gap-2.5">
                          <Dot tone={r.status === "success" ? "ok" : "bad"} />
                          <span className="font-mono text-xs text-t1">{shortId(r.trace_id)}</span>
                          {r.status !== "success" && (
                            <span className="text-xs text-danger">{r.status}</span>
                          )}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 text-[13px] text-t2">
                        {agentDisplayName(r.agent_id, names)}
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">
                        {r.span_count || r.step_count || "—"}
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">
                        {fmtDur(r.duration_ms)}
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">
                        {r.input_tokens != null || r.output_tokens != null
                          ? `${fmtTokens(r.input_tokens)} → ${fmtTokens(r.output_tokens)}`
                          : "—"}
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">
                        {fmtRunCost(r, 4)}
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t3">
                        {r.timestamp ? timeSince(r.timestamp) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        {runs.length < total && (
          <div className="flex items-center justify-center gap-3 text-xs text-t3">
            <span>
              {runs.length} of {total}
            </span>
            <Button onClick={loadMore} disabled={more}>
              {more ? "Loading…" : "Load more"}
            </Button>
          </div>
        )}
      </div>
    </AppLayout>
  );
}
