# What AgentMetrics can tell you to do, found from the last 7 days of runs.
#
# Every rule looks at three windows of one agent's runs: this week, the week before it, and the
# last 24 hours. A rule fires on the weeks and then checks the last 24 hours to see whether the
# problem is already gone, so a fix shows up the next day instead of a week later.
#
# A rule returns a Finding while the problem is there, a short note about how things look now
# when it has cleared (shown on the Done tab), or None when it has nothing to say.

import json
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any
from urllib.parse import quote, urlencode

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.pricing import calculate_cost, get_price, price_status
from app.db_compat import json_extract_text
from app.models import Event, NotificationChannel
from app.models.monitoring import AgentMonitoring

# Runs read per evaluation. A very busy workspace is judged on its newest runs.
_ROW_CAP = 60_000
_EXCLUDED_AGENTS = {"openclaw-gateway"}
_TIMEOUT_STATUSES = {"timeout", "killed"}

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


@dataclass
class Finding:
    type: str
    area: str  # Reliability | Cost | Speed | Safety | Setup
    severity: str  # high | medium | low
    agent_id: str | None
    title: str
    summary: str
    why: str
    evidence: list[str]
    steps: list[str]
    clears_when: str
    action_label: str
    action_to: str = ""
    # True when the button changes something itself (POST /v1/recommendations/{id}/apply).
    apply: bool = False
    fix: str = ""
    saving: float = 0.0
    subject: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.agent_id or "", self.type, self.subject)


# A problem that has cleared, for a rule that keeps one finding per tool, version or host.
@dataclass
class Cleared:
    type: str
    subject: str
    note: str


# What a rule says when it has nothing to flag now: a note for the Done tab, or nothing. A rule
# that watches several things at once returns a list.
Outcome = str | None
Result = Finding | Outcome | Cleared | list["Finding | Cleared"]


@dataclass
class Run:
    trace_id: str
    status: str
    duration_ms: float | None
    cost: float
    model: str | None
    input_tokens: float
    output_tokens: float
    cache_read: float | None
    cache_write: float | None
    secrets: int
    pii: int
    error: str | None
    ts: datetime
    version: str | None = None
    host: str | None = None
    subagents: int = 0
    subagent_errors: int = 0
    loops: int = 0
    compactions: int = 0
    resets: int = 0


# One step inside a run that called a tool.
@dataclass
class Span:
    trace_id: str
    tool: str
    status: str
    duration_ms: float | None
    error: str | None
    ts: datetime


@dataclass
class Window:
    runs_list: list[Run] = field(default_factory=list)

    @property
    def runs(self) -> int:
        return len(self.runs_list)

    @property
    def failed_runs(self) -> list[Run]:
        return [r for r in self.runs_list if r.status == "failed"]

    @property
    def failed(self) -> int:
        return len(self.failed_runs)

    @property
    def timed_out(self) -> list[Run]:
        return [r for r in self.runs_list if r.status in _TIMEOUT_STATUSES]

    @property
    def cost(self) -> float:
        return sum(r.cost for r in self.runs_list)

    @property
    def failed_cost(self) -> float:
        return sum(r.cost for r in self.failed_runs)

    @property
    def input_tokens(self) -> float:
        return sum(r.input_tokens for r in self.runs_list)

    @property
    def cache_read(self) -> float:
        return sum(r.cache_read or 0 for r in self.runs_list)

    @property
    def cache_write(self) -> float:
        return sum(r.cache_write or 0 for r in self.runs_list)

    # Runs whose client reported cache figures at all. Without them "no cache use" means
    # "not measured", and it would be wrong to tell anyone to switch caching on.
    @property
    def cache_reported(self) -> int:
        return sum(
            1 for r in self.runs_list if r.cache_read is not None or r.cache_write is not None
        )

    @property
    def secrets(self) -> int:
        return sum(r.secrets for r in self.runs_list)

    @property
    def pii(self) -> int:
        return sum(r.pii for r in self.runs_list)

    @property
    def durations(self) -> list[float]:
        return sorted(r.duration_ms for r in self.runs_list if r.duration_ms is not None)

    @property
    def failure_rate(self) -> float:
        return self.failed / self.runs if self.runs else 0.0


