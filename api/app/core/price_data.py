# Read a ModelPrices dataset (dataset.json) into the table the server prices runs from. The file
# can come from the network, so nothing in it is trusted: parse_dataset checks the shape, the size
# and every number, and a file that fails is dropped whole. A model keeps all its price records
# (long-context, peak and off-peak, dated) and select_record picks the one a call is billed at.
# Prices are USD per million tokens.

from __future__ import annotations

import datetime
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SUPPORTED_SCHEMA = 1
MAX_BYTES = 8 * 1024 * 1024
# A real file lists well over a hundred models. A short list means a broken or truncated file.
MIN_MODELS = 50
# No model costs this much per million tokens; a larger number is a unit mistake.
MAX_PRICE = 1000.0
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HOURS = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-(([01]\d|2[0-3]):[0-5]\d|24:00)$")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# The price tiers the server can pick by itself. Others (batch, priority, a region) depend on how
# the caller bought the tokens, which a run does not say, so they are never chosen.
TIERS = ("standard", "long_context", "peak", "off_peak")
MAX_PROMPT = 10**9


# The file is not a usable ModelPrices dataset.
class PriceDataError(ValueError):
    pass


@dataclass(frozen=True)
class Provenance:
    confidence: str | None
    verified_at: str | None
    source_url: str | None


# One price a model can be billed at, and when it applies.
@dataclass(frozen=True)
class Record:
    tier: str
    input: float
    output: float
    cache_read: float | None = None
    cache_write: float | None = None
    min_prompt: int | None = None
    max_prompt: int | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    days: tuple[str, ...] = ()
    hours: tuple[tuple[str, str], ...] = ()

    def flat(self) -> dict[str, float]:
        row = {"input": self.input, "output": self.output}
        if self.cache_read is not None:
            row["cache_read"] = self.cache_read
        if self.cache_write is not None:
            row["cache_write"] = self.cache_write
        return row


@dataclass(frozen=True)
class Table:
    prices: dict[str, dict[str, float]]
    provenance: dict[str, Provenance]
    version: str
    generated_at: str | None
    records: dict[str, tuple[Record, ...]] = field(default_factory=dict)


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PriceDataError(f"{what} is not a number")
    number = float(value)
    if not math.isfinite(number) or number < 0 or number > MAX_PRICE:
        raise PriceDataError(f"{what} is out of range")
    return number


def _text(value: Any, limit: int = 300) -> str | None:
    return value[:limit] if isinstance(value, str) else None


def _optional_number(value: Any, what: str) -> float | None:
    return None if value is None else _number(value, what)


