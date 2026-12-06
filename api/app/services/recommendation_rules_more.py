# The second set of recommendations: tools, versions, hosts, subagents, loops, context, personal
# data, outliers, the slowest step and the retention period.
#
# They follow the same plan as recommendation_rules: a rule reads this week, the week before and
# the last 24 hours of one agent's runs, raises a Finding while the problem is there, and says
# how things look now once it has cleared. A rule that tracks several things at once (tools,
# versions, hosts) returns one finding or cleared note for each.

import statistics
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any
from urllib.parse import quote, urlencode

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Event
from app.services.recommendation_rules import (
    AgentWindows,
    Cleared,
    Finding,
    Result,
    Run,
    Span,
    _p95,
    _percent,
    _run_link,
    _runs,
    _short_time,
    _when,
    money,
)

_SELF_HOSTING_DOCS = (
    "https://github.com/andalabx/agentmetrics/blob/main/docs/self-hosting.md#data-retention"
)
_RETENTION_EVENTS = 500_000


def _span_link(agent: str, span: Span | None) -> str:
    if span is None:
        return f"/traces?{urlencode({'agent': agent})}"
    return f"/traces/{quote(span.trace_id, safe='')}?{urlencode({'agent': agent})}"


def _plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


# ---- tools --------------------------------------------------------------------------------


def _by_tool(spans: list[Span]) -> dict[str, list[Span]]:
    grouped: dict[str, list[Span]] = defaultdict(list)
    for s in spans:
        grouped[s.tool].append(s)
    return grouped


def _failed_spans(spans: list[Span]) -> list[Span]:
    return [s for s in spans if s.status == "failed"]


def tool_fails(a: AgentWindows, now: datetime) -> Result:
    week, prev, day = _by_tool(a.spans_week), _by_tool(a.spans_prev), _by_tool(a.spans_day)
    results: list[Finding | Cleared] = []
    for tool, spans in week.items():
        failed = _failed_spans(spans)
        if len(spans) < 10 or len(failed) / len(spans) < 0.2:
            continue
        today = day.get(tool, [])
        if len(today) >= 3 and len(_failed_spans(today)) / len(today) < 0.2:
            note = f"{_percent(len(_failed_spans(today)) / len(today))} of {tool} calls fail now."
            results.append(Cleared("tool_fails", tool, note))
            continue
        before = prev.get(tool, [])
        errors = Counter(s.error for s in failed if s.error)
        latest = max(failed, key=lambda s: s.ts)
        evidence = [f"{len(failed)} of {len(spans)} calls failed this week."]
        if before:
            evidence.append(f"Last week {len(_failed_spans(before))} of {len(before)} failed.")
        evidence.extend(f"{_plural(n, 'call', 'calls')}: {msg}" for msg, n in errors.most_common(2))
        evidence.append(f"Last failure: {_when(latest.ts)}.")
        results.append(
            Finding(
                type="tool_fails",
                area="Reliability",
                severity="medium",
                agent_id=a.agent_id,
                subject=tool,
                title=f"Fix the {tool} tool in {a.agent_id}",
                summary=f"{len(failed)} of {len(spans)} calls to {tool} failed this week.",
                why="A tool that fails makes the agent retry, give up or answer without what it needed.",
                evidence=evidence,
                steps=[
                    "Open a run with a failed call.",
                    f"Check what the agent sent to {tool} and the error that came back.",
                    "Fix the tool, or the arguments the agent sends to it.",
                    "Run the agent again and check that fewer calls fail.",
                ],
                clears_when=f"Fewer than 20% of {tool} calls in the last 24 hours failed.",
                action_label="Open a failed call",
                action_to=_span_link(a.agent_id, latest),
            )
        )
    return results


# ---- versions and hosts -------------------------------------------------------------------


def _rate(runs: list[Run]) -> float:
    return sum(1 for r in runs if r.status == "failed") / len(runs) if runs else 0.0


