import { useCallback, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { getAgents, deleteAgent, getAgentNames, renameAgent } from "../api/agents";
import { getMonitoring } from "../api/monitoring";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import usePolling from "../hooks/usePolling";
import AgentDetailPanel from "../components/AgentDetailPanel";
import { agentDisplayName, timeSince, healthOf, parseTime } from "../lib/helpers";
import { PageHeader, Card, Dot, Tabs, Empty, Skeleton, th } from "../components/ui";

const TONE = { healthy: "ok", degraded: "warn", critical: "bad" };

const SORTS = [
  ["cost_desc", "Cost"],
  ["uptime_asc", "Worst uptime"],
  ["failures_desc", "Failures"],
  ["runs_desc", "Runs"],
  ["recent", "Recent"],
];

function sortAgents(agents, key) {
  const copy = [...agents];
  const by = {
    cost_desc: (a, b) => b.total_cost - a.total_cost,
    uptime_asc: (a, b) => a.success_rate - b.success_rate,
    failures_desc: (a, b) => b.failed - a.failed,
    runs_desc: (a, b) => b.total_calls - a.total_calls,
    recent: (a, b) =>
      (parseTime(b.last_seen)?.getTime() ?? 0) - (parseTime(a.last_seen)?.getTime() ?? 0),
  }[key];
  return by ? copy.sort(by) : copy;
}

const isIdle = (a) => {
  const secs = a.last_seen ? (Date.now() - parseTime(a.last_seen)) / 1000 : Infinity;
  return secs > 3600;
};

function IconButton({ title, onClick, danger, children }) {
  return (
    <button
      title={title}
      aria-label={title}
      onClick={onClick}
      className={`rounded-md p-1.5 text-t3 transition-colors hover:bg-[var(--surface-2)] ${danger ? "hover:text-danger" : "hover:text-t1"}`}
    >
      {children}
    </button>
  );
}

function AgentRow({ agent, namesMap, silent, onOpen, onDelete, onRename }) {
  const [renaming, setRenaming] = useState(false);
  const [nameInput, setNameInput] = useState("");
  const tone = TONE[healthOf(agent.success_rate)];
  const hasCustomName = !!namesMap[agent.agent_id];

  const save = async () => {
    const { data } = await renameAgent(agent.agent_id, nameInput);
    onRename(data);
    setRenaming(false);
  };

  const remove = async (e) => {
    e.stopPropagation();
    if (!window.confirm(`Delete all data for agent "${agent.agent_id}"? This cannot be undone.`))
      return;
    await deleteAgent(agent.agent_id);
    onDelete(agent.agent_id);
  };

  const mono = "px-4 py-2.5 text-right font-mono text-[13px] tabular-nums";

  return (
    <tr
      onClick={() => !renaming && onOpen()}
      className="group cursor-pointer border-b border-[var(--border-muted)] last:border-0 hover:bg-[var(--surface-2)]"
    >
      <td className="px-4 py-2.5 text-[13px] text-t1">
        {renaming ? (
          <input
            autoFocus
            value={nameInput}
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => setNameInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") save();
              if (e.key === "Escape") setRenaming(false);
            }}
            onBlur={() => setRenaming(false)}
            placeholder="Display name"
            className="h-7 w-48 rounded-md border border-[var(--border-strong)] bg-transparent px-2 text-[13px] text-t1 focus:border-accent focus:outline-none"
          />
        ) : (
          <span className="inline-flex items-center gap-2.5">
            <Dot tone={tone} />
            <span>{agentDisplayName(agent.agent_id, namesMap)}</span>
            {hasCustomName && (
              <span className="font-mono text-[11px] text-t3">{agent.agent_id}</span>
            )}
            {silent && (
              <span className="rounded border border-danger/40 px-1.5 text-[11px] text-danger">
                silent
              </span>
            )}
          </span>
        )}
      </td>
      <td className={`${mono} text-t2`}>{agent.total_calls.toLocaleString()}</td>
      <td
        className={`${mono} ${tone === "bad" ? "text-danger" : tone === "warn" ? "text-cost" : "text-t1"}`}
      >
        {agent.success_rate.toFixed(1)}%
      </td>
      <td className={`${mono} ${agent.failed > 0 ? "text-danger" : "text-t3"}`}>
        {agent.failed.toLocaleString()}
      </td>
      <td className={`${mono} text-t2`}>
        {agent.total_cost ? `$${agent.total_cost.toFixed(4)}` : "—"}
      </td>
      <td className={`${mono} text-t3`}>
        {agent.last_seen ? timeSince(agent.last_seen) : "never"}
      </td>
      <td className="w-20 px-2 text-right">
        <span className="inline-flex opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
          <IconButton
            title="Rename"
            onClick={(e) => {
              e.stopPropagation();
              setNameInput(namesMap[agent.agent_id] || "");
              setRenaming(true);
            }}
          >
            <svg
              className="h-3.5 w-3.5"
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
          </IconButton>
          <IconButton title="Delete" danger onClick={remove}>
            <svg
              className="h-3.5 w-3.5"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={1.8}
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M19 7l-.9 12.1A2 2 0 0116.1 21H7.9a2 2 0 01-2-1.9L5 7m5 4v6m4-6v6M9 7h6m-7 0a1 1 0 011-1h4a1 1 0 011 1"
              />
            </svg>
          </IconButton>
        </span>
      </td>
    </tr>
  );
}

