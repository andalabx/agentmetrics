import PropTypes from "prop-types";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getAgentRecommendations } from "../api/agents";
import { Dot } from "./ui";
import { SEVERITY_TONE, fmtSaving, recPath, topRecommendations } from "./RecParts";

// The agent's own top three, on its detail panel.
export default function AgentRecommendations({ agentId }) {
  const [recs, setRecs] = useState(null);

  useEffect(() => {
    let live = true;
    getAgentRecommendations(agentId)
      .then(({ data }) => {
        if (live) setRecs(data);
      })
      .catch(() => {
        if (live) setRecs([]);
      });
    return () => {
      live = false;
    };
  }, [agentId]);

  if (recs === null) return null;
  const shown = topRecommendations(recs, 3);

  return (
    <div className="rounded-lg border border-[var(--border)]">
      <p className="px-3 pt-3 text-[13px] font-medium text-t1">Recommendations for this agent</p>
      {shown.length === 0 ? (
        <p className="px-3 pb-3 pt-1 text-xs text-t3">Nothing to act on for this agent</p>
      ) : (
        <ul className="mt-1">
          {shown.map((r) => (
            <li key={r.id} className="border-t border-[var(--border-muted)] first:border-0">
              <Link
                to={recPath(r)}
                className="flex items-start gap-2.5 px-3 py-2.5 no-underline hover:bg-[var(--surface-2)]"
              >
                <span className="mt-[6px]">
                  <Dot tone={SEVERITY_TONE[r.priority] ?? "ok"} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[13px] text-t1">{r.title}</span>
                  <span className="mt-0.5 line-clamp-2 block text-xs text-t2">{r.summary}</span>
                </span>
                {r.estimated_savings_usd > 0 && (
                  <span className="shrink-0 font-mono text-xs text-t1">
                    {fmtSaving(r.estimated_savings_usd)}
                  </span>
                )}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
AgentRecommendations.propTypes = { agentId: PropTypes.string.isRequired };
