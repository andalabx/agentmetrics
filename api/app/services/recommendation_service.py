# Rule-based recommendation engine.
# Rules use actual usage data (model, token ratios, cache hit rate) for honest savings estimates.

import logging
import re
import uuid
from typing import Any
from urllib.parse import quote, urlencode

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.pricing import calculate_cost, get_price, price_status
from app.database import IS_SQLITE
from app.db_compat import id_param
from app.schemas.agent import Recommendation, RecommendationAction

logger = logging.getLogger(__name__)

# A cheaper model in the same family for the models people most often over-use. Each target is
# in the price table, so a saving is always computed from real prices, never assumed. Order
# matters: the first matching pattern wins.
_CHEAPER_ALTERNATIVES: list[tuple[re.Pattern[str], str]] = [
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


# The cheaper model to try instead of `model`, or None. The float is kept for callers.
def _find_cheaper_alternative(model: str) -> tuple[str, float] | None:
    name = (model or "").lower()
    for pattern, alt in _CHEAPER_ALTERNATIVES:
        if pattern.search(name):
            return alt, 0.0
    return None


# Adds per-agent enrichment fields to agents_data dicts:
# - top_model: the model used in the most runs
# - cache_read_tokens: total cache read tokens
# - total_input_tokens: total input tokens
# - already_caching: bool - cache_read_tokens > 0
# - cache_savings_possible: estimated monthly savings from caching if not already caching
def enrich_agents_data(
    org_id: uuid.UUID | str, agents_data: list[dict[str, Any]], db: Session
) -> list[dict[str, Any]]:
    if not agents_data:
        return agents_data

    org_id = id_param(org_id)
    agent_ids = [a["agent_id"] for a in agents_data]
    placeholders = ", ".join(f":id_{i}" for i in range(len(agent_ids)))
    params: dict[str, Any] = {"org_id": org_id}
    for i, aid in enumerate(agent_ids):
        params[f"id_{i}"] = aid

    try:
        _nsm = "AND kind = 'run'"
        if IS_SQLITE:
            cache_read_json = "CAST(json_extract(run_metadata, '$.cache_read_tokens') AS INTEGER)"
            cache_write_json = "CAST(json_extract(run_metadata, '$.cache_write_tokens') AS INTEGER)"
        else:
            cache_read_json = "(run_metadata->>'cache_read_tokens')::numeric::bigint"
            cache_write_json = "(run_metadata->>'cache_write_tokens')::numeric::bigint"

        model_rows = db.execute(
            text(f"""
            SELECT agent_id, model,
                   COUNT(*) AS cnt,
                   SUM(cost_usd) AS model_cost,
                   COALESCE(SUM(input_tokens), 0) AS in_tok,
                   COALESCE(SUM(output_tokens), 0) AS out_tok
            FROM events
            WHERE org_id = :org_id
              AND agent_id IN ({placeholders})
              AND model IS NOT NULL
              {_nsm}
            GROUP BY agent_id, model
            ORDER BY agent_id, cnt DESC
        """),
            params,
        ).fetchall()

        top_models: dict[str, dict[str, Any]] = {}
        for row in model_rows:
            aid = row[0]
            if aid not in top_models:
                top_models[aid] = {
                    "model": row[1],
                    "model_cost": float(row[3] or 0),
                    "input_tokens": int(row[4] or 0),
                    "output_tokens": int(row[5] or 0),
                }

        cache_rows = db.execute(
            text(f"""
            SELECT agent_id,
                   SUM(input_tokens) AS input_tokens,
                   COALESCE(SUM(COALESCE(cache_read_tokens,  {cache_read_json})), 0) AS cache_read,
                   COALESCE(SUM(COALESCE(cache_write_tokens, {cache_write_json})), 0) AS cache_write
            FROM events
            WHERE org_id = :org_id
              AND agent_id IN ({placeholders})
              {_nsm}
            GROUP BY agent_id
        """),
            params,
        ).fetchall()

        cache_data: dict[str, dict[str, Any]] = {
            row[0]: {
                "input_tokens": int(row[1] or 0),
                "cache_read": int(row[2] or 0),
                "cache_write": int(row[3] or 0),
            }
            for row in cache_rows
        }

        error_rows = db.execute(
            text(f"""
            SELECT agent_id, SUBSTR(error_message, 1, 120) AS msg, COUNT(*) AS cnt
            FROM events
            WHERE org_id = :org_id
              AND agent_id IN ({placeholders})
              AND status = 'failed'
              AND error_message IS NOT NULL AND error_message != ''
              {_nsm}
            GROUP BY agent_id, SUBSTR(error_message, 1, 120)
            ORDER BY agent_id, cnt DESC
        """),
            params,
        ).fetchall()
        errors: dict[str, list[tuple[str, int]]] = {}
        for row in error_rows:
            if len(errors.setdefault(row[0], [])) < 3:
                errors[row[0]].append((row[1], int(row[2])))

        for agent in agents_data:
            aid = agent["agent_id"]
            model_info = top_models.get(aid, {})
            cache_info = cache_data.get(aid, {})

            agent["top_model"] = model_info.get("model")
            agent["top_model_cost"] = model_info.get("model_cost", 0.0)
            agent["top_model_input_tokens"] = model_info.get("input_tokens", 0)
            agent["top_model_output_tokens"] = model_info.get("output_tokens", 0)
            agent["top_errors"] = errors.get(aid, [])
            agent["cache_read_tokens"] = cache_info.get("cache_read", 0)
            agent["cache_write_tokens"] = cache_info.get("cache_write", 0)
            agent["total_input_tokens"] = cache_info.get("input_tokens", 0)
            agent["already_caching"] = cache_info.get("cache_read", 0) > 0

    except Exception as exc:
        logger.warning("[recommendations] enrich_agents_data failed: %s", exc)

    return agents_data


def _money(value: float) -> str:
    return f"${value:,.2f}" if value >= 0.01 else f"${value:.4f}"


def _agent_link(agent_id: str, **query: str) -> str:
    return f"/traces?{urlencode({'agent': agent_id, **query}, quote_via=quote)}"


# Advice drawn only from what an agent's runs show: its failures, models and cache use.
#
# Every recommendation carries the evidence it rests on and a button to the page where the
# problem can be seen. Savings are computed from the agent's real token counts at the real
# list prices, or left at zero when they cannot be known. Each one clears itself once the
# data stops showing the problem.
def run_basic_rules(agents_data: list[Any]) -> list[Recommendation]:
    recommendations = []

    for agent in agents_data:
        agent_id = agent.get("agent_id", "")
        total_calls = agent.get("total_calls", 0)
        failed = agent.get("failed", 0)
        total_cost = agent.get("total_cost", 0.0)
        avg_cost = agent.get("avg_cost", 0.0)
        success_rate = agent.get("success_rate", 100.0)
        top_model = agent.get("top_model")
        total_input_tokens = agent.get("total_input_tokens", 0)

        if total_calls == 0:
            continue

        failure_rate = failed / total_calls
        wasted = round(failed * avg_cost, 4)
        errors = [f"{n}\u00d7 {msg}" for msg, n in agent.get("top_errors", [])]
        wasted_line = [f"{_money(wasted)} spent on failed runs"] if wasted > 0.0001 else []
        see_failures = RecommendationAction(
            label="See the failed runs", to=_agent_link(agent_id, status="failed")
        )

        if total_calls >= 5 and success_rate < 80 and failed > 0:
            recommendations.append(
                Recommendation(
                    type="reliability",
                    priority="high",
                    title=f"'{agent_id}' fails {failure_rate:.0%} of its runs",
                    description=(
                        "Fix the most common error first: it is the quickest way to bring the "
                        "success rate back above 95%."
                    ),
                    evidence=[f"{failed} of {total_calls} runs failed", *errors, *wasted_line],
                    action=see_failures,
                    estimated_savings_usd=wasted,
                    agent_id=agent_id,
                )
            )
        elif failed >= 3:
            recommendations.append(
                Recommendation(
                    type="error_fix",
                    priority="medium" if failure_rate > 0.05 else "low",
                    title=f"'{agent_id}' has {failed} failed runs",
                    description="Open a failed run to see which step broke and why.",
                    evidence=[
                        f"{failed} of {total_calls} runs failed ({failure_rate:.0%})",
                        *errors,
                        *wasted_line,
                    ],
                    action=see_failures,
                    estimated_savings_usd=wasted,
                    agent_id=agent_id,
                )
            )

        alt = _find_cheaper_alternative(top_model or "")
        if alt and avg_cost > 0.05 and top_model:
            alt_name, _ = alt
            in_tok = agent.get("top_model_input_tokens", 0)
            out_tok = agent.get("top_model_output_tokens", 0)
            # What the same tokens would have cost on the alternative, at published prices.
            current = agent.get("top_model_cost", 0.0)
            cheaper = calculate_cost(alt_name, in_tok, out_tok) if get_price(alt_name) else None
            if cheaper is not None and current > cheaper:
                recommendations.append(
                    Recommendation(
                        type="model_switch",
                        priority="medium",
                        title=f"Try {alt_name} for '{agent_id}'",
                        description=(
                            f"The same tokens would have cost {_money(cheaper)} on {alt_name}. Run a "
                            "few real tasks on it first: a cheaper model only saves money if the "
                            "answers hold up."
                        ),
                        evidence=[
                            f"{_money(current)} spent on {top_model} ({_money(avg_cost)} per run)",
                            f"{in_tok:,} input and {out_tok:,} output tokens over {total_calls} runs",
                        ],
                        action=RecommendationAction(
                            label="Review its runs", to=_agent_link(agent_id)
                        ),
                        estimated_savings_usd=round(current - cheaper, 4),
                        agent_id=agent_id,
                    )
                )

        # Only Claude needs caching switched on (OpenAI caches long prompts by itself), and there
        # has to be enough input for it to matter.
        if (
            top_model
            and "claude" in top_model.lower()
            and total_input_tokens >= 50_000
            and not agent.get("already_caching", False)
        ):
            recommendations.append(
                Recommendation(
                    type="caching",
                    priority="low",
                    title=f"'{agent_id}' never reads from the prompt cache",
                    description=(
                        "If the system prompt or tool list repeats between runs, mark it with "
                        "cache_control so repeats are billed at the cache-read rate. This is "
                        "listed until cache reads show up in its runs."
                    ),
                    evidence=[
                        f"{total_input_tokens:,} input tokens across {total_calls} runs",
                        "0 cache-read tokens",
                    ],
                    action=RecommendationAction(
                        label="How prompt caching works",
                        to="https://docs.claude.com/en/docs/build-with-claude/prompt-caching",
                    ),
                    estimated_savings_usd=0.0,
                    agent_id=agent_id,
                )
            )

        # A model that is genuinely free (priced at zero) is not a problem; a missing or unknown
        # model is, because spend cannot be worked out.
        if total_calls >= 3 and total_cost == 0.0 and price_status(top_model) != "free":
            why = (
                f"'{top_model}' is not in the price table"
                if top_model
                else "no model name was sent with these runs"
            )
            recommendations.append(
                Recommendation(
                    type="instrumentation",
                    priority="medium",
                    title=f"No cost is being recorded for '{agent_id}'",
                    description=(
                        "Spend is worked out from the model name and token counts on each run. "
                        "Send both so this agent's cost shows up."
                    ),
                    evidence=[f"{total_calls} runs, $0 tracked", why],
                    action=RecommendationAction(label="Setup instructions", to="/connect"),
                    estimated_savings_usd=0.0,
                    agent_id=agent_id,
                )
            )

    recommendations.sort(
        key=lambda r: (
            {"high": 0, "medium": 1, "low": 2}.get(r.priority, 3),
            -(r.estimated_savings_usd or 0),
        )
    )
    return recommendations[:15]


_ACTIVE_STATUSES = ("open", "in_progress")
# Set automatically when the condition behind a recommendation goes away. Not settable by
# users; a recurrence re-opens it.
_CLEARED = "cleared"


# Persist the live recommendations and return them all, each with its real id and status.
#
# Recommendations are computed from current data on every request. This keeps a row per
# (agent, type) so a user's status survives refreshes. Callers decide what to show: the
# Insights tabs list every status, the Overview only the active ones. Ones whose condition
# has cleared are marked "cleared" (not returned) and re-open if it returns. Falls back to
# the unsynced list if the table cannot be used, so the page never breaks.
def sync_recommendations(
    org_id: uuid.UUID | str, recs: list[Recommendation], db: Session
) -> list[Recommendation]:
    try:
        oid = id_param(org_id)
        rows = (
            db.execute(
                text("""
            SELECT id, agent_id, type, status, priority, title, description, estimated_saving_usd, created_at
            FROM recommendations WHERE org_id = :org_id
        """),
                {"org_id": oid},
            )
            .mappings()
            .all()
        )
        existing = {(r["agent_id"] or "", r["type"]): dict(r) for r in rows}

        current: set[tuple[str, str]] = set()
        synced: list[Recommendation] = []
        for rec in recs:
            key = (rec.agent_id or "", rec.type)
            current.add(key)
            row = existing.get(key)
            if row is None:
                new_id = id_param(uuid.uuid4())
                db.execute(
                    text("""
                    INSERT INTO recommendations
                        (id, org_id, agent_id, type, priority, title, description, estimated_saving_usd, status)
                    VALUES (:id, :org_id, :agent_id, :type, :priority, :title, :description, :saving, 'open')
                """),
                    {
                        "id": new_id,
                        "org_id": oid,
                        "agent_id": rec.agent_id,
                        "type": rec.type,
                        "priority": rec.priority,
                        "title": rec.title,
                        "description": rec.description,
                        "saving": rec.estimated_savings_usd,
                    },
                )
                rec.id, rec.status = new_id, "open"
                synced.append(rec)
                continue

            status = "open" if row["status"] == _CLEARED else row["status"]
            changed = (
                row["status"] != status
                or row["priority"] != rec.priority
                or row["title"] != rec.title
                or row["description"] != rec.description
                or float(row["estimated_saving_usd"] or 0) != float(rec.estimated_savings_usd or 0)
            )
            if changed:
                db.execute(
                    text("""
                    UPDATE recommendations
                    SET priority = :priority, title = :title, description = :description,
                        estimated_saving_usd = :saving, status = :status, updated_at = CURRENT_TIMESTAMP
                    WHERE id = :id
                """),
                    {
                        "id": row["id"],
                        "priority": rec.priority,
                        "title": rec.title,
                        "description": rec.description,
                        "saving": rec.estimated_savings_usd,
                        "status": status,
                    },
                )
            rec.id, rec.status = str(row["id"]), status
            if row["created_at"] is not None:
                rec.created_at = row["created_at"]
            synced.append(rec)

        for key, row in existing.items():
            if key not in current and row["status"] in _ACTIVE_STATUSES:
                db.execute(
                    text("""
                    UPDATE recommendations SET status = :cleared, updated_at = CURRENT_TIMESTAMP WHERE id = :id
                """),
                    {"id": row["id"], "cleared": _CLEARED},
                )

        db.commit()
        return synced
    except Exception as exc:
        db.rollback()
        logger.warning("[recommendations] sync failed, returning unsynced list: %s", exc)
        return recs
