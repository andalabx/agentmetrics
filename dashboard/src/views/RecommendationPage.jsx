import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { applyRecommendation, getRecommendation, updateRecommendation } from "../api/agents";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import { parseTime } from "../lib/helpers";
import {
  ACTIVE,
  CodeBlock,
  PRIORITY_LABEL,
  PRIORITY_TEXT,
  RecAction,
  RecEvidence,
  RecSteps,
  STATUS_LABEL,
  fmtSaving,
} from "../components/RecParts";
import {
  PageHeader,
  Card,
  Meta,
  Stat,
  StatStrip,
  Tag,
  Button,
  Empty,
  Skeleton,
} from "../components/ui";

const day = (d) => parseTime(d)?.toLocaleDateString("en-US", { month: "short", day: "numeric" });

// One recommendation: the action to take, the steps, and the facts behind it.
export default function RecommendationPage() {
  const { recId } = useParams();
  // undefined while loading, null when not found
  const [rec, setRec] = useState(undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [note, setNote] = useState(null);

  const load = useCallback(async () => {
    try {
      const { data } = await getRecommendation(recId);
      setRec(data);
    } catch {
      setRec((r) => (r === undefined ? null : r));
    }
  }, [recId]);

  useEffect(() => {
    load();
  }, [load]);

  const move = async (status, days) => {
    setBusy(true);
    setError(null);
    try {
      await updateRecommendation(rec.id, status, days);
      await load();
    } catch {
      setError("Failed to update. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data } = await applyRecommendation(rec.id);
      setNote(data.message);
      setRec(data.recommendation);
    } catch {
      setError("That did not work. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const active = rec && ACTIVE.includes(rec.status);

  return (
    <AppLayout>
      <Seo
        title="Recommendation | AgentMetrics"
        description="What to do and why."
        path={`/recommendations/${recId}`}
        app
        robots="noindex,nofollow"
      />
      <div className="mx-auto flex max-w-4xl flex-col gap-6 px-4 py-6 sm:px-6">
        <p className="text-xs text-t3">
          <Link to="/recommendations" className="hover:text-t1">
            Recommendations
          </Link>
        </p>

        {rec === undefined ? (
          <Skeleton className="h-24" />
        ) : rec === null ? (
          <>
            <PageHeader title="This recommendation is gone" />
            <Card>
              <Empty>The problem may have cleared.</Empty>
            </Card>
          </>
        ) : (
          <>
            <header className="flex flex-col gap-3">
              <h1 className="text-xl font-semibold tracking-tight text-t1">{rec.title}</h1>
              <Meta
                className="text-[13px] text-t3"
                items={[
                  rec.agent_id && (
                    <Link
                      key="a"
                      to={`/agents/${encodeURIComponent(rec.agent_id)}`}
                      className="font-mono text-t1 hover:underline"
                    >
                      {rec.agent_id}
                    </Link>
                  ),
                  <Tag key="t">{rec.area}</Tag>,
                  <span key="p" className={PRIORITY_TEXT[rec.priority] ?? "text-t3"}>
                    {PRIORITY_LABEL[rec.priority] ?? rec.priority}
                  </span>,
                  `First seen ${day(rec.first_seen_at)}`,
                  !active &&
                    `${STATUS_LABEL[rec.status] ?? rec.status}${rec.status === "snoozed" && rec.snoozed_until ? ` until ${day(rec.snoozed_until)}` : ""}`,
                ]}
              />
              {rec.summary && <p className="text-[15px] leading-6 text-t1">{rec.summary}</p>}
            </header>

            {rec.status === "done" && (
              <p className="rounded-lg border border-[var(--border-strong)] px-4 py-3 text-[13px] text-t1">
                Fixed {day(rec.resolved_at)}. {rec.fixed_note}
              </p>
            )}
            {note && (
              <p className="rounded-lg border border-[var(--border-strong)] px-4 py-3 text-[13px] text-t1">
                {note}
              </p>
            )}

            {rec.estimated_savings_usd > 0 && (
              <StatStrip>
                <Stat
                  label="Estimated saving"
                  value={fmtSaving(rec.estimated_savings_usd)}
                  delta="based on your runs so far"
                />
              </StatStrip>
            )}

            <Card title="What to do">
              <div className="pt-1">
                <RecSteps steps={rec.steps} />
                {rec.fix && <CodeBlock code={rec.fix} />}
              </div>
              {error && <p className="mt-3 text-[13px] text-danger">{error}</p>}
              <div className="mt-5 flex flex-wrap items-center gap-2 border-t border-[var(--border)] pt-4">
                {active && (
                  <RecAction
                    rec={rec}
                    busy={busy}
                    onApply={apply}
                    onFollow={() => move("in_progress")}
                  />
                )}
                {active && (
                  <Button onClick={() => move("snoozed", 7)} disabled={busy}>
                    Snooze 7 days
                  </Button>
                )}
                {active && (
                  <Button onClick={() => move("dismissed")} disabled={busy}>
                    Dismiss
                  </Button>
                )}
                {(rec.status === "snoozed" || rec.status === "dismissed") && (
                  <Button onClick={() => move("open")} disabled={busy}>
                    Reopen
                  </Button>
                )}
              </div>
            </Card>

            <div className="grid gap-6 md:grid-cols-2">
              {rec.evidence?.length > 0 && (
                <Card title="What we found">
                  <div className="pt-1">
                    <RecEvidence rec={rec} />
                  </div>
                </Card>
              )}
              <div className="flex flex-col gap-6">
                {rec.why && (
                  <Card title="Why it matters">
                    <p className="pt-1 text-[13px] leading-5 text-t1">{rec.why}</p>
                  </Card>
                )}
                {rec.clears_when && (
                  <Card title="How you'll know it's fixed">
                    <p className="pt-1 text-[13px] leading-5 text-t1">{rec.clears_when}</p>
                  </Card>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </AppLayout>
  );
}
