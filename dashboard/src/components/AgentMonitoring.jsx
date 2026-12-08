import PropTypes from "prop-types";
import { useCallback, useEffect, useState } from "react";
import { getAgentMonitoring, updateAgentMonitoring } from "../api/monitoring";
import { timeSince } from "../lib/helpers";

const MODES = [
  ["fixed", "I choose the time"],
  ["learned", "Work it out from past runs"],
];

const fmtMinutes = (m) =>
  m < 120 ? `${m} min` : m < 48 * 60 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} d`;

function statusLine(info) {
  if (info.status === "silent") {
    const quiet = info.last_activity_at
      ? `Nothing heard for ${fmtMinutes(Math.max(1, Math.round((Date.now() - Date.parse(info.last_activity_at)) / 60000)))}, over your threshold of ${fmtMinutes(info.limit_minutes)}.`
      : "Nothing heard yet.";
    return { text: `Silent. ${quiet}`, tone: "text-danger" };
  }
  if (info.status === "stopped") return { text: "Stopped. It shut down cleanly.", tone: "text-t2" };
  if (info.status === "learning")
    return {
      text: "Not enough runs yet. It needs 20 runs to work out a threshold.",
      tone: "text-t2",
    };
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

  useEffect(() => {
    load();
  }, [load]);

  const save = async (patch) => {
    setSaving(true);
    setError(null);
    try {
      const { data } = await updateAgentMonitoring(agentId, patch);
      setInfo(data);
      setMinutes(String(data.threshold_minutes));
    } catch (err) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === "string" ? detail : "Enter a time from 5 minutes to 7 days.");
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
          <p className="mt-0.5 text-xs text-t3">
            Tells your notification channels when this agent stops reporting, and when it is back.
          </p>
        </div>
        <button
          role="switch"
          aria-checked={info.enabled}
          aria-label="Alert if this agent goes quiet"
          disabled={saving}
          onClick={() => save({ enabled: !info.enabled })}
          className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${info.enabled ? "bg-accent" : "bg-[var(--border-strong)]"}`}
        >
          <span
            className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${info.enabled ? "left-[18px]" : "left-0.5"}`}
          />
        </button>
      </div>

      {info.enabled && (
        <div className="mt-3 flex flex-col gap-3 border-t border-[var(--border)] pt-3">
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={info.mode}
              onChange={(e) => save({ mode: e.target.value })}
              aria-label="How the threshold is set"
              className="h-8 rounded-lg border border-[var(--border)] bg-surface pl-2 pr-6 text-[13px] text-t1 focus:border-accent focus:outline-none"
            >
              {MODES.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
            {info.mode === "fixed" ? (
              <label className="flex items-center gap-2 text-[13px] text-t2">
                Alert after
                <input
                  type="number"
                  min={5}
                  max={10080}
                  value={minutes}
                  onChange={(e) => setMinutes(e.target.value)}
                  onBlur={() =>
                    Number(minutes) !== info.threshold_minutes &&
                    save({ threshold_minutes: Number(minutes) })
                  }
                  onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
                  className="h-8 w-20 rounded-lg border border-[var(--border)] bg-transparent px-2 font-mono text-[13px] text-t1 focus:border-accent focus:outline-none"
                />
                minutes of silence
              </label>
            ) : (
              <p className="text-[13px] text-t2">
                {info.learned_minutes
                  ? `Threshold worked out from past runs: ${fmtMinutes(info.learned_minutes)}`
                  : "Needs 20 runs first"}
              </p>
            )}
          </div>
          <p className={`text-[13px] ${status.tone}`}>{status.text}</p>
          <div className="font-mono text-[11px] text-t3">
            <p>
              {info.last_activity_at
                ? `Last heard ${timeSince(info.last_activity_at)}`
                : "Never heard"}
            </p>
            <p>
              {info.heartbeat_state ? `Heartbeat ${info.heartbeat_state}` : "No heartbeat set up"}
            </p>
          </div>
        </div>
      )}
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </div>
  );
}

AgentMonitoring.propTypes = { agentId: PropTypes.string.isRequired };
