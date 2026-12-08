import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { getRun } from "../api/runs";
import { getAgentNames } from "../api/agents";
import Seo from "../components/Seo";
import AppLayout from "../components/layout/AppLayout";
import {
  agentDisplayName,
  fmtDur,
  fmtRunCost,
  fmtTokens,
  parseTime,
  timeSince,
  shortId,
} from "../lib/helpers";
import {
  PageHeader,
  Card,
  Dot,
  Meta,
  Stat,
  StatStrip,
  Empty,
  Skeleton,
  th,
} from "../components/ui";

const STEP_LABELS = {
  llm_input: "LLM request",
  llm_output: "LLM response",
  llm_start: "LLM request",
  llm_end: "LLM response",
  tool_start: "Tool call",
  tool_end: "Tool result",
  subagent_spawn: "Subagent started",
  subagent_start: "Subagent started",
  subagent_end: "Subagent finished",
  api_error: "API error",
  chat: "Model request",
  execute_tool: "Tool call",
  invoke_agent: "Subagent",
  session_start: "Session started",
  session_metrics: "Session totals",
};

// When a step began, in ms. Collectors that send their own clock are exact; the server's
// arrival time has one-second resolution and is only the fallback.
function startOf(step) {
  if (step.started_at_ms != null) return step.started_at_ms;
  if (step.ts != null) return step.ts - (step.duration_ms || 0);
  return parseTime(step.timestamp)?.getTime() ?? null;
}

const stepLabel = (s) => STEP_LABELS[s.name] || (s.name ? s.name.replace(/_/g, " ") : s.kind);

// Order steps as a tree when collectors sent parent ids, otherwise as a flat timeline.
// A step whose parent is not in the list is treated as a root.
function arrange(steps) {
  const ids = new Set(steps.map((s) => s.span_id).filter(Boolean));
  const children = new Map();
  const roots = [];
  for (const s of steps) {
    if (s.parent_span_id && ids.has(s.parent_span_id)) {
      children.set(s.parent_span_id, [...(children.get(s.parent_span_id) || []), s]);
    } else {
      roots.push(s);
    }
  }
  const out = [];
  const walk = (s, depth) => {
    out.push({ ...s, depth });
    (children.get(s.span_id) || []).forEach((c) => walk(c, depth + 1));
  };
  roots.forEach((s) => walk(s, 0));
  return out;
}

function Detail({ label, value, mono }) {
  if (value == null || value === "") return null;
  return (
    <div className="flex items-start justify-between gap-4 border-b border-[var(--border-muted)] px-4 py-2.5 last:border-0">
      <span className="text-[13px] text-t2">{label}</span>
      <span
        className={`break-all text-right text-[13px] text-t1 ${mono ? "font-mono text-xs" : ""}`}
      >
        {String(value)}
      </span>
    </div>
  );
}