def version_regression(a: AgentWindows, now: datetime) -> Result:
    runs = [r for r in (*a.week.runs_list, *a.prev.runs_list) if r.version]
    first_seen: dict[str, datetime] = {}
    for r in runs:
        v = str(r.version)
        first_seen[v] = min(first_seen.get(v, r.ts), r.ts)
    if len(first_seen) < 2:
        return None
    newest = max(first_seen, key=lambda v: first_seen[v])
    new_runs = [r for r in a.week.runs_list if r.version == newest]
    old_runs = [r for r in runs if r.version != newest]
    if len(new_runs) < 8 or len(old_runs) < 8:
        return None
    new_rate, old_rate = _rate(new_runs), _rate(old_runs)
    if new_rate < 0.2 or new_rate < 2 * old_rate:
        return None
    today = [r for r in a.day.runs_list if r.version == newest]
    if len(today) >= 3 and _rate(today) < 0.10:
        return Cleared(
            "version_regression",
            newest,
            f"Version {newest} is failing {_percent(_rate(today))} of runs now.",
        )
    failed = [r for r in new_runs if r.status == "failed"]
    latest = max(failed, key=lambda r: r.ts)
    return Finding(
        type="version_regression",
        area="Reliability",
        severity="high",
        agent_id=a.agent_id,
        subject=newest,
        title=f"Fix or roll back version {newest} of {a.agent_id}",
        summary=f"{_percent(new_rate)} of runs on {newest} fail, against {_percent(old_rate)} before.",
        why="A new version that fails more than the one before it is the likeliest thing to undo.",
        evidence=[
            f"{len(failed)} of {len(new_runs)} runs on {newest} failed this week.",
            f"{sum(1 for r in old_runs if r.status == 'failed')} of {len(old_runs)} runs on earlier versions failed.",
            f"Version {newest} first reported on {_when(first_seen[newest])}.",
        ],
        steps=[
            f"Open a failed run on {newest} and one that succeeded on an earlier version.",
            f"Look at what changed in {newest}.",
            "Fix it, or go back to the earlier version.",
        ],
        clears_when=f"Fewer than 10% of the last 24 hours' runs on {newest} failed.",
        action_label="Open the latest failed run",
        action_to=_run_link(a.agent_id, latest),
    )


def host_fails(a: AgentWindows, now: datetime) -> Result:
    runs = [r for r in a.week.runs_list if r.host]
    hosts = {r.host for r in runs}
    failures = [r for r in runs if r.status == "failed"]
    if len(hosts) < 2 or len(failures) < 5:
        return None
    host, count = Counter(r.host for r in failures).most_common(1)[0]
    on_host = [r for r in runs if r.host == host]
    elsewhere = [r for r in runs if r.host != host]
    if count / len(failures) < 0.7 or len(elsewhere) < 5:
        return None
    if _rate(on_host) < 0.2 or _rate(elsewhere) >= 0.1:
        return None
    today = [r for r in a.day.runs_list if r.host == host]
    if len(today) >= 3 and _rate(today) < 0.10:
        return Cleared(
            "host_fails", str(host), f"{host} is failing {_percent(_rate(today))} of runs now."
        )
    latest = max((r for r in on_host if r.status == "failed"), key=lambda r: r.ts)
    return Finding(
        type="host_fails",
        area="Reliability",
        severity="medium",
        agent_id=a.agent_id,
        subject=str(host),
        title=f"Check the host {host} running {a.agent_id}",
        summary=f"{count} of {len(failures)} failures ran on {host}.",
        why="When one machine fails and the others do not, the cause is usually the machine, not the agent.",
        evidence=[
            f"{count} of {len(on_host)} runs on {host} failed.",
            f"{len(failures) - count} of {len(elsewhere)} runs on other hosts failed.",
        ],
        steps=[
            f"Open the failed runs on {host}.",
            "Compare that machine with the others: network, disk, credentials and installed versions.",
            "Fix it, or stop sending runs to it until it is fixed.",
        ],
        clears_when=f"Fewer than 10% of the last 24 hours' runs on {host} failed.",
        action_label="Open the latest failed run",
        action_to=_run_link(a.agent_id, latest),
    )


# ---- what runs do inside ------------------------------------------------------------------


def subagent_errors(a: AgentWindows, now: datetime) -> Result:
    w, d = a.week, a.day
    spawned = sum(r.subagents for r in w.runs_list)
    errors = sum(r.subagent_errors for r in w.runs_list)
    if spawned < 10 or errors / spawned < 0.25:
        return None
    day_spawned = sum(r.subagents for r in d.runs_list)
    day_errors = sum(r.subagent_errors for r in d.runs_list)
    if day_spawned >= 3 and day_errors / day_spawned < 0.10:
        return f"{_percent(day_errors / day_spawned)} of subagents end in error now."
    worst = max((r for r in w.runs_list if r.subagent_errors), key=lambda r: r.ts)
    return Finding(
        type="subagent_errors",
        area="Reliability",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Fix the failing subagents of {a.agent_id}",
        summary=f"{errors} of {spawned} subagents ended in error this week.",
        why="A subagent that fails leaves the main run without the part of the work it handed off.",
        evidence=[
            f"{errors} of {spawned} subagents ended in error.",
            f"{_runs(sum(1 for r in w.runs_list if r.subagent_errors))} had at least one.",
        ],
        steps=[
            "Open a run with a failed subagent.",
            "Find the step where the subagent failed.",
            "Fix what it was asked to do, or the tools it uses.",
        ],
        clears_when="Fewer than 10% of subagents in the last 24 hours ended in error.",
        action_label="Open a run with a failed subagent",
        action_to=_run_link(a.agent_id, worst),
    )


