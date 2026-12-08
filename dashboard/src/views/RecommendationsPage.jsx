import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  getRecommendations,
  getRecommendationSettings,
  updateRecommendationSettings,
  getAgentNames,
} from "../api/agents";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import usePolling from "../hooks/usePolling";
import { agentDisplayName, parseTime, timeSince } from "../lib/helpers";
import {
  AREAS,
  ACTIVE,
  PRIORITY_LABEL,
  SEVERITY_TONE,
  fmtSaving,
  recPath,
} from "../components/RecParts";
import {
  PageHeader,
  Card,
  Dot,
  Meta,
  Stat,
  StatStrip,
  Switch,
  Tabs,
  Tag,
  Empty,
  Skeleton,
} from "../components/ui";

const TABS = [
  { id: "open", label: "Open" },
  { id: "in_progress", label: "In progress" },
  { id: "snoozed", label: "Snoozed" },
  { id: "dismissed", label: "Dismissed" },
  { id: "done", label: "Done" },
];
const EMPTY = {
  open: "Nothing to act on",
  in_progress: "Nothing in progress",
  snoozed: "Nothing snoozed",
  dismissed: "Nothing dismissed",
  done: "Nothing fixed yet",
};
const day = (d) => parseTime(d)?.toLocaleDateString("en-US", { month: "short", day: "numeric" });

function Notify() {
  const [on, setOn] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    getRecommendationSettings()
      .then(({ data }) => setOn(data.notify))
      .catch(() => setOn(null));
  }, []);

  const change = async (next) => {
    setSaving(true);
    try {
      const { data } = await updateRecommendationSettings(next);
      setOn(data.notify);
    } finally {
      setSaving(false);
    }
  };

  if (on === null) return null;
  return (
    <div className="flex items-center gap-3">
      <div className="text-right">
        <p className="text-[13px] text-t1">Send new high-priority recommendations to my channels</p>
        <p className="text-xs text-t3">Each one is sent once.</p>
      </div>
      <Switch
        checked={on}
        onChange={change}
        disabled={saving}
        label="Send new high-priority recommendations to my channels"
      />
    </div>
  );
}

function Row({ rec, names, onOpen, done }) {
  return (
    <li className="border-b border-[var(--border-muted)] last:border-0">
      <button
        onClick={() => onOpen(rec)}
        className="group flex w-full items-start gap-6 px-5 py-4 text-left transition-colors hover:bg-[var(--surface-2)]"
      >
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium text-t1">{rec.title}</span>
          <span className="mt-1 block break-words text-[13px] leading-5 text-t2">
            {done && rec.fixed_note ? rec.fixed_note : rec.summary}
          </span>
          <Meta
            className="mt-3 text-xs text-t3"
            items={[
              <span key="a" className="font-mono text-t2">
                {rec.agent_id ? agentDisplayName(rec.agent_id, names) : "All agents"}
              </span>,
              <Tag key="t">{rec.area}</Tag>,
              done ? `Fixed ${day(rec.resolved_at)}` : `First seen ${timeSince(rec.first_seen_at)}`,
            ]}
          />
        </span>
        {rec.estimated_savings_usd > 0 && (
          <span className="shrink-0 text-right">
            <span className="block font-mono text-sm text-t1">
              {fmtSaving(rec.estimated_savings_usd)}
            </span>
            <span className="mt-0.5 block text-[11px] text-t3">Estimated saving</span>
          </span>
        )}
      </button>
    </li>
  );
}

// One block per priority, so the worst come first and the label is said once, not on every row.
function Group({ priority, items, names, onOpen }) {
  return (
    <Card pad={false}>
      <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-3">
        <span className="flex items-center gap-2.5 text-[13px] font-medium text-t1">
          <Dot tone={SEVERITY_TONE[priority]} />
          {PRIORITY_LABEL[priority]}
        </span>
        <span className="font-mono text-xs text-t3">{items.length}</span>
      </div>
      <ul>
        {items.map((r) => (
          <Row key={r.id} rec={r} names={names} onOpen={onOpen} />
        ))}
      </ul>
    </Card>
  );
}