export default function RunDetailPage() {
  const { traceId } = useParams();
  const [search] = useSearchParams();
  const agentId = search.get("agent");
  const [run, setRun] = useState(null);
  const [names, setNames] = useState({});
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getRun(traceId, agentId)
      .then((res) => {
        setRun(res.data);
        setError(null);
      })
      .catch((err) =>
        setError(err.response?.status === 404 ? "Trace not found." : "Failed to load the trace.")
      )
      .finally(() => setLoading(false));
    getAgentNames()
      .then((r) => setNames(r.data))
      .catch(() => {});
  }, [traceId, agentId]);

  const rows = useMemo(() => arrange(run?.steps || []), [run]);
  const origin = useMemo(() => {
    const starts = (run?.steps || []).map(startOf).filter((t) => t != null);
    return starts.length ? Math.min(...starts) : null;
  }, [run]);

  const tokens =
    run && (run.input_tokens != null || run.output_tokens != null)
      ? `${fmtTokens(run.input_tokens)} → ${fmtTokens(run.output_tokens)}`
      : "—";

  return (
    <AppLayout>
      <Seo
        title={`Trace ${shortId(traceId)} | AgentMetrics`}
        description="One run with the steps inside it."
        path={`/traces/${traceId}`}
        app
        robots="noindex,nofollow"
      />

      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-6 sm:px-6">
        <p className="text-xs text-t3">
          <Link to="/traces" className="hover:text-t1">
            Traces
          </Link>
        </p>
        <PageHeader title={`Run ${shortId(traceId)}`} />

        {loading ? (
          <Skeleton className="h-40" />
        ) : error ? (
          <Card>
            <Empty>{error}</Empty>
          </Card>
        ) : (
          <>
            <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-t2">
              <span className="inline-flex items-center gap-2 text-t1">
                <Dot tone={run.status === "success" ? "ok" : "bad"} />
                {run.status}
              </span>
              <Link to={`/agents/${encodeURIComponent(run.agent_id)}`} className="hover:text-t1">
                {agentDisplayName(run.agent_id, names)}
              </Link>
              {run.model && <span className="font-mono text-xs">{run.model}</span>}
              {run.timestamp && <span>{timeSince(run.timestamp)}</span>}
            </p>

            {run.kind !== "run" && (
              <p className="rounded-lg border border-[var(--border)] px-3 py-2 text-[13px] text-t2">
                This run has not finished or never reported its summary, so the totals below are for
                one step only.
              </p>
            )}

            <StatStrip>
              <Stat label="Duration" value={fmtDur(run.duration_ms)} />
              <Stat label="Cost" value={fmtRunCost(run, 4)} />
              <Stat label="Tokens" value={tokens} />
              <Stat
                label="Steps"
                value={rows.filter((s) => s.kind === "span").length || run.step_count || "—"}
                delta={run.tool_calls ? `${run.tool_calls} tool calls` : null}
              />
            </StatStrip>

            {run.error_message && (
              <Card title="Error">
                <p className="whitespace-pre-wrap break-words font-mono text-xs text-danger">
                  {run.error_message}
                </p>
              </Card>
            )}

            {(run.metadata?.input || run.metadata?.output) && (
              <Card title="Content">
                {run.metadata.input && (
                  <div>
                    <p className="text-xs text-t3">Input</p>
                    <p className="mt-1 whitespace-pre-wrap break-words text-[13px] text-t1">
                      {run.metadata.input}
                    </p>
                  </div>
                )}
                {run.metadata.output && (
                  <div className={run.metadata.input ? "mt-4" : ""}>
                    <p className="text-xs text-t3">Output</p>
                    <p className="mt-1 whitespace-pre-wrap break-words text-[13px] text-t1">
                      {run.metadata.output}
                    </p>
                  </div>
                )}
              </Card>
            )}

            <Card title="Steps" pad={false}>
              {rows.length === 0 ? (
                <Empty>No steps recorded for this run.</Empty>
              ) : (
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr className="border-b border-[var(--border)]">
                        <th className={th}>Step</th>
                        <th className={`${th} text-right`}>At</th>
                        <th className={`${th} text-right`}>Duration</th>
                        <th className={`${th} text-right`}>Tokens</th>
                        <th className={`${th} text-right`}>Cost</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((s) => {
                        const begun = startOf(s);
                        const at = origin != null && begun != null ? begun - origin : null;
                        return (
                          <tr
                            key={s.id}
                            className="border-b border-[var(--border-muted)] last:border-0"
                          >
                            <td
                              className="px-4 py-2.5 text-[13px]"
                              style={{ paddingLeft: 16 + s.depth * 18 }}
                            >
                              <span className="inline-flex items-center gap-2.5">
                                <Dot
                                  tone={
                                    s.status === "success"
                                      ? s.kind === "note"
                                        ? "idle"
                                        : "ok"
                                      : "bad"
                                  }
                                />
                                <span className={s.kind === "note" ? "text-t3" : "text-t1"}>
                                  {stepLabel(s)}
                                </span>
                                {s.model && (
                                  <span className="font-mono text-[11px] text-t3">{s.model}</span>
                                )}
                                {s.tool_names?.length > 0 && (
                                  <span className="font-mono text-[11px] text-t3">
                                    {s.tool_names.join(", ")}
                                  </span>
                                )}
                              </span>
                              {Object.keys(s.details || {}).length > 0 && (
                                <Meta
                                  className="mt-0.5 font-mono text-[11px] text-t3"
                                  items={[
                                    s.details.finish_reason,
                                    s.details.first_chunk_ms != null &&
                                      `first token ${fmtDur(s.details.first_chunk_ms)}`,
                                    s.details.aux_task && `aux: ${s.details.aux_task}`,
                                    s.details.status_code && `HTTP ${s.details.status_code}`,
                                    s.details.outcome &&
                                      s.details.outcome !== "ok" &&
                                      s.details.outcome,
                                    s.details.child_role,
                                  ]}
                                />
                              )}
                              {s.error_message && (
                                <p className="mt-1 font-mono text-[11px] text-danger">
                                  {s.error_message}
                                </p>
                              )}
                            </td>
                            <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t3">
                              {at != null ? `+${fmtDur(at)}` : "—"}
                            </td>
                            <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">
                              {s.duration_ms != null ? fmtDur(s.duration_ms) : "—"}
                            </td>
                            <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">
                              {s.input_tokens != null || s.output_tokens != null
                                ? `${fmtTokens(s.input_tokens)} → ${fmtTokens(s.output_tokens)}`
                                : "—"}
                            </td>
                            <td className="px-4 py-2.5 text-right font-mono text-xs tabular-nums text-t2">
                              {s.cost_usd ? `$${s.cost_usd.toFixed(4)}` : "—"}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>

            <Card title="Details" pad={false}>
              <div className="mt-2">
                <Detail label="Trace ID" value={run.trace_id} mono />
                <Detail label="Session" value={run.session_id} mono />
                <Detail label="Platform" value={run.platform} />
                <Detail label="Environment" value={run.environment} />
                <Detail label="Version" value={run.version} />
                <Detail label="LLM calls" value={run.llm_calls} />
                <Detail label="Tool errors" value={run.tool_errors || null} />
                <Detail label="Retries / loops" value={run.loop_count || null} />
                <Detail label="Subagents" value={run.subagents_spawned || null} />
                <Detail label="Compactions" value={run.compactions || null} />
                <Detail label="Parent trace" value={run.parent_trace_id} mono />
                <Detail label="Redaction policy" value={run.redaction_policy_version} />
              </div>
            </Card>
          </>
        )}
      </div>
    </AppLayout>
  );
}