def _prompt_limit(value: Any, what: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_PROMPT:
        raise PriceDataError(f"{what} is out of range")
    return value


def _date(value: Any, what: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _DATE.match(value):
        raise PriceDataError(f"{what} is not a date")
    return value


# One price record, or None for one the server never picks (another tier, a region).
def _record(model_id: str, raw: dict[str, Any]) -> Record | None:
    if raw.get("tier") not in TIERS or raw.get("input") is None or raw.get("output") is None:
        return None
    conditions = raw.get("conditions")
    conditions = conditions if isinstance(conditions, dict) else {}
    if "region" in conditions:
        return None
    what = f"{model_id} {raw['tier']}"
    days = conditions.get("days_of_week") or []
    hours = conditions.get("utc_hours") or []
    if (
        not isinstance(days, list)
        or any(d not in DAYS for d in days)
        or not isinstance(hours, list)
        or any(not isinstance(h, str) or not _HOURS.match(h) for h in hours)
    ):
        raise PriceDataError(f"{what} has odd time conditions")
    return Record(
        tier=raw["tier"],
        input=_number(raw["input"], f"{what} input"),
        output=_number(raw["output"], f"{what} output"),
        cache_read=_optional_number(raw.get("cache_read"), f"{what} cache_read"),
        cache_write=_optional_number(raw.get("cache_write_5m"), f"{what} cache_write_5m"),
        min_prompt=_prompt_limit(conditions.get("min_prompt_tokens"), f"{what} min_prompt_tokens"),
        max_prompt=_prompt_limit(conditions.get("max_prompt_tokens"), f"{what} max_prompt_tokens"),
        effective_from=_date(raw.get("effective_from"), f"{what} effective_from"),
        effective_to=_date(raw.get("effective_to"), f"{what} effective_to"),
        days=tuple(days),
        hours=tuple(tuple(h.split("-", 1)) for h in hours),  # type: ignore[misc]
    )


def _is_peak(peak: Record, at: datetime.datetime) -> bool:
    if peak.days and DAYS[at.weekday()] not in peak.days:
        return False
    clock = f"{at.hour:02d}:{at.minute:02d}"
    return any(start <= clock < end for start, end in (peak.hours or (("00:00", "24:00"),)))


# The record a call is billed at, or None. `at` is the UTC time (None: unknown, so peak is used as
# an upper bound); the prompt counts every input token including cache reads and writes. Peak
# versus off-peak follows the UTC hour and weekday (Chinese holidays are not modelled), and a
# long-context record beats a standard one when both fit.
def select_record(
    records: tuple[Record, ...],
    at: datetime.datetime | None,
    prompt_tokens: int = 0,
) -> Record | None:
    day = at.date().isoformat() if at else datetime.datetime.now(datetime.UTC).date().isoformat()
    fit = [
        r
        for r in records
        if (not r.effective_from or day >= r.effective_from)
        and (not r.effective_to or day <= r.effective_to)
        and (r.min_prompt is None or prompt_tokens >= r.min_prompt)
        and (r.max_prompt is None or prompt_tokens <= r.max_prompt)
    ]
    timed = [r for r in fit if r.tier in ("peak", "off_peak")]
    fit = [r for r in fit if r.tier not in ("peak", "off_peak")]
    peak = next((r for r in timed if r.tier == "peak"), None)
    off = next((r for r in timed if r.tier == "off_peak"), None)
    if timed:
        if at is not None and peak and off:
            fit.append(peak if _is_peak(peak, at) else off)
        else:
            fit.append(peak or off)  # type: ignore[arg-type]
    fit.sort(key=lambda r: (r.tier == "long_context", r.min_prompt is not None), reverse=True)
    return fit[0] if fit else None


def _same(raw: dict[str, Any], record: Record) -> bool:
    return (
        raw.get("tier") == record.tier
        and raw.get("input") == record.input
        and raw.get("output") == record.output
        and raw.get("effective_from") == record.effective_from
        and raw.get("effective_to") == record.effective_to
    )


def parse_dataset(raw: bytes | str) -> Table:
    size = len(raw.encode() if isinstance(raw, str) else raw)
    if size > MAX_BYTES:
        raise PriceDataError("file is too large")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise PriceDataError("file is not valid JSON") from exc
    if not isinstance(data, dict):
        raise PriceDataError("file is not a JSON object")
    if data.get("schema_version") != SUPPORTED_SCHEMA:
        raise PriceDataError(f"unsupported schema_version {data.get('schema_version')!r}")
    models = data.get("models")
    if not isinstance(models, list):
        raise PriceDataError("file has no model list")

    prices: dict[str, dict[str, float]] = {}
    provenance: dict[str, Provenance] = {}
    all_records: dict[str, tuple[Record, ...]] = {}
    for model in models:
        if not isinstance(model, dict):
            continue
        model_id = model.get("id")
        if not isinstance(model_id, str) or not _ID.match(model_id):
            raise PriceDataError("a model id is missing or has odd characters")
        raw_records = [r for r in model.get("prices") or [] if isinstance(r, dict)]
        records = tuple(r for r in (_record(model_id, raw) for raw in raw_records) if r)
        flat = select_record(records, None)
        # Listed but not priced today: the server leaves it unpriced.
        if flat is None:
            continue
        prices[model_id] = flat.flat()
        all_records[model_id] = records
        chosen = next((raw for raw in raw_records if _same(raw, flat)), {})
        raw_source = chosen.get("provenance")
        source = raw_source if isinstance(raw_source, dict) else {}
        provenance[model_id] = Provenance(
            _text(source.get("confidence"), 40),
            _text(source.get("verified_at"), 40),
            _text(source.get("source_url")),
        )

    if len(prices) < MIN_MODELS:
        raise PriceDataError(f"only {len(prices)} priced models; the file looks incomplete")
    return Table(
        prices=prices,
        provenance=provenance,
        version=_text(data.get("dataset_version"), 60) or "unknown",
        generated_at=_text(data.get("generated_at"), 60),
        records=all_records,
    )


def load_file(path: Path) -> Table:
    return parse_dataset(path.read_bytes())


# The table as a dataset file, so what is saved is exactly what is in use.
def dump_table(table: Table) -> str:
    models = []
    for model_id, row in table.prices.items():
        source = table.provenance.get(model_id) or Provenance(None, None, None)
        records = table.records.get(model_id) or (
            Record(
                "standard",
                row["input"],
                row["output"],
                row.get("cache_read"),
                row.get("cache_write"),
            ),
        )
        provenance = {
            "confidence": source.confidence,
            "verified_at": source.verified_at,
            "source_url": source.source_url,
        }
        models.append(
            {
                "id": model_id,
                "prices": [_dump_record(r, provenance) for r in records],
            }
        )
    return json.dumps(
        {
            "schema_version": SUPPORTED_SCHEMA,
            "dataset_version": table.version,
            "generated_at": table.generated_at,
            "models": models,
        },
        separators=(",", ":"),
    )


def _dump_record(record: Record, provenance: dict[str, str | None]) -> dict[str, Any]:
    conditions: dict[str, Any] = {}
    if record.min_prompt is not None:
        conditions["min_prompt_tokens"] = record.min_prompt
    if record.max_prompt is not None:
        conditions["max_prompt_tokens"] = record.max_prompt
    if record.days:
        conditions["days_of_week"] = list(record.days)
    if record.hours:
        conditions["utc_hours"] = [f"{a}-{b}" for a, b in record.hours]
    out: dict[str, Any] = {
        "tier": record.tier,
        "input": record.input,
        "output": record.output,
        "cache_read": record.cache_read,
        "cache_write_5m": record.cache_write,
        "provenance": provenance,
    }
    if conditions:
        out["conditions"] = conditions
    if record.effective_from:
        out["effective_from"] = record.effective_from
    if record.effective_to:
        out["effective_to"] = record.effective_to
    return out
