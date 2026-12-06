import PropTypes from "prop-types";
import { useCallback, useEffect, useState } from "react";
import { getAgentMonitoring, updateAgentMonitoring } from "../api/monitoring";
import { timeSince } from "../lib/helpers";

const MODES = [
  ["fixed", "Fixed time"],
  ["learned", "Learn from history"],
];

const fmtMinutes = (m) => (m < 120 ? `${m} min` : m < 48 * 60 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} d`);

function statusLine(info) {
  if (info.status === "silent") return { text: "Silent: nothing heard within the limit", tone: "text-danger" };
  if (info.status === "stopped") return { text: "Stopped on purpose", tone: "text-t2" };
  if (info.status === "learning") return { text: "Still learning this agent's rhythm (needs about 20 runs)", tone: "text-t2" };
  return { text: "Reporting normally", tone: "text-t2" };
}

// Per-agent "tell me if this agent goes quiet". Off until switched on.
export default function AgentMonitoring({ agentId }) {
  const [info, setInfo] = useState(null);
  const [minutes, setMinutes] = useState("60");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    try {
      const { data } = await getAgentMonitoring(agentId);
      setInfo(data);
      setMinutes(String(data.threshold_minutes));
    } catch {
      setError("Could not load the monitoring settings");
    }
  }, [agentId]);

  useEffect(() => { load(); }, [load]);

  const save = async (patch) => {
    setSaving(true);
    setError(null);
    try {
      const { data } = await updateAgentMonitoring(agentId, patch);
      setInfo(data);
      setMinutes(String(data.threshold_minutes));
    } catch (err) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === "string" ? detail : "Between 5 minutes and 7 days");
    } finally {
      setSaving(false);
    }
  };

  if (!info) return error ? <p className="text-[13px] text-danger">{error}</p> : null;
  const status = statusLine(info);

  return (
    <div className="rounded-lg border border-[var(--border)] p-3">
      <div className="flex items-center justify-between gap-3">
        <div>
          <p className="text-[13px] font-medium text-t1">Alert if this agent goes quiet</p>
          <p className="mt-0.5 text-xs text-t3">Sent to your notification channels, and again when it is back.</p>
        </div>
        <button
          role="switch"
          aria-checked={info.enabled}
          aria-label="Alert if this agent goes quiet"
          disabled={saving}
          onClick={() => save({ enabled: !info.enabled })}
          className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${info.enabled ? "bg-accent" : "bg-[var(--border-strong)]"}`}
        >
          <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${info.enabled ? "left-[18px]" : "left-0.5"}`} />
        </button>
      </div>

      {info.enabled && (
        <div className="mt-3 flex flex-col gap-3 border-t border-[var(--border)] pt-3">
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={info.mode}
              onChange={(e) => save({ mode: e.target.value })}
              aria-label="How the limit is set"
              className="h-8 rounded-lg border border-[var(--border)] bg-surface pl-2 pr-6 text-[13px] text-t1 focus:border-accent focus:outline-none"
            >
              {MODES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
            {info.mode === "fixed" ? (
              <label className="flex items-center gap-2 text-[13px] text-t2">
                Quiet for more than
                <input
                  type="number"
                  min={5}
                  max={10080}
                  value={minutes}
                  onChange={(e) => setMinutes(e.target.value)}
                  onBlur={() => Number(minutes) !== info.threshold_minutes && save({ threshold_minutes: Number(minutes) })}
                  onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
                  className="h-8 w-20 rounded-lg border border-[var(--border)] bg-transparent px-2 font-mono text-[13px] text-t1 focus:border-accent focus:outline-none"
                />
                min
              </label>
            ) : (
              <p className="text-[13px] text-t2">
                {info.learned_minutes
                  ? `Limit learned from its own history: ${fmtMinutes(info.learned_minutes)}`
                  : "Not enough history yet"}
              </p>
            )}
          </div>
          <p className={`text-[13px] ${status.tone}`}>{status.text}</p>
          <p className="font-mono text-[11px] text-t3">
            {info.last_activity_at ? `last heard ${timeSince(info.last_activity_at)}` : "never heard"}
            {info.heartbeat_state ? ` · heartbeat ${info.heartbeat_state}` : " · no heartbeat (runs only)"}
          </p>
        </div>
      )}
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </div>
  );
}

AgentMonitoring.propTypes = { agentId: PropTypes.string.isRequired };