export default function RecommendationsPage() {
  const navigate = useNavigate();
  const [recs, setRecs] = useState([]);
  const [names, setNames] = useState({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [tab, setTab] = useState("open");
  const [area, setArea] = useState("All");

  const load = useCallback(async () => {
    try {
      const [r, n] = await Promise.allSettled([getRecommendations(), getAgentNames()]);
      if (r.status === "fulfilled") {
        setRecs(r.value.data);
        setError(null);
      } else if (![404, 401].includes(r.reason?.response?.status))
        setError("Failed to load recommendations");
      if (n.status === "fulfilled") setNames(n.value.data ?? {});
    } finally {
      setLoading(false);
    }
  }, []);

  usePolling(load, 30_000);

  const open = (rec) => navigate(recPath(rec));
  const inArea = recs.filter((r) => area === "All" || r.area === area);
  const shown = inArea.filter((r) => r.status === tab);
  const active = recs.filter((r) => ACTIVE.includes(r.status));
  const savings = active.reduce((s, r) => s + (r.estimated_savings_usd || 0), 0);

  return (
    <AppLayout>
      <Seo
        title="Recommendations | AgentMetrics"
        description="What to do to fix and save across your agents."
        path="/recommendations"
        app
        robots="noindex,nofollow"
      />
      <div className="mx-auto flex max-w-5xl flex-col gap-6 px-4 py-6 sm:px-6">
        <PageHeader title="Recommendations">
          <Notify />
        </PageHeader>

        {!loading && (
          <StatStrip>
            <Stat label="To do" value={active.length} />
            <Stat
              label="High priority"
              value={active.filter((r) => r.priority === "high").length}
              tone={active.some((r) => r.priority === "high") ? "bad" : undefined}
            />
            <Stat
              label="Estimated savings"
              value={savings > 0 ? fmtSaving(savings) : "—"}
              delta={savings > 0 ? "based on your runs so far" : undefined}
            />
            <Stat label="Done" value={recs.filter((r) => r.status === "done").length} />
          </StatStrip>
        )}
        {error && (
          <p className="rounded-lg border border-danger/30 px-3 py-2 text-[13px] text-danger">
            {error}
          </p>
        )}

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <Tabs
            value={tab}
            onChange={setTab}
            items={TABS.map((t) => ({
              ...t,
              count: inArea.filter((r) => r.status === t.id).length || null,
            }))}
          />
          <div className="flex flex-wrap gap-1.5">
            {["All", ...AREAS].map((a) => (
              <button
                key={a}
                onClick={() => setArea(a)}
                className={`h-8 rounded-lg border px-3 text-[13px] transition-colors ${
                  area === a
                    ? "border-[var(--border-strong)] bg-[var(--surface-2)] font-medium text-t1"
                    : "border-[var(--border)] text-t2 hover:text-t1"
                }`}
              >
                {a}
              </button>
            ))}
          </div>
        </div>

        {loading ? (
          <Skeleton className="h-40" />
        ) : shown.length === 0 ? (
          <Card>
            <Empty>{EMPTY[tab]}</Empty>
          </Card>
        ) : tab === "open" || tab === "in_progress" ? (
          <div className="flex flex-col gap-4">
            {["high", "medium", "low"].map((p) => {
              const items = shown.filter((r) => r.priority === p);
              return items.length ? (
                <Group key={p} priority={p} items={items} names={names} onOpen={open} />
              ) : null;
            })}
          </div>
        ) : (
          <Card pad={false}>
            <ul>
              {shown.map((r) => (
                <Row key={r.id} rec={r} names={names} onOpen={open} done={tab === "done"} />
              ))}
            </ul>
          </Card>
        )}
      </div>
    </AppLayout>
  );
}
