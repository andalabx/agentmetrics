import PropTypes from "prop-types";
import { Link } from "react-router-dom";
import { Card, Dot, Empty, ViewAll } from "./ui";
import { ACTIVE, SEVERITY_TONE, fmtSaving, recPath, topRecommendations } from "./RecParts";

// The Overview card: the three most important, each one a headline and its key fact. A row opens
// the page with the rest.
export default function RecommendationsCard({ recs }) {
  const active = recs.filter((r) => ACTIVE.includes(r.status));
  const shown = topRecommendations(recs, 3);

  return (
    <Card
      title="Recommendations"
      pad={false}
      footer={
        active.length > 0 ? (
          <ViewAll to="/recommendations" label="View all recommendations" />
        ) : null
      }
    >
      {shown.length === 0 ? (
        <Empty>Nothing to act on</Empty>
      ) : (
        <ul className="mt-2">
          {shown.map((r) => (
            <li key={r.id} className="border-t border-[var(--border-muted)] first:border-0">
              <Link
                to={recPath(r)}
                className="flex items-start gap-3 px-4 py-3 no-underline hover:bg-[var(--surface-2)]"
              >
                <span className="mt-[7px]">
                  <Dot tone={SEVERITY_TONE[r.priority] ?? "ok"} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[13px] font-medium text-t1">{r.title}</span>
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
    </Card>
  );
}
RecommendationsCard.propTypes = { recs: PropTypes.array.isRequired };
