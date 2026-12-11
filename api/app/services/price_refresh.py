# Keep the model prices current from ModelPrices: once a day, and when a run arrives for a model
# with no price, download the public price list (a plain GET that carries no run data or model
# names, on a background thread, so a failure never touches ingestion). A download is checked first;
# an older file is ignored and a price that moves more than 10 times keeps its old value. The prices
# in use are saved next to the database, and runs recorded without a cost then get one.

from __future__ import annotations

import datetime
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from app.config import _data_dir, settings
from app.core import pricing
from app.core.price_data import (
    MAX_BYTES,
    PriceDataError,
    Table,
    dump_table,
    load_file,
    parse_dataset,
)
from app.core.pricing_local import LOCAL_PRICES

logger = logging.getLogger(__name__)

# A model that moved further than this keeps its old price until a person looks at it.
MAX_MOVE = 10.0
# Downloads triggered by an unknown model are at most this far apart, and one model is not
# reported again for a day.
MISS_COOLDOWN_SECONDS = 3600
SEEN_UNKNOWN_SECONDS = 24 * 3600
_MAX_SEEN = 2000
_USER_AGENT = "price-refresh/1.0"
_FILE_NAME = "prices.json"

_lock = threading.Lock()
_state_lock = threading.Lock()


@dataclass
class _State:
    last_miss_refresh: float = 0.0
    last_success: float | None = None
    last_error: str | None = None
    seen_unknown: dict[str, float] = field(default_factory=dict)


_state = _State()


@dataclass(frozen=True)
class Result:
    ok: bool
    changed: bool = False
    added: tuple[str, ...] = ()
    held_back: tuple[str, ...] = ()
    version: str | None = None
    message: str = ""


def enabled() -> bool:
    return settings.PRICE_SOURCE == "modelprices"


def saved_file() -> Path:
    url = settings.DATABASE_URL
    if url.startswith("sqlite:///") and ":memory:" not in url:
        return Path(url[len("sqlite:///") :]).parent / _FILE_NAME
    return _data_dir() / _FILE_NAME


# True unless `candidate` is older than the prices in use.
def _newer(candidate: Table, current_generated: str, current_version: str) -> bool:
    if candidate.generated_at and current_generated != "unknown":
        return candidate.generated_at[:10] >= current_generated
    return candidate.version >= current_version


# Use the copy saved by an earlier refresh, if it is valid and not older than the bundle.
def load_saved() -> bool:
    path = saved_file()
    try:
        table = load_file(path)
    except FileNotFoundError:
        return False
    except (OSError, PriceDataError) as exc:
        logger.warning("[prices] ignoring the saved price file %s: %s", path, exc)
        return False
    if not _newer(table, pricing.PRICE_TABLE_UPDATED, pricing.PRICE_DATASET_VERSION):
        return False
    pricing.use_table(table)
    logger.info("[prices] using saved prices, dataset %s", table.version)
    return True


def _download(url: str) -> bytes:
    headers = {"User-Agent": _USER_AGENT, "Accept": "application/json"}
    with httpx.stream(
        "GET", url, headers=headers, timeout=httpx.Timeout(20.0), follow_redirects=False
    ) as response:
        if response.status_code != 200:
            raise PriceDataError(f"the price server answered HTTP {response.status_code}")
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_bytes():
            total += len(chunk)
            if total > MAX_BYTES:
                raise PriceDataError("the price file is too large")
            chunks.append(chunk)
    return b"".join(chunks)


def _moved_too_far(old: dict[str, float], new: dict[str, float]) -> bool:
    for key in ("input", "output"):
        before, after = old.get(key, 0.0), new.get(key, 0.0)
        if before == after:
            continue
        if before == 0 or after == 0:
            return True
        ratio = after / before
        if ratio > MAX_MOVE or ratio < 1 / MAX_MOVE:
            return True
    return False


# Put back the old price of any dataset model that moved suspiciously far.
def _guard(table: Table) -> tuple[Table, tuple[str, ...]]:
    held = []
    prices = dict(table.prices)
    provenance = dict(table.provenance)
    records = dict(table.records)
    # Only models priced from a dataset so far are guarded.
    for model_id in pricing.PRICE_PROVENANCE:
        old = pricing.MODEL_PRICES.get(model_id)
        new = prices.get(model_id)
        if old is not None and new is not None and _moved_too_far(old, new):
            prices[model_id] = old
            provenance[model_id] = pricing.PRICE_PROVENANCE[model_id]
            if model_id in pricing.PRICE_RECORDS:
                records[model_id] = pricing.PRICE_RECORDS[model_id]
            else:
                records.pop(model_id, None)
            held.append(model_id)
    if not held:
        return table, ()
    return Table(prices, provenance, table.version, table.generated_at, records), tuple(held)