@dataclass
class AgentWindows:
    agent_id: str
    week: Window
    prev: Window
    day: Window
    spans_week: list[Span] = field(default_factory=list)
    spans_prev: list[Span] = field(default_factory=list)
    spans_day: list[Span] = field(default_factory=list)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _number(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def load(db: Session, org_id: Any, now: datetime) -> dict[str, AgentWindows]:
    since = now - timedelta(days=14)
    stmt = (
        select(
            Event.agent_id,
            Event.trace_id,
            Event.status,
            Event.duration_ms,
            Event.cost_usd,
            Event.model,
            Event.input_tokens,
            Event.output_tokens,
            Event.cache_read_tokens,
            Event.cache_write_tokens,
            json_extract_text(Event.run_metadata, "cache_read_tokens"),
            json_extract_text(Event.run_metadata, "cache_write_tokens"),
            Event.secrets_blocked_count,
            Event.pii_detected_count,
            func.substr(Event.error_message, 1, 120),
            Event.timestamp,
            Event.version,
            Event.host_id,
            Event.subagents_spawned,
            Event.subagent_errors,
            Event.loop_count,
            Event.compactions,
            Event.resets,
        )
        .where(
            Event.org_id == org_id,
            Event.kind == "run",
            Event.timestamp >= since,
            Event.agent_id.not_in(sorted(_EXCLUDED_AGENTS)),
        )
        .order_by(Event.timestamp.desc())
        .limit(_ROW_CAP)
    )
    week_start = now - timedelta(days=7)
    day_start = now - timedelta(days=1)
    agents: dict[str, AgentWindows] = {}
    for r in db.execute(stmt).all():
        ts = _aware(r[15])
        read = _number(r[8])
        write = _number(r[9])
        read = read if read is not None else _number(r[10])
        write = write if write is not None else _number(r[11])
        run = Run(
            trace_id=r[1],
            status=r[2],
            duration_ms=_number(r[3]),
            cost=_number(r[4]) or 0.0,
            model=r[5],
            input_tokens=_number(r[6]) or 0.0,
            output_tokens=_number(r[7]) or 0.0,
            cache_read=read,
            cache_write=write,
            secrets=int(r[12] or 0),
            pii=int(r[13] or 0),
            error=r[14],
            ts=ts,
            version=r[16],
            host=r[17],
            subagents=int(r[18] or 0),
            subagent_errors=int(r[19] or 0),
            loops=int(r[20] or 0),
            compactions=int(r[21] or 0),
            resets=int(r[22] or 0),
        )
        agent = agents.setdefault(r[0], AgentWindows(r[0], Window(), Window(), Window()))
        (agent.prev if ts < week_start else agent.week).runs_list.append(run)
        if ts >= day_start:
            agent.day.runs_list.append(run)
    _load_spans(db, org_id, now, agents)
    return agents


# The tool calls of the last 14 days, filed under the agent that made them.
def _load_spans(db: Session, org_id: Any, now: datetime, agents: dict[str, AgentWindows]) -> None:
    stmt = (
        select(
            Event.agent_id,
            Event.trace_id,
            Event.status,
            Event.duration_ms,
            func.substr(Event.error_message, 1, 120),
            Event.timestamp,
            json_extract_text(Event.run_metadata, "tool_names"),
        )
        .where(
            Event.org_id == org_id,
            Event.kind == "span",
            Event.timestamp >= now - timedelta(days=14),
        )
        .order_by(Event.timestamp.desc())
        .limit(_ROW_CAP)
    )
    week_start = now - timedelta(days=7)
    day_start = now - timedelta(days=1)
    for r in db.execute(stmt).all():
        agent = agents.get(r[0])
        tool = _first_tool(r[6])
        if agent is None or tool is None:
            continue
        ts = _aware(r[5])
        span = Span(r[1], tool, r[2], _number(r[3]), r[4], ts)
        (agent.spans_prev if ts < week_start else agent.spans_week).append(span)
        if ts >= day_start:
            agent.spans_day.append(span)


def _first_tool(text: Any) -> str | None:
    try:
        names = json.loads(text) if isinstance(text, str) else text
    except ValueError:
        return None
    if isinstance(names, list) and names and isinstance(names[0], str) and names[0]:
        return names[0]
    return None


# ---- wording helpers ----------------------------------------------------------------------


def money(value: float) -> str:
    return f"${value:,.2f}" if value == 0 or value >= 0.01 else f"${value:.4f}"


def _runs(n: int) -> str:
    return f"{n:,} run" if n == 1 else f"{n:,} runs"


def _when(ts: datetime) -> str:
    return f"{ts:%b} {ts.day}, {ts:%H:%M} UTC"


def _short_time(ms: float) -> str:
    seconds = ms / 1000
    if seconds < 1:
        return f"{ms:,.0f} ms"
    if seconds < 60:
        return f"{seconds:.0f} s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def _percent(value: float) -> str:
    return f"{value * 100:.0f}%"


def _ago(ts: datetime, now: datetime) -> str:
    minutes = int((now - ts).total_seconds() // 60)
    if minutes < 60:
        return f"{max(minutes, 1)} minutes ago"
    if minutes < 48 * 60:
        return f"{minutes // 60} hours ago"
    return f"{minutes // 1440} days ago"


def _run_link(agent: str, run: Run | None, **fallback: str) -> str:
    if run is not None:
        return f"/traces/{quote(run.trace_id, safe='')}?{urlencode({'agent': agent})}"
    return f"/traces?{urlencode({'agent': agent, **fallback})}"


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    idx = (len(values) - 1) * 0.95
    lo = int(idx)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (idx - lo)


def _top_errors(window: Window, limit: int = 2) -> list[str]:
    counts = Counter(r.error for r in window.failed_runs if r.error)
    return [f"{_runs(n)}: {msg}" for msg, n in counts.most_common(limit)]


def _top_model(window: Window) -> str | None:
    counts = Counter(r.model for r in window.runs_list if r.model)
    return counts.most_common(1)[0][0] if counts else None


# ---- per-agent rules ----------------------------------------------------------------------

_FAILURE_STEPS = [
    "Open the latest failed run.",
    "Find the step that failed.",
    "Fix the cause of the most common error.",
    "Run the agent again and check that fewer runs fail.",
]
_FAILURE_CLEARS = "Fewer than 10% of the last 24 hours' runs failed."


def failing(a: AgentWindows, now: datetime) -> Result:
    w, p, d = a.week, a.prev, a.day
    if w.runs < 5:
        return None
    recovered = d.runs >= 3 and d.failure_rate < 0.10
    prev_rate = p.failure_rate if p.runs >= 5 else 0.0
    keeps = (
        w.failed >= 3
        and w.failure_rate >= 0.2
        and p.runs >= 5
        and p.failed >= 3
        and prev_rate >= 0.2
    )
    started = w.failed >= 3 and w.failure_rate >= 0.1 and w.failure_rate >= 2 * prev_rate
    if not (keeps or started):
        return None
    if recovered:
        return f"Failure rate is back to {_percent(d.failure_rate)}."
    latest = max(w.failed_runs, key=lambda r: r.ts)
    first = min(w.failed_runs, key=lambda r: r.ts)
    if keeps:
        title = f"Fix the repeated errors in {a.agent_id}"
        summary = (
            f"{w.failed} of {w.runs} runs failed this week and {p.failed} of {p.runs} "
            "the week before."
        )
    else:
        title = f"Fix the new errors in {a.agent_id}"
        summary = f"{w.failed} of {w.runs} runs failed this week."
        if p.runs:
            summary += f" Last week: {p.failed} of {p.runs}."
    evidence = [f"{w.failed} of {w.runs} runs failed this week."]
    if p.runs:
        evidence.append(f"Last week {p.failed} of {p.runs} failed.")
    evidence.append(f"First failure: {_when(first.ts)}.")
    evidence.extend(_top_errors(w))
    if w.failed_cost > 0.0001:
        evidence.append(f"{money(w.failed_cost)} was spent on runs that failed.")
    return Finding(
        type="keeps_failing" if keeps else "started_failing",
        area="Reliability",
        severity="high",
        agent_id=a.agent_id,
        title=title,
        summary=summary,
        why="Each failed run costs money and does not finish the work.",
        evidence=evidence,
        steps=_FAILURE_STEPS,
        clears_when=_FAILURE_CLEARS,
        action_label="Open the latest failed run",
        action_to=_run_link(a.agent_id, latest, status="failed"),
    )


def timeouts(a: AgentWindows, now: datetime) -> Result:
    w, d = a.week, a.day
    if len(w.timed_out) < 3:
        return None
    if not d.timed_out:
        return "No run has timed out in the last 24 hours."
    slowest = max(w.timed_out, key=lambda r: r.duration_ms or 0)
    cost = sum(r.cost for r in w.timed_out)
    evidence = [f"{_runs(len(w.timed_out))} timed out or were stopped."]
    if slowest.duration_ms:
        evidence.append(f"The slowest took {_short_time(slowest.duration_ms)}.")
    if cost > 0.0001:
        evidence.append(f"{money(cost)} was spent on them.")
    return Finding(
        type="timeouts",
        area="Reliability",
        severity="high",
        agent_id=a.agent_id,
        title=f"Stop the timeouts in {a.agent_id}",
        summary=f"{len(w.timed_out)} runs timed out or were stopped this week.",
        why="A run that times out has used time and money and returns nothing.",
        evidence=evidence,
        steps=[
            "Open the slowest run.",
            "See which step takes the time.",
            "Raise the timeout or shorten that step.",
        ],
        clears_when="No run timed out in the last 24 hours.",
        action_label="Open the slowest run",
        action_to=_run_link(a.agent_id, slowest, status="timeout"),
    )


def spend_up(a: AgentWindows, now: datetime) -> Result:
    w, p, d = a.week, a.prev, a.day
    if p.cost <= 0 or w.runs < 5 or p.runs < 5:
        return None
    if not (w.cost >= p.cost * 1.5 and w.cost - p.cost >= 1.0):
        return None
    if d.cost <= 1.5 * p.cost / 7:
        return "Yesterday's spend is back in line with the week before."
    rise = round((w.cost / p.cost - 1) * 100)
    evidence = [
        f"{money(w.cost)} this week and {money(p.cost)} the week before.",
        f"Spend is up {rise}%.",
    ]
    avg_w, avg_p = w.cost / w.runs, p.cost / p.runs
    if w.runs > p.runs * 1.2:
        evidence.append(f"More runs: {w.runs:,} against {p.runs:,}.")
    if avg_w > avg_p * 1.2:
        evidence.append(f"Each run costs more: {money(avg_w)} against {money(avg_p)}.")
    costliest = max(w.runs_list, key=lambda r: r.cost)
    return Finding(
        type="spend_up",
        area="Cost",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Bring down the spend on {a.agent_id}",
        summary=f"{money(w.cost)} this week, up from {money(p.cost)}.",
        why="A rise you did not plan is easier to fix this week than next month.",
        evidence=evidence,
        steps=[
            "Open the costliest run.",
            "Check whether the extra spend comes from more runs or from costlier ones.",
            "If runs cost more, look at the input tokens of the costliest run.",
        ],
        clears_when="Yesterday's spend is at most 1.5 times the daily average of the week before.",
        action_label="Open the costliest run",
        action_to=_run_link(a.agent_id, costliest),
    )


def failed_spend(a: AgentWindows, now: datetime) -> Result:
    w, d = a.week, a.day
    if w.cost <= 0 or w.failed_cost < 1.0 or w.failed_cost < 0.2 * w.cost:
        return None
    if d.cost == 0 or d.failed_cost < 0.2 * d.cost:
        return "Failed runs are under 20% of the last 24 hours' spend."
    latest = max(w.failed_runs, key=lambda r: r.ts)
    share = round(w.failed_cost / w.cost * 100)
    return Finding(
        type="failed_spend",
        area="Cost",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Stop paying for the failed runs of {a.agent_id}",
        summary=f"{money(w.failed_cost)} of {money(w.cost)} this week was spent on runs that failed.",
        why="You pay for failed runs and get nothing back.",
        evidence=[
            f"{money(w.failed_cost)} of {money(w.cost)} was spent on failed runs.",
            f"That is {share}% of this week's spend.",
            f"{_runs(w.failed)} failed.",
            *_top_errors(w, 1),
        ],
        steps=_FAILURE_STEPS,
        clears_when="Failed runs are under 20% of the last 24 hours' spend.",
        action_label="See the failed runs",
        action_to=_run_link(a.agent_id, latest, status="failed"),
        saving=round(w.failed_cost, 4),
    )


_CACHE_DOCS = "https://docs.anthropic.com/en/docs/build-with-claude/prompt-caching"
_OPENAI_CACHE_DOCS = "https://developers.openai.com/api/docs/guides/prompt-caching"


def cache_writes_unread(a: AgentWindows, now: datetime) -> Result:
    w, d = a.week, a.day
    if w.cache_write < 10_000 or w.cache_read >= 0.1 * w.cache_write:
        return None
    if d.cache_write == 0 or d.cache_read >= d.cache_write / 3:
        return "Cache reads are catching up with cache writes."
    return Finding(
        type="cache_writes_unread",
        area="Cost",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Start reading the prompt cache in {a.agent_id}",
        summary=f"{w.cache_write:,.0f} tokens written to the cache and {w.cache_read:,.0f} read back.",
        why=(
            "Writing to the cache costs 25% more than normal input. "
            "You only get that back when a later run reads it."
        ),
        evidence=[
            f"{w.cache_write:,.0f} tokens written to the cache.",
            f"{w.cache_read:,.0f} tokens read from it.",
        ],
        steps=[
            "Check that the cached part, usually the system prompt and tool list, is exactly the "
            "same in every run.",
            "Move anything that changes, such as dates or ids, after the cached part.",
            "The cache lasts 5 minutes by default, so runs further apart than that never read it.",
        ],
        clears_when="Cache reads are at least a third of cache writes over the last 24 hours.",
        action_label="How prompt caching works",
        action_to=_CACHE_DOCS,
    )


_CLAUDE_FIX = """system=[
    {
        "type": "text",
        "text": SYSTEM_PROMPT,
        "cache_control": {"type": "ephemeral"},
    }
]"""


def cache_off(a: AgentWindows, now: datetime) -> Result:
    w = a.week
    model = (_top_model(w) or "").lower()
    if "claude" not in model or w.cache_reported < 5 or w.cache_read or w.cache_write:
        return None
    if w.input_tokens / w.runs < 5_000:
        return None
    return Finding(
        type="caching",
        area="Cost",
        severity="low",
        agent_id=a.agent_id,
        title=f"Turn on the prompt cache for {a.agent_id}",
        summary=(
            f"{_runs(w.runs)} used {w.input_tokens:,.0f} input tokens and none came from the cache."
        ),
        why="Cached input is billed at a tenth of the normal price.",
        evidence=[
            f"{_runs(w.runs)} used {w.input_tokens:,.0f} input tokens.",
            "None of them were read from the cache.",
        ],
        steps=[
            "Find the part of the prompt that is the same in every run.",
            "Mark it with cache_control, as in the example.",
            "Run twice and check that cache reads rise above zero. A prompt shorter than the "
            "model's minimum is not cached.",
        ],
        fix=_CLAUDE_FIX,
        clears_when="A run reads from the cache.",
        action_label="How prompt caching works",
        action_to=_CACHE_DOCS,
    )


def cache_openai(a: AgentWindows, now: datetime) -> Result:
    w = a.week
    model = (_top_model(w) or "").lower()
    if not re.match(r"(gpt|chatgpt|o[134])", model) or w.cache_reported < 5 or w.cache_read:
        return None
    if w.input_tokens / w.runs < 2_000:
        return None
    return Finding(
        type="cache_openai",
        area="Cost",
        severity="low",
        agent_id=a.agent_id,
        title=f"Make the prompts of {a.agent_id} cacheable",
        summary=(f"{_runs(w.runs)} used {w.input_tokens:,.0f} input tokens and none were cached."),
        why="OpenAI bills the repeated start of a prompt at a lower price, with no setting to turn on.",
        evidence=[
            f"{_runs(w.runs)} used {w.input_tokens:,.0f} input tokens.",
            "None of them were billed as cached.",
        ],
        steps=[
            "Put what stays the same, such as instructions and the tool list, at the start.",
            "Put what changes, such as user text, dates and ids, at the end.",
            "Prompts need at least 1,024 tokens to be cached.",
        ],
        clears_when="A run is billed for cached tokens.",
        action_label="How prompt caching works",
        action_to=_OPENAI_CACHE_DOCS,
    )


# A cheaper model in the same family for the models people most often over-use. Each target is
# in the price table, so a saving is always computed from real prices, never assumed. The
# first matching pattern wins.
_CHEAPER = [
    (re.compile(p), alt)
    for p, alt in [
        (r"claude.*opus", "claude-sonnet-4-5"),
        (r"claude.*sonnet-5", "claude-haiku-5-5"),
        (r"claude.*sonnet", "claude-haiku-4-5"),
        (r"gpt-4o(?!-mini)", "gpt-4o-mini"),
        (r"gpt-4-turbo|gpt-4$", "gpt-4o-mini"),
        (r"gemini-1\.5-pro", "gemini-1.5-flash"),
    ]
]


def cheaper_model(a: AgentWindows, now: datetime) -> Result:
    w = a.week
    model = _top_model(w)
    if not model:
        return None
    alt = next((alt for pattern, alt in _CHEAPER if pattern.search(model.lower())), None)
    if alt is None or not get_price(alt):
        return None
    rows = [r for r in w.runs_list if r.model == model]
    current = sum(r.cost for r in rows)
    if len(rows) < 5 or current / len(rows) <= 0.05:
        return None
    in_tok = sum(r.input_tokens for r in rows)
    out_tok = sum(r.output_tokens for r in rows)
    cheaper = calculate_cost(alt, int(in_tok), int(out_tok))
    if cheaper is None or current <= cheaper:
        return None
    return Finding(
        type="model_switch",
        area="Cost",
        severity="low",
        agent_id=a.agent_id,
        title=f"Try {alt} for {a.agent_id}",
        summary=f"The same tokens would have cost {money(cheaper)} instead of {money(current)}.",
        why="You may be paying for more model than the task needs.",
        evidence=[
            f"You spent {money(current)} on {model}, which is {money(current / len(rows))} per run.",
            f"{_runs(len(rows))} used {in_tok:,.0f} input tokens and {out_tok:,.0f} output tokens.",
        ],
        steps=[
            "Pick 10 real tasks.",
            f"Run them on {alt}.",
            "Switch only if the answers are as good.",
        ],
        clears_when="Most runs use a cheaper model.",
        action_label="See its runs",
        action_to=f"/traces?{urlencode({'agent': a.agent_id})}",
        saving=round(current - cheaper, 4),
    )


def no_cost(a: AgentWindows, now: datetime) -> Result:
    w = a.week
    model = _top_model(w)
    if w.runs < 3 or w.cost != 0 or price_status(model) == "free":
        return None
    why = (
        f"The model {model} has no price in the price table."
        if model
        else "These runs did not send a model name."
    )
    return Finding(
        type="instrumentation",
        area="Setup",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Record the cost of {a.agent_id}",
        summary=f"{_runs(w.runs)} with no cost recorded.",
        why="Without cost you cannot see spend, and cost alerts cannot fire.",
        evidence=[f"{_runs(w.runs)} with no cost recorded.", why],
        steps=[
            "Send the model name and token counts with each run.",
            "Check your client's example on the Integrations page.",
        ],
        clears_when="A run reports a cost.",
        action_label="Open the setup steps",
        action_to="/connect",
    )


def slower(a: AgentWindows, now: datetime) -> Result:
    w, p, d = a.week, a.prev, a.day
    wd, pd = w.durations, p.durations
    if len(wd) < 10 or len(pd) < 10:
        return None
    now_p95, before_p95 = _p95(wd), _p95(pd)
    if now_p95 is None or before_p95 is None:
        return None
    if not (now_p95 >= 1.5 * before_p95 and now_p95 >= 10_000):
        return None
    day_p95 = _p95(d.durations) if len(d.durations) >= 3 else None
    if day_p95 is not None and day_p95 < 1.2 * before_p95:
        return "Run times are back to normal."
    slowest = max((r for r in w.runs_list if r.duration_ms), key=lambda r: r.duration_ms or 0)
    return Finding(
        type="slower",
        area="Speed",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Speed up {a.agent_id}",
        summary=(
            f"95% of runs finished within {_short_time(now_p95)} this week, up from "
            f"{_short_time(before_p95)}."
        ),
        why="Slow runs keep people and other work waiting.",
        evidence=[
            f"95% of runs finished within {_short_time(now_p95)} this week and "
            f"{_short_time(before_p95)} the week before.",
            f"The median is {_short_time(statistics.median(wd))}.",
            f"{_runs(w.runs)} this week.",
        ],
        steps=[
            "Open the slowest run.",
            "Find its slowest step.",
            "Check whether it is a model call or a tool.",
        ],
        clears_when="The 95th percentile over the last 24 hours is under 1.2 times the earlier one.",
        action_label="Open the slowest run",
        action_to=_run_link(a.agent_id, slowest),
    )


def secrets(a: AgentWindows, now: datetime) -> Result:
    w, d = a.week, a.day
    if w.secrets <= 0:
        return None
    if d.secrets <= 0:
        return "No secrets were removed in the last 24 hours."
    by_day: Counter[Any] = Counter()
    for r in w.runs_list:
        by_day[r.ts.date()] += r.secrets
    peak_day, _ = by_day.most_common(1)[0]
    with_secrets = max((r for r in w.runs_list if r.secrets), key=lambda r: r.ts)
    noun = "secret was" if w.secrets == 1 else "secrets were"
    return Finding(
        type="secrets",
        area="Safety",
        severity="high",
        agent_id=a.agent_id,
        title=f"Keep secrets out of the run text of {a.agent_id}",
        summary=f"{w.secrets:,} {noun} removed from run text this week.",
        why="A key or password in a prompt or tool result may also have gone to your model provider.",
        evidence=[
            f"{w.secrets:,} {noun} removed this week.",
            f"The most were on {peak_day:%b} {peak_day.day}.",
        ],
        steps=[
            "Open a run where it happened.",
            "Find the input or tool result that contained it.",
            "Stop passing the secret into the prompt, and replace it if it left your machine.",
        ],
        clears_when="No secrets were removed in the last 24 hours.",
        action_label="Open the runs",
        action_to=_run_link(a.agent_id, with_secrets),
    )


def quiet_alert_off(a: AgentWindows, now: datetime, watched: set[str]) -> Result:
    w = a.week
    if a.agent_id in watched:
        return "The quiet alert is on."
    days = {r.ts.date() for r in w.runs_list}
    last = max((r.ts for r in w.runs_list), default=None)
    if len(days) < 5 or last is None or now - last > timedelta(days=3):
        return None
    return Finding(
        type="quiet_alert_off",
        area="Setup",
        severity="medium",
        agent_id=a.agent_id,
        title=f"Turn on the quiet alert for {a.agent_id}",
        summary=f"It ran on {len(days)} of the last 7 days and the quiet alert is off.",
        why="A crashed agent makes no runs, so no rule can catch it. The quiet alert can.",
        evidence=[
            f"Ran on {len(days)} of the last 7 days.",
            f"Last run {_ago(last, now)}.",
            "Quiet alert: off.",
        ],
        steps=[
            "Turn the alert on.",
            "Set the threshold, or let it work one out from past runs.",
            "Add a heartbeat if the agent sometimes waits for work.",
        ],
        clears_when="The alert is on.",
        action_label="Turn on the quiet alert",
        apply=True,
    )


_AGENT_RULES = (
    failing,
    timeouts,
    spend_up,
    failed_spend,
    cache_writes_unread,
    cache_off,
    cache_openai,
    cheaper_model,
    no_cost,
    slower,
    secrets,
)


# The kinds of finding each rule can produce, so a cleared problem finds its saved item.
_RULE_TYPES = {
    "failing": ("started_failing", "keeps_failing"),
    "timeouts": ("timeouts",),
    "spend_up": ("spend_up",),
    "failed_spend": ("failed_spend",),
    "cache_writes_unread": ("cache_writes_unread",),
    "cache_off": ("caching",),
    "cache_openai": ("cache_openai",),
    "cheaper_model": ("model_switch",),
    "no_cost": ("instrumentation",),
    "slower": ("slower",),
    "secrets": ("secrets",),
}


# Typical gap between runs, for choosing a sensible quiet-alert threshold.
def typical_gap_minutes(runs: list[Run]) -> float | None:
    times = sorted(r.ts for r in runs)
    gaps = [(b - a).total_seconds() / 60 for a, b in pairwise(times)]
    return statistics.median(gaps) if gaps else None


# ---- all rules ----------------------------------------------------------------------------


# One entry per (agent, kind): a Finding to show, or the note for a problem that has cleared.
def evaluate(
    db: Session, org_id: Any, now: datetime | None = None
) -> tuple[list[Finding], dict[tuple[str, str, str], str]]:
    from app.services import recommendation_rules_more as more

    now = now or datetime.now(UTC)
    agents = load(db, org_id, now)
    types = {**_RULE_TYPES, **more.RULE_TYPES}
    findings: list[Finding] = []
    outcomes: dict[tuple[str, str, str], str] = {}

    def take(result: Result, agent: str | None, kinds: tuple[str, ...]) -> None:
        if isinstance(result, list):
            for item in result:
                take(item, agent, kinds)
        elif isinstance(result, Finding):
            findings.append(result)
        elif isinstance(result, Cleared):
            outcomes[(agent or "", result.type, result.subject)] = result.note
        elif result:
            for kind in kinds:
                outcomes[(agent or "", kind, "")] = result

    watched = set(
        db.scalars(
            select(AgentMonitoring.agent_id).where(
                AgentMonitoring.org_id == org_id, AgentMonitoring.enabled.is_(True)
            )
        ).all()
    )
    for agent in agents.values():
        if agent.week.runs == 0:
            continue
        for rule in (*_AGENT_RULES, *more.RULES):
            take(rule(agent, now), agent.agent_id, types[rule.__name__])
        take(quiet_alert_off(agent, now, watched), agent.agent_id, ("quiet_alert_off",))

    if any(a.week.runs for a in agents.values()):
        channels = db.scalar(
            select(func.count())
            .select_from(NotificationChannel)
            .where(NotificationChannel.org_id == org_id, NotificationChannel.enabled.is_(True))
        )
        if not channels:
            count = sum(1 for a in agents.values() if a.week.runs)
            findings.append(
                Finding(
                    type="no_channel",
                    area="Setup",
                    severity="high",
                    agent_id=None,
                    title="Add a notification channel",
                    summary="You have no notification channel, so no alert can reach you.",
                    why=(
                        "An alert with no channel is only recorded in the dashboard. "
                        "You find out when you next look."
                    ),
                    evidence=[
                        f"{count} {'agent' if count == 1 else 'agents'} reported in the last "
                        "7 days.",
                        "0 channels are switched on.",
                    ],
                    steps=[
                        "Pick Slack, Discord, Telegram or email.",
                        "Add the webhook or token.",
                        "Press Test.",
                    ],
                    clears_when="One channel is switched on.",
                    action_label="Add a channel",
                    action_to="/alerts",
                )
            )
        else:
            outcomes[("", "no_channel", "")] = "A notification channel is on."

    take(more.retention(db, org_id), None, ("retention",))
    return findings, outcomes