def repeated_calls(a: AgentWindows, now: datetime) -> Result:
    w, d = a.week, a.day
    looping = [r for r in w.runs_list if r.loops > 0]
    total = sum(r.loops for r in looping)
    if total < 20 or len(looping) < 3:
        return None
    if d.runs >= 1 and not any(r.loops for r in d.runs_list):
        return "No run repeated a tool call in the last 24 hours."
    worst = max(looping, key=lambda r: r.loops)
    return Finding(
        type="repeated_calls",
        area="Cost",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Stop {a.agent_id} repeating the same tool call",
        summary=(
            f"{_runs(len(looping))} repeated the same tool call 3 times in a row. "
            f"The worst did it {worst.loops} times."
        ),
        why="An agent that repeats a call is stuck, and every repeat costs tokens and time.",
        evidence=[
            f"{total} repeats across {_runs(len(looping))} this week.",
            f"The worst run repeated it {worst.loops} times.",
        ],
        steps=[
            "Open the run with the most repeats.",
            "Find the call that keeps repeating and what it returns.",
            "Change the prompt or the tool so the agent can move on, and cap the number of retries.",
        ],
        clears_when="No run repeated a tool call in the last 24 hours.",
        action_label="Open the worst run",
        action_to=_run_link(a.agent_id, worst),
    )


def context_full(a: AgentWindows, now: datetime) -> Result:
    w, d = a.week, a.day
    compactions = sum(r.compactions for r in w.runs_list)
    resets = sum(r.resets for r in w.runs_list)
    if w.runs < 5 or not (compactions / w.runs >= 2 or resets / w.runs >= 0.5):
        return None
    if (
        d.runs >= 3
        and sum(r.compactions for r in d.runs_list) / d.runs < 1
        and not sum(r.resets for r in d.runs_list)
    ):
        return "The context no longer fills up."
    worst = max(w.runs_list, key=lambda r: (r.compactions, r.resets))
    return Finding(
        type="context_full",
        area="Cost",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Keep the context of {a.agent_id} from filling up",
        summary=f"{compactions} compactions and {resets} resets across {_runs(w.runs)} this week.",
        why="Every compaction or reset means the agent ran out of room, and what it drops can be work it still needs.",
        evidence=[
            f"{compactions} compactions across {_runs(w.runs)}.",
            f"{resets} resets.",
        ],
        steps=[
            "Open a run with compactions.",
            "Find what fills the window, usually long tool results or a long history.",
            "Shorten what the tools return, trim the history, or split the work into smaller runs.",
        ],
        clears_when="The last 24 hours' runs average under one compaction and had no resets.",
        action_label="Open a run that filled up",
        action_to=_run_link(a.agent_id, worst),
    )


def pii(a: AgentWindows, now: datetime) -> Result:
    w, d = a.week, a.day
    if w.pii <= 0:
        return None
    if d.pii <= 0:
        return "No personal data was removed in the last 24 hours."
    with_pii = max((r for r in w.runs_list if r.pii), key=lambda r: r.ts)
    noun = "item of personal data was" if w.pii == 1 else "items of personal data were"
    return Finding(
        type="pii",
        area="Safety",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Keep personal data out of the run text of {a.agent_id}",
        summary=f"{w.pii:,} {noun} removed from run text this week.",
        why="Names, emails and numbers in a prompt or tool result may also have gone to your model provider.",
        evidence=[f"{w.pii:,} {noun} removed this week."],
        steps=[
            "Open a run where it happened.",
            "Find the input or tool result that contained it.",
            "Stop passing personal data into the prompt unless the task needs it.",
        ],
        clears_when="No personal data was removed in the last 24 hours.",
        action_label="Open the runs",
        action_to=_run_link(a.agent_id, with_pii),
    )


# ---- outliers and the slowest step --------------------------------------------------------


