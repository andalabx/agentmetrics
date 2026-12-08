import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { parseTime } from "../lib/helpers";
import { METRIC_CONFIG, OP_SYMBOL, fmtValue } from "../lib/alerts";
import {
  getAlertRules,
  createAlertRule,
  updateAlertRule,
  deleteAlertRule,
  getAlertHistory,
} from "../api/alerts";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import Channels from "../components/Channels";
import { PageHeader, Card, Button, Dot, Empty, Skeleton, th } from "../components/ui";

const METRICS = Object.entries(METRIC_CONFIG).map(([value, c]) => ({
  value,
  label: c.label,
  hint: c.hint,
}));
const OPERATORS = [
  { value: "gt", label: "greater than (>)" },
  { value: "gte", label: "at least (≥)" },
  { value: "lt", label: "less than (<)" },
  { value: "lte", label: "at most (≤)" },
];
const EMPTY_FORM = {
  name: "",
  metric: "error_rate",
  operator: "gt",
  threshold: "",
  window_minutes: 60,
  notify_email: false,
};

const input =
  "h-9 w-full rounded-lg border border-[var(--border)] bg-transparent px-3 text-[13px] text-t1 placeholder:text-t3 focus:border-accent focus:outline-none";

function ago(dateStr) {
  const secs = Math.floor((Date.now() - parseTime(dateStr)) / 1000);
  if (secs < 60) return `${secs}s ago`;
  if (secs < 3600) return `${Math.floor(secs / 60)}m ago`;
  if (secs < 86400) return `${Math.floor(secs / 3600)}h ago`;
  return parseTime(dateStr).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function Toggle({ on, onChange, disabled }) {
  return (
    <button
      role="switch"
      aria-checked={on}
      onClick={onChange}
      disabled={disabled}
      className={`relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-50 ${on ? "bg-accent" : "bg-[var(--border-strong)]"}`}
    >
      <span
        className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${on ? "left-[18px]" : "left-0.5"}`}
      />
    </button>
  );
}

function RuleRow({ rule, onToggle, onDelete, onThresholdSave }) {
  const cfg = METRIC_CONFIG[rule.metric] ?? METRIC_CONFIG.run_count;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(String(rule.threshold));
  const [busy, setBusy] = useState(false);

  const save = async () => {
    const val = parseFloat(draft);
    if (Number.isNaN(val)) return;
    setBusy(true);
    try {
      await onThresholdSave(rule.id, val);
      setEditing(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <tr
      className={`border-b border-[var(--border-muted)] last:border-0 ${rule.enabled ? "" : "opacity-50"}`}
    >
      <td className="px-4 py-2.5 text-[13px] text-t1">{rule.name}</td>
      <td className="px-4 py-2.5 text-[13px] text-t2">
        {cfg.label} {OP_SYMBOL[rule.operator] ?? rule.operator}{" "}
        {editing ? (
          <input
            autoFocus
            type="number"
            step="any"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") save();
              if (e.key === "Escape") {
                setEditing(false);
                setDraft(String(rule.threshold));
              }
            }}
            onBlur={() => !busy && setEditing(false)}
            className="h-7 w-24 rounded-md border border-accent bg-transparent px-2 font-mono text-xs text-t1 focus:outline-none"
          />
        ) : (
          <button
            onClick={() => setEditing(true)}
            title="Edit threshold"
            className="font-mono text-t1 underline decoration-dotted underline-offset-4 hover:text-accent"
          >
            {cfg.fmt(rule.threshold)}
          </button>
        )}
      </td>
      <td className="px-4 py-2.5 font-mono text-xs text-t3">{rule.window_minutes}m</td>
      <td className="px-4 py-2.5">
        <div className="flex items-center justify-end gap-3">
          <Toggle on={rule.enabled} onChange={() => onToggle(rule.id, !rule.enabled)} />
          <button
            onClick={() => window.confirm(`Delete "${rule.name}"?`) && onDelete(rule.id)}
            title="Delete"
            aria-label="Delete"
            className="rounded-md p-1.5 text-t3 hover:bg-[var(--surface-2)] hover:text-danger"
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
                d="M19 7l-.9 12.1A2 2 0 0116.1 21H7.9a2 2 0 01-2-1.9L5 7m5 4v6m4-6v6M9 7h6m-7 0a1 1 0 011-1h4a1 1 0 011 1"
              />
            </svg>
          </button>
        </div>
      </td>
    </tr>
  );
}

export default function AlertsPage() {
  const navigate = useNavigate();
  const [rules, setRules] = useState([]);
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState(null);

  useEffect(() => {
    (async () => {
      const [rulesRes, histRes] = await Promise.allSettled([getAlertRules(), getAlertHistory()]);
      if (rulesRes.status === "fulfilled") setRules(rulesRes.value.data);
      else if (rulesRes.reason?.response?.status !== 404) setError("Failed to load alert rules");
      if (histRes.status === "fulfilled") setHistory(histRes.value.data);
      setLoading(false);
    })();
  }, []);

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!form.threshold || Number.isNaN(Number(form.threshold))) {
      setFormError("Threshold must be a number.");
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      const { data } = await createAlertRule({
        ...form,
        threshold: Number(form.threshold),
        window_minutes: Number(form.window_minutes),
      });
      setRules((prev) => [...prev, data]);
      setForm(EMPTY_FORM);
      setShowForm(false);
    } catch {
      setFormError("Failed to create rule.");
    } finally {
      setSaving(false);
    }
  };

  const patch = async (id, body) => {
    await updateAlertRule(id, body);
    setRules((prev) => prev.map((r) => (r.id === id ? { ...r, ...body } : r)));
  };

  const handleDelete = async (id) => {
    try {
      await deleteAlertRule(id);
      setRules((prev) => prev.filter((r) => r.id !== id));
    } catch {
      setError("Failed to delete rule.");
    }
  };

  const field = (key, value) => setForm((f) => ({ ...f, [key]: value }));

  return (
    <AppLayout>
      <Seo
        title="Alerts | AgentMetrics"
        description="Alert rules and history for your AI agents."
        path="/alerts"
        app
        robots="noindex,nofollow"
      />

      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-6 sm:px-6">
        <PageHeader title="Alerts">
          <Button onClick={() => setShowForm((v) => !v)}>{showForm ? "Cancel" : "New rule"}</Button>
        </PageHeader>

        {error && (
          <p className="rounded-lg border border-danger/30 px-3 py-2 text-[13px] text-danger">
            {error}
          </p>
        )}

        {showForm && (
          <Card title="New rule">
            <form onSubmit={handleCreate} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="text-xs text-t3 sm:col-span-2 lg:col-span-4">
                Name
                <input
                  required
                  value={form.name}
                  onChange={(e) => field("name", e.target.value)}
                  placeholder="Weekend cost spike"
                  className={`${input} mt-1`}
                />
              </label>
              <label className="text-xs text-t3">
                Metric
                <select
                  value={form.metric}
                  onChange={(e) => field("metric", e.target.value)}
                  className={`${input} mt-1`}
                >
                  {METRICS.map((m) => (
                    <option key={m.value} value={m.value}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-t3">
                Condition
                <select
                  value={form.operator}
                  onChange={(e) => field("operator", e.target.value)}
                  className={`${input} mt-1`}
                >
                  {OPERATORS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-t3">
                Threshold <span className="text-t3">({METRIC_CONFIG[form.metric]?.hint})</span>
                <input
                  type="number"
                  step="any"
                  required
                  value={form.threshold}
                  onChange={(e) => field("threshold", e.target.value)}
                  className={`${input} mt-1`}
                />
              </label>
              <label className="text-xs text-t3">
                Window (min)
                <input
                  type="number"
                  min="5"
                  required
                  value={form.window_minutes}
                  onChange={(e) => field("window_minutes", e.target.value)}
                  className={`${input} mt-1`}
                />
              </label>
              {formError && (
                <p className="text-[13px] text-danger sm:col-span-2 lg:col-span-4">{formError}</p>
              )}
              <div className="sm:col-span-2 lg:col-span-4">
                <Button variant="primary" type="submit" disabled={saving}>
                  {saving ? "Creating…" : "Create rule"}
                </Button>
              </div>
            </form>
          </Card>
        )}

        <Card title="Rules" pad={false}>
          {loading ? (
            <div className="space-y-2 p-4">
              {[...Array(3)].map((_, i) => (
                <Skeleton key={i} className="h-8" />
              ))}
            </div>
          ) : rules.length === 0 ? (
            <Empty>No rules yet.</Empty>
          ) : (
            <div className="mt-2 overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-[var(--border)]">
                    <th className={th}>Name</th>
                    <th className={th}>Condition</th>
                    <th className={th}>Window</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rules.map((rule) => (
                    <RuleRow
                      key={rule.id}
                      rule={rule}
                      onToggle={(id, enabled) => patch(id, { enabled })}
                      onDelete={handleDelete}
                      onThresholdSave={(id, threshold) => patch(id, { threshold })}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Channels />

        {!loading && history.length > 0 && (
          <Card title="History" pad={false}>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-[var(--border)]">
                    <th className={th}>Rule</th>
                    <th className={th}>Agent</th>
                    <th className={`${th} text-right`}>Value</th>
                    <th className={`${th} text-right`}>When</th>
                  </tr>
                </thead>
                <tbody>
                  {history.map((e) => (
                    <tr
                      key={e.id}
                      onClick={() => navigate(`/alerts/${e.id}`)}
                      className="cursor-pointer border-b border-[var(--border-muted)] last:border-0 hover:bg-[var(--surface-2)]"
                    >
                      <td className="px-4 py-2.5 text-[13px] text-t1">
                        <span className="inline-flex items-center gap-2">
                          <Dot tone="bad" />
                          {e.rule_name || "Unnamed rule"}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 font-mono text-xs text-t2">{e.agent_id || "—"}</td>
                      <td className="px-4 py-2.5 text-right font-mono text-[13px] tabular-nums text-danger">
                        {fmtValue(e.metric, e.value)}
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono text-xs text-t3">
                        {ago(e.fired_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        )}
      </div>
    </AppLayout>
  );
}
