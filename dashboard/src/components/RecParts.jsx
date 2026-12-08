import PropTypes from "prop-types";
import { useState } from "react";
import { Link } from "react-router-dom";

const primary =
  "inline-flex h-8 items-center gap-1.5 rounded-lg bg-t1 px-3 text-[13px] font-medium text-[var(--bg)] no-underline transition-colors hover:opacity-90 disabled:opacity-50";

export const AREAS = ["Reliability", "Cost", "Speed", "Safety", "Setup"];
export const SEVERITY_TONE = { high: "bad", medium: "warn", low: "ok" };
export const PRIORITY_LABEL = {
  high: "High priority",
  medium: "Medium priority",
  low: "Low priority",
};
export const PRIORITY_TEXT = { high: "text-danger", medium: "text-cost", low: "text-t3" };
export const STATUS_LABEL = {
  open: "Open",
  in_progress: "In progress",
  snoozed: "Snoozed",
  dismissed: "Dismissed",
  done: "Done",
};
export const ACTIVE = ["open", "in_progress"];

export function fmtSaving(v) {
  if (!v) return "$0";
  if (v < 0.01) return `$${v.toFixed(4)}`;
  if (v < 1) return `$${v.toFixed(3)}`;
  return `$${v.toFixed(2)}`;
}

export const recPath = (rec) => `/recommendations/${encodeURIComponent(rec.id)}`;

// What the Overview card and the agent panel show: the ones still to do, worst first, with no
// agent filling more than two places.
export function topRecommendations(recs, count = 3) {
  const perAgent = {};
  const picked = [];
  for (const r of recs.filter((x) => ACTIVE.includes(x.status))) {
    const key = r.agent_id || "";
    if ((perAgent[key] || 0) >= 2) continue;
    perAgent[key] = (perAgent[key] || 0) + 1;
    picked.push(r);
    if (picked.length === count) break;
  }
  return picked;
}

// The measured facts a recommendation rests on, so the advice can be checked, not trusted.
export function RecEvidence({ rec }) {
  if (!rec.evidence?.length) return null;
  return (
    <ul className="space-y-1.5">
      {rec.evidence.map((line) => (
        <li key={line} className="flex gap-2 text-[13px] text-t1">
          <span className="mt-[8px] h-1 w-1 shrink-0 rounded-full bg-[var(--text-3)]" />
          <span className="min-w-0 break-words">{line}</span>
        </li>
      ))}
    </ul>
  );
}
RecEvidence.propTypes = { rec: PropTypes.object.isRequired };

export function RecSteps({ steps }) {
  if (!steps?.length) return null;
  return (
    <ol className="space-y-2">
      {steps.map((step, i) => (
        <li key={step} className="flex gap-3 text-[13px] text-t1">
          <span className="w-4 shrink-0 text-right font-mono text-xs text-t3">{i + 1}</span>
          <span className="min-w-0 break-words">{step}</span>
        </li>
      ))}
    </ol>
  );
}
RecSteps.propTypes = { steps: PropTypes.array };

export function CodeBlock({ code }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* the code is selectable, so a blocked clipboard costs nothing */
    }
  };
  return (
    <div className="relative mt-3 rounded-lg border border-[var(--border)] bg-[var(--surface-2)]">
      <button
        onClick={copy}
        className="absolute right-2 top-2 rounded-md px-2 py-0.5 text-xs text-t2 hover:text-t1"
      >
        {copied ? "Copied" : "Copy"}
      </button>
      <pre className="overflow-x-auto p-3 pr-16 font-mono text-xs text-t1">{code}</pre>
    </div>
  );
}
CodeBlock.propTypes = { code: PropTypes.string.isRequired };

// The main button. It goes to where the problem or the fix is, or, for a one-click action,
// does the change itself. Following a link also marks the item as in progress.
export function RecAction({ rec, onFollow, onApply, busy = false }) {
  const a = rec.action;
  if (!a) return null;
  if (a.apply) {
    return (
      <button onClick={() => onApply?.(rec)} disabled={busy} className={primary}>
        {a.label}
      </button>
    );
  }
  const follow = () => {
    if (rec.status === "open") onFollow?.(rec);
  };
  if (a.to.startsWith("http")) {
    return (
      <a href={a.to} target="_blank" rel="noreferrer" onClick={follow} className={primary}>
        {a.label}
      </a>
    );
  }
  return (
    <Link to={a.to} onClick={follow} className={primary}>
      {a.label}
    </Link>
  );
}
RecAction.propTypes = {
  rec: PropTypes.object.isRequired,
  onFollow: PropTypes.func,
  onApply: PropTypes.func,
  busy: PropTypes.bool,
};
