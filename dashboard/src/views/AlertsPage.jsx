import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import { useLiveAlertsData } from "../hooks/useLiveAlertsData";

function stateTone(enabled) {
  return enabled ? "text-accent bg-accent/10 border-accent/20" : "text-[var(--text-2)] bg-[var(--surface-2)] border-[var(--border)]";
}

function timeAgo(value) {
  if (!value) return "—";
  const seconds = Math.max(0, Math.floor((Date.now() - new Date(value).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

export default function AlertsPage() {
  const { loading, history, rulesFailed, displayedRules, connection } = useLiveAlertsData();
  const enabledCount = displayedRules.filter((rule) => rule.enabled).length;

  return (
    <AppLayout>
      <Seo title="Alerts | AgentMetrics" description="Alert rules and alert history." path="/alerts" app robots="noindex,nofollow" />

      <div className="px-5 py-5 sm:px-7 lg:px-10 lg:py-6">
        <div className="mb-6 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <h1 className="text-[34px] font-semibold tracking-tight text-[var(--text-1)]">Alerts</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[var(--text-2)]">Monitor alert rules, see what is enabled, and review recent alert history.</p>
          </div>
          <div className="flex items-center gap-3 text-sm text-[var(--text-2)]">
            {rulesFailed ? <span>Previewing fallback rules</span> : <span>{enabledCount} active rules</span>}
            <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-2 ${connection === "connected" ? "border-accent/20 bg-accent/10 text-accent" : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"}`}>
              <span className={`inline-flex h-2 w-2 rounded-full ${connection === "connected" ? "bg-accent" : "bg-[var(--text-3)]"}`} />
              {connection === "connected" ? "Live" : "Reconnecting"}
            </span>
          </div>
        </div>

        <section className="grid gap-4 md:grid-cols-3">
          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-4 py-3">
            <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">Configured rules</div>
            <div className="mt-2 text-2xl font-semibold text-[var(--text-1)]">{loading ? "…" : displayedRules.length}</div>
          </div>
          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-4 py-3">
            <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">Active rules</div>
            <div className="mt-2 text-2xl font-semibold text-[var(--text-1)]">{loading ? "…" : enabledCount}</div>
          </div>
          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] px-4 py-3">
            <div className="text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)]">Recent triggers</div>
            <div className="mt-2 text-2xl font-semibold text-[var(--text-1)]">{loading ? "…" : history.length}</div>
          </div>
        </section>

        {rulesFailed ? (
          <div className="mt-4 rounded-sm border border-yellow-300/20 bg-yellow-300/10 px-4 py-3 text-sm text-yellow-100">
            The rules endpoint is currently unavailable, so this screen is showing fallback preview cards while the live history feed continues to use real data.
          </div>
        ) : null}

        <section className="mt-6 grid gap-6 xl:grid-cols-[0.95fr,1.05fr]">
          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)] p-5">
            <div className="mb-5">
              <h2 className="text-lg font-medium text-[var(--text-1)]">Rules</h2>
              <p className="text-sm text-[var(--text-3)]">Current alert thresholds and status</p>
            </div>
            <div className="space-y-4">
              {displayedRules.length ? displayedRules.map((rule) => (
                <div key={rule.id} className="rounded-sm border border-[var(--border)] bg-[var(--surface-2)]/55 p-4">
                  <div className="flex items-start justify-between gap-4">
                    <div>
                      <div className="text-base font-medium text-[var(--text-1)]">{rule.name}</div>
                      <div className="mt-1 text-sm text-[var(--text-3)]">
                        {rule.metric} {rule.operator || "gt"} {rule.threshold} in {rule.window_minutes}m
                      </div>
                    </div>
                    <span className={`inline-flex rounded-full border px-2.5 py-1 text-xs ${stateTone(rule.enabled)}`}>
                      {rule.enabled ? "Active" : "Paused"}
                    </span>
                  </div>
                </div>
              )) : (
                <div className="rounded-sm border border-[var(--border)] bg-[var(--surface-2)]/40 px-4 py-8 text-sm text-[var(--text-3)]">
                  No alert rules are configured yet.
                </div>
              )}
            </div>
          </div>

          <div className="rounded-sm border border-[var(--border)] bg-[var(--surface)]">
            <div className="border-b border-[var(--border)] px-5 py-4">
              <h2 className="text-lg font-medium text-[var(--text-1)]">History</h2>
              <p className="text-sm text-[var(--text-3)]">Most recent alert events</p>
            </div>

            <div className="hidden grid-cols-[1.2fr,1fr,0.8fr] gap-3 border-b border-[var(--border)] px-5 py-3 text-[11px] uppercase tracking-[0.16em] text-[var(--text-3)] lg:grid">
              <div>Rule</div>
              <div>Metric</div>
              <div>When</div>
            </div>

            <div>
              {history.length ? history.map((event, index) => (
                <div key={event.id || `${event.rule_name || "rule"}-${event.fired_at || index}`} className="grid gap-3 border-b border-[var(--border)] px-5 py-4 last:border-b-0 lg:grid-cols-[1.2fr,1fr,0.8fr] lg:items-center">
                  <div>
                    <div className="text-sm text-[var(--text-1)]">{event.rule_name || "Unnamed rule"}</div>
                    <div className="mt-1 text-sm text-[var(--text-3)]">{event.agent_id || "All agents"}</div>
                  </div>
                  <div className="text-sm text-[var(--text-2)]">{event.metric || "metric"} {event.operator || ""} {event.value ?? event.threshold ?? ""}</div>
                  <div className="text-sm text-[var(--text-2)]">{timeAgo(event.fired_at)}</div>
                </div>
              )) : (
                <div className="px-5 py-10 text-sm text-[var(--text-3)]">No alert history yet.</div>
              )}
            </div>
          </div>
        </section>
      </div>
    </AppLayout>
  );
}