def _save(table: Table) -> None:
    path = saved_file()
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(dump_table(table), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        # The prices still work for this run of the server; they just will not survive a restart.
        logger.warning("[prices] could not save the price file %s: %s", path, exc)


# Download, check and install the latest prices. Never raises.
def refresh(reason: str = "scheduled") -> Result:
    if not enabled():
        return Result(ok=False, message="price refresh is off")
    if not _lock.acquire(blocking=False):
        return Result(ok=False, message="a refresh is already running")
    try:
        try:
            table = parse_dataset(_download(settings.PRICE_URL))
        except (PriceDataError, httpx.HTTPError, OSError) as exc:
            with _state_lock:
                _state.last_error = str(exc)[:200]
            logger.warning(
                "[prices] refresh (%s) failed, keeping the current prices: %s", reason, exc
            )
            return Result(ok=False, message=str(exc)[:200])

        if not _newer(table, pricing.PRICE_TABLE_UPDATED, pricing.PRICE_DATASET_VERSION):
            with _state_lock:
                _state.last_success = time.time()
                _state.last_error = None
            return Result(ok=True, version=table.version, message="the downloaded list is older")

        table, held = _guard(table)
        before = pricing.MODEL_PRICES
        merged_view = {**LOCAL_PRICES, **table.prices}
        added = tuple(sorted(k for k in table.prices if k not in before))
        changed = (
            merged_view != before
            or table.records != pricing.PRICE_RECORDS
            or table.version != pricing.PRICE_DATASET_VERSION
        )
        with _state_lock:
            _state.last_success = time.time()
            _state.last_error = None
        if not changed:
            return Result(ok=True, version=table.version, held_back=held, message="no change")
        pricing.use_table(table)
        _save(table)
        logger.info(
            "[prices] refresh (%s): dataset %s, %d new model(s), %d held back",
            reason,
            table.version,
            len(added),
            len(held),
        )
        for model_id in held:
            logger.warning(
                "[prices] %s moved more than %.0fx; kept the old price", model_id, MAX_MOVE
            )
        return Result(ok=True, changed=True, added=added, held_back=held, version=table.version)
    finally:
        _lock.release()


# Give runs recorded without a cost one, for models that have a price now. Returns the count.
def backfill(db) -> int:  # type: ignore[no-untyped-def]
    from sqlalchemy import or_, select

    from app.models.event import Event

    no_cost = or_(Event.cost_usd.is_(None), Event.cost_usd == 0)
    has_tokens = or_(Event.input_tokens > 0, Event.output_tokens > 0)
    models = db.execute(
        select(Event.model)
        .where(Event.model.is_not(None), no_cost, has_tokens)
        .distinct()
        .limit(500)
    ).scalars()
    fixed = 0
    hours: set[datetime.datetime] = set()
    for model in [m for m in models if pricing.price_status(m) == "priced"]:
        last_id = None
        while True:
            query = (
                select(Event).where(Event.model == model, no_cost, has_tokens).order_by(Event.id)
            )
            if last_id is not None:
                query = query.where(Event.id > last_id)
            rows = db.execute(query.limit(500)).scalars().all()
            if not rows:
                break
            for row in rows:
                cost = pricing.calculate_cost(
                    model,
                    int(row.input_tokens or 0),
                    int(row.output_tokens or 0),
                    int(row.cache_read_tokens or 0),
                    int(row.cache_write_tokens or 0),
                    at=row.timestamp,
                )
                if cost > 0:
                    row.cost_usd = cost
                    fixed += 1
                    if row.timestamp is not None:
                        hours.add(row.timestamp)
            db.commit()
            last_id = rows[-1].id
    if fixed:
        # The hourly and monthly totals were worked out when these runs had no cost.
        from app.services.aggregation_service import reaggregate_hours, run_monthly_aggregation

        reaggregate_hours(db, hours)
        run_monthly_aggregation(db)
    return fixed


def _refresh_and_backfill(reason: str) -> None:
    from app.database import SessionLocal

    result = refresh(reason)
    if not (result.ok and result.changed and result.added):
        return
    db = SessionLocal()
    try:
        fixed = backfill(db)
        if fixed:
            logger.info("[prices] gave %d earlier run(s) a cost", fixed)
    except Exception:
        db.rollback()
        logger.exception("[prices] could not fill in the cost of earlier runs")
    finally:
        db.close()


# The daily scheduled refresh.
def job() -> None:
    _refresh_and_backfill("daily")


# A run arrived for a model with no price. Ask for fresh prices, at most once an hour.
#
# Cheap and non-blocking: it records the name in memory and, if it is time, starts a background
# thread. The model name is never sent anywhere.
def note_unknown(model: str) -> None:
    if not enabled() or not model:
        return
    now = time.monotonic()
    with _state_lock:
        seen = _state.seen_unknown
        if now - seen.get(model, -SEEN_UNKNOWN_SECONDS) < SEEN_UNKNOWN_SECONDS:
            return
        # A flood of made-up names must not grow memory without limit.
        if len(seen) >= _MAX_SEEN:
            seen.clear()
        seen[model] = now
        if now - _state.last_miss_refresh < MISS_COOLDOWN_SECONDS and _state.last_miss_refresh:
            return
        _state.last_miss_refresh = now
    threading.Thread(
        target=_refresh_and_backfill, args=("unknown model",), name="price-refresh", daemon=True
    ).start()


# Called once at startup: use the saved copy, and refresh soon if it is more than a day old.
def start() -> None:
    load_saved()
    if not enabled():
        return
    try:
        age = time.time() - saved_file().stat().st_mtime
    except OSError:
        age = float("inf")
    if age > 20 * 3600:
        timer = threading.Timer(30.0, _refresh_and_backfill, args=("startup",))
        timer.daemon = True
        timer.start()


def status() -> dict[str, object]:
    with _state_lock:
        return {
            "source": settings.PRICE_SOURCE,
            "dataset_version": pricing.PRICE_DATASET_VERSION,
            "prices_as_of": pricing.PRICE_TABLE_UPDATED,
            "last_success": _state.last_success,
            "last_error": _state.last_error,
        }


__all__ = ["Result", "backfill", "job", "note_unknown", "refresh", "start", "status"]
