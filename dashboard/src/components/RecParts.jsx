import PropTypes from "prop-types";
import { Link } from "react-router-dom";

const primary = "inline-flex h-8 items-center gap-1.5 rounded-lg bg-t1 px-3 text-[13px] font-medium text-[var(--bg)] no-underline transition-colors hover:opacity-90";

// The measured facts a recommendation rests on, so the advice can be checked, not trusted.
export function RecEvidence({ rec }) {
  if (!rec.evidence?.length) return null;
  return (
    <ul className="mt-2 space-y-1">
      {rec.evidence.map((line) => (
        <li key={line} className="flex gap-2 text-xs text-t2">
          <span className="mt-[7px] h-1 w-1 shrink-0 rounded-full bg-[var(--text-3)]" />
          <span className="min-w-0 break-words">{line}</span>
        </li>
      ))}
    </ul>
  );
}
RecEvidence.propTypes = { rec: PropTypes.object.isRequired };

// The button goes to where the problem or the fix is. Following it also marks the recommendation
// as in progress; it clears itself once the data stops showing the problem.
export function RecAction({ rec, onFollow }) {
  const a = rec.action;
  if (!a) return null;
  const follow = () => { if (rec.status === "open") onFollow?.(rec); };
  if (a.to.startsWith("http")) {
    return <a href={a.to} target="_blank" rel="noreferrer" onClick={follow} className={primary}>{a.label}</a>;
  }
  return <Link to={a.to} onClick={follow} className={primary}>{a.label}</Link>;
}
RecAction.propTypes = { rec: PropTypes.object.isRequired, onFollow: PropTypes.func };