def cost_outliers(a: AgentWindows, now: datetime) -> Result:
    w, d = a.week, a.day
    if w.runs < 20 or w.cost < 1.0:
        return None
    ranked = sorted(w.runs_list, key=lambda r: r.cost, reverse=True)
    top = ranked[: max(1, round(w.runs * 0.01))]
    share = sum(r.cost for r in top) / w.cost
    median = statistics.median(r.cost for r in w.runs_list)
    if share < 0.25 or top[0].cost < 5 * max(median, 0.0001):
        return None
    if d.runs >= 3 and max(r.cost for r in d.runs_list) <= 5 * max(median, 0.0001):
        return "No run in the last 24 hours cost more than 5 times the median."
    which = "The costliest run made" if len(top) == 1 else f"The {len(top)} costliest runs made"
    return Finding(
        type="cost_outliers",
        area="Cost",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Rein in the costliest runs of {a.agent_id}",
        summary=f"{which} up {_percent(share)} of this week's spend.",
        why="A few runaway runs can cost more than all the normal ones together.",
        evidence=[
            f"The costliest run cost {money(top[0].cost)}. The median run cost {money(median)}.",
            f"{which} up {_percent(share)} of {money(w.cost)}.",
        ],
        steps=[
            "Open the costliest run.",
            "Look at its input tokens and how many model calls it made.",
            "Cap the context or the number of steps, or fix the loop that made it grow.",
        ],
        clears_when="No run in the last 24 hours cost more than 5 times the median.",
        action_label="Open the costliest run",
        action_to=_run_link(a.agent_id, top[0]),
    )


def cost_per_run_up(a: AgentWindows, now: datetime) -> Result:
    w, p, d = a.week, a.prev, a.day
    if w.runs < 20 or p.runs < 20 or p.cost <= 0 or w.cost <= 0:
        return None
    if w.cost >= p.cost * 1.5 and w.cost - p.cost >= 1.0:
        return None  # "Bring down the spend" already covers this
    avg_w, avg_p = w.cost / w.runs, p.cost / p.runs
    tokens_w, tokens_p = w.input_tokens / w.runs, p.input_tokens / p.runs
    if avg_w < avg_p * 1.4 or tokens_p <= 0 or tokens_w < tokens_p * 1.2:
        return None
    if d.runs >= 3 and d.cost / d.runs <= avg_p * 1.2:
        return "Each run costs about what it did before."
    costliest = max(w.runs_list, key=lambda r: r.cost)
    more_tokens = round((tokens_w / tokens_p - 1) * 100)
    return Finding(
        type="cost_per_run_up",
        area="Cost",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Find why each run of {a.agent_id} costs more",
        summary=f"{money(avg_w)} per run, up from {money(avg_p)}, with {more_tokens}% more input tokens.",
        why="When the same work costs more each run, the prompt or the history is usually growing.",
        evidence=[
            f"{money(avg_w)} per run this week and {money(avg_p)} the week before.",
            f"{tokens_w:,.0f} input tokens per run against {tokens_p:,.0f}.",
        ],
        steps=[
            "Open the costliest run.",
            "Compare its input tokens with an older run.",
            "Look for a history or a tool result that grows every turn, and trim it.",
        ],
        clears_when="Each run in the last 24 hours costs no more than 1.2 times what it did the week before.",
        action_label="Open the costliest run",
        action_to=_run_link(a.agent_id, costliest),
    )


def slow_outliers(a: AgentWindows, now: datetime) -> Result:
    w, p, d = a.week, a.prev, a.day
    wd = w.durations
    if len(wd) < 20:
        return None
    top, median = _p95(wd), statistics.median(wd)
    if top is None or top < 30_000 or top < 3 * max(median, 1):
        return None
    pd = p.durations
    before = _p95(pd) if len(pd) >= 10 else None
    if before is not None and top >= 1.5 * before and top >= 10_000:
        return None  # "Speed up" already covers this
    day_top = _p95(d.durations) if len(d.durations) >= 3 else None
    if day_top is not None and day_top < 3 * max(median, 1):
        return "The slowest runs are back near the median."
    slowest = max((r for r in w.runs_list if r.duration_ms), key=lambda r: r.duration_ms or 0)
    return Finding(
        type="slow_outliers",
        area="Speed",
        severity="low",
        agent_id=a.agent_id,
        title=f"Find why some runs of {a.agent_id} take so long",
        summary=f"The slowest runs take {top / median:.0f} times the median: {_short_time(top)} against {_short_time(median)}.",
        why="A few very slow runs make the agent feel unreliable even when most runs are quick.",
        evidence=[
            f"95% of runs finished within {_short_time(top)}.",
            f"The median run took {_short_time(median)}.",
            f"The slowest took {_short_time(slowest.duration_ms or 0)}.",
        ],
        steps=[
            "Open the slowest run.",
            "Find the step that took the time.",
            "Cap that step with a timeout, or make it do less.",
        ],
        clears_when="The 95th percentile over the last 24 hours is under 3 times the median.",
        action_label="Open the slowest run",
        action_to=_run_link(a.agent_id, slowest),
    )