export default function AgentsPage() {
  const navigate = useNavigate();
  const params = useParams();
  const selectedId = params.agentId ? decodeURIComponent(params.agentId) : null;

  const [agents, setAgents] = useState([]);
  const [namesMap, setNamesMap] = useState({});
  // Agents the server has found silent, by id. A failure to read it must not hide the list.
  const [silent, setSilent] = useState(() => new Set());
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [search, setSearch] = useState("");
  const [sortKey, setSortKey] = useState("cost_desc");
  // Overview links arrive with ?status=critical so the list opens already filtered.
  const [status, setStatus] = useState(
    () => new URLSearchParams(window.location.search).get("status") || "all"
  );

  const fetchAgents = useCallback(async () => {
    try {
      const [agentsRes, namesRes] = await Promise.all([getAgents(), getAgentNames()]);
      setAgents(agentsRes.data);
      setNamesMap(namesRes.data);
      setError(null);
      getMonitoring()
        .then((res) =>
          setSilent(
            new Set(
              res.data.agents
                .filter((m) => m.enabled && m.status === "silent")
                .map((m) => m.agent_id)
            )
          )
        )
        .catch(() => {});
    } catch (err) {
      if (err.response?.status === 401) setAgents([]);
      else
        setAgents((prev) => {
          if (prev.length) setError("Failed to refresh agents");
          return prev;
        });
    } finally {
      setLoading(false);
    }
  }, []);

  usePolling(fetchAgents, 10_000);

  const q = search.trim().toLowerCase();
  const filtered = sortAgents(
    agents.filter((a) => {
      if (
        status === "silent"
          ? !silent.has(a.agent_id)
          : status === "idle"
            ? !isIdle(a)
            : status !== "all" && healthOf(a.success_rate) !== status
      )
        return false;
      return (
        !q ||
        a.agent_id.toLowerCase().includes(q) ||
        agentDisplayName(a.agent_id, namesMap).toLowerCase().includes(q)
      );
    }),
    sortKey
  );

  const count = (fn) => agents.filter(fn).length;
  const tabs = [
    { id: "all", label: "All", count: agents.length },
    {
      id: "healthy",
      label: "Healthy",
      count: count((a) => healthOf(a.success_rate) === "healthy"),
    },
    {
      id: "degraded",
      label: "Degraded",
      count: count((a) => healthOf(a.success_rate) === "degraded"),
    },
    {
      id: "critical",
      label: "Critical",
      count: count((a) => healthOf(a.success_rate) === "critical"),
    },
    { id: "idle", label: "Idle", count: count(isIdle) },
    ...(silent.size
      ? [{ id: "silent", label: "Silent", count: count((a) => silent.has(a.agent_id)) }]
      : []),
  ];

  const close = () => navigate("/agents");

  return (
    <AppLayout>
      <Seo
        title="Agents | AgentMetrics"
        description="All tracked AI agents with health, cost, and reliability metrics."
        path="/agents"
        app
        robots="noindex,nofollow"
      />

      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-6 sm:px-6">
        <PageHeader title="Agents" />

        {error && (
          <p className="rounded-lg border border-danger/30 px-3 py-2 text-[13px] text-danger">
            {error}
          </p>
        )}

        {agents.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <Tabs value={status} onChange={setStatus} items={tabs} />
            <div className="ml-auto flex items-center gap-2">
              <input
                type="search"
                placeholder="Search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="h-8 w-40 rounded-lg border border-[var(--border)] bg-transparent px-3 text-[13px] text-t1 placeholder:text-t3 focus:border-accent focus:outline-none sm:w-52"
              />
              <select
                value={sortKey}
                onChange={(e) => setSortKey(e.target.value)}
                aria-label="Sort"
                className="h-8 rounded-lg border border-[var(--border)] bg-surface pl-2 pr-6 text-[13px] text-t2 focus:border-accent focus:outline-none"
              >
                {SORTS.map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </div>
          </div>
        )}

        <Card pad={false}>
          {loading ? (
            <div className="space-y-2 p-4">
              {[...Array(3)].map((_, i) => (
                <Skeleton key={i} className="h-9" />
              ))}
            </div>
          ) : filtered.length === 0 ? (
            <Empty>{agents.length === 0 ? "No agents yet." : "No matches."}</Empty>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-[var(--border)]">
                    <th className={th}>Agent</th>
                    <th className={`${th} text-right`}>Runs</th>
                    <th className={`${th} text-right`}>Success</th>
                    <th className={`${th} text-right`}>Failed</th>
                    <th className={`${th} text-right`}>Cost</th>
                    <th className={`${th} text-right`}>Seen</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((a) => (
                    <AgentRow
                      key={a.agent_id}
                      agent={a}
                      namesMap={namesMap}
                      silent={silent.has(a.agent_id)}
                      onOpen={() => navigate(`/agents/${encodeURIComponent(a.agent_id)}`)}
                      onDelete={(id) => setAgents((prev) => prev.filter((x) => x.agent_id !== id))}
                      onRename={setNamesMap}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      {/* Detail opens over the list, so the table never gets squeezed. */}
      {selectedId && (
        <div className="fixed inset-0 z-40 flex justify-end">
          <button aria-label="Close" onClick={close} className="absolute inset-0 bg-black/40" />
          <div className="relative flex h-full w-full max-w-xl flex-col overflow-hidden border-l border-[var(--border)] bg-surface">
            <AgentDetailPanel agentId={selectedId} onClose={close} />
          </div>
        </div>
      )}
    </AppLayout>
  );
}