def _tool_time(spans: list[Span]) -> dict[str, float]:
    totals: dict[str, float] = defaultdict(float)
    for s in spans:
        totals[s.tool] += s.duration_ms or 0.0
    return totals


def slow_step(a: AgentWindows, now: datetime) -> Result:
    run_time = sum(r.duration_ms or 0.0 for r in a.week.runs_list)
    if run_time <= 0 or a.week.runs < 5:
        return None
    day_run_time = sum(r.duration_ms or 0.0 for r in a.day.runs_list)
    results: list[Finding | Cleared] = []
    calls = _by_tool(a.spans_week)
    for tool, total in _tool_time(a.spans_week).items():
        spans = calls[tool]
        share = min(total / run_time, 1.0)
        if len(spans) < 10 or share < 0.5:
            continue
        today = [s for s in a.spans_day if s.tool == tool]
        if len(today) >= 3 and day_run_time > 0:
            day_share = sum(s.duration_ms or 0.0 for s in today) / day_run_time
            if day_share < 0.4:
                results.append(
                    Cleared(
                        "slow_step", tool, f"{tool} takes {_percent(day_share)} of run time now."
                    )
                )
                continue
        slowest = max(spans, key=lambda s: s.duration_ms or 0.0)
        results.append(
            Finding(
                type="slow_step",
                area="Speed",
                severity="low",
                agent_id=a.agent_id,
                subject=tool,
                title=f"Speed up the {tool} step in {a.agent_id}",
                summary=f"{_percent(share)} of run time is spent on {tool}.",
                why="When one step takes most of the time, speeding it up is the quickest way to speed up every run.",
                evidence=[
                    f"{_plural(len(spans), 'call', 'calls')} took {_short_time(total)} of {_short_time(run_time)} of run time.",
                    f"The average call takes {_short_time(total / len(spans))}.",
                    f"The slowest took {_short_time(slowest.duration_ms or 0)}.",
                ],
                steps=[
                    "Open a run and find the slowest call.",
                    f"Check what {tool} is doing: a slow service, a large result or too many calls.",
                    "Cache the result, ask for less, or run the calls in parallel.",
                ],
                clears_when=f"{tool} takes under 40% of run time over the last 24 hours.",
                action_label="Open the slowest call",
                action_to=_span_link(a.agent_id, slowest),
            )
        )
    return results


# ---- the workspace ------------------------------------------------------------------------


def retention(db: Session, org_id: Any) -> Result:
    if settings.RETENTION_DAYS > 0:
        return "A retention period is set."
    count = db.scalar(select(func.count()).select_from(Event).where(Event.org_id == org_id)) or 0
    if count < _RETENTION_EVENTS:
        return None
    return Finding(
        type="retention",
        area="Setup",
        severity="low",
        agent_id=None,
        title="Set a retention period",
        summary=f"Your database holds {count:,} events and nothing is deleted.",
        why="A database that only grows gets slower and larger, and old runs rarely matter.",
        evidence=[f"{count:,} events are stored.", "Retention is off, so nothing expires."],
        steps=[
            "Decide how many days of history you need.",
            "Set AGENTMETRICS_RETENTION_DAYS to that number.",
            "Restart the server.",
        ],
        clears_when="A retention period is set.",
        action_label="Open the self-hosting guide",
        action_to=_SELF_HOSTING_DOCS,
    )


RULES = (
    tool_fails,
    version_regression,
    host_fails,
    subagent_errors,
    repeated_calls,
    context_full,
    pii,
    cost_outliers,
    cost_per_run_up,
    slow_outliers,
    slow_step,
)

# The kinds each rule can produce, so a cleared problem finds its saved item.
RULE_TYPES = {
    "tool_fails": ("tool_fails",),
    "version_regression": ("version_regression",),
    "host_fails": ("host_fails",),
    "subagent_errors": ("subagent_errors",),
    "repeated_calls": ("repeated_calls",),
    "context_full": ("context_full",),
    "pii": ("pii",),
    "cost_outliers": ("cost_outliers",),
    "cost_per_run_up": ("cost_per_run_up",),
    "slow_outliers": ("slow_outliers",),
    "slow_step": ("slow_step",),
}
