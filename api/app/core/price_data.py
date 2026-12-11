"""Read a ModelPrices dataset (dataset.json) into the flat table the server prices runs from.

The file can come from the bundled snapshot or from the network, so nothing in it is trusted:
`parse_dataset` checks the shape, the size and every number, and raises `PriceDataError` on
anything it does not like. A file that fails is dropped as a whole.

Prices are USD per million tokens. A model has several price records (a long-context tier, a
peak and off-peak rate, a dated change); the table keeps the one a plain call is billed at, the
same choice the server made before it read this file.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SUPPORTED_SCHEMA = 1
MAX_BYTES = 8 * 1024 * 1024
# A real file lists well over a hundred models. A short list means a broken or truncated file.
MIN_MODELS = 50
# No model costs this much per million tokens; a larger number is a unit mistake.
MAX_PRICE = 1000.0
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$")
_PRICE_FIELDS = ("input", "output", "cache_read", "cache_write_5m")


class PriceDataError(ValueError):
    """The file is not a usable ModelPrices dataset."""


@dataclass(frozen=True)
class Provenance:
    confidence: str | None
    verified_at: str | None
    source_url: str | None


@dataclass(frozen=True)
class Table:
    prices: dict[str, dict[str, float]]
    provenance: dict[str, Provenance]
    version: str
    generated_at: str | None


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PriceDataError(f"{what} is not a number")
    number = float(value)
    if not math.isfinite(number) or number < 0 or number > MAX_PRICE:
        raise PriceDataError(f"{what} is out of range")
    return number


def _text(value: Any, limit: int = 300) -> str | None:
    return value[:limit] if isinstance(value, str) else None


def _plain_record(model: dict[str, Any]) -> dict[str, Any] | None:
    """The price record a call is billed at: the standard (or peak) rate with no start date."""
    records = [r for r in model.get("prices") or [] if isinstance(r, dict)]
    for record in records:
        if record.get("tier") in ("standard", "peak") and not record.get("effective_from"):
            return record
    return records[0] if records else None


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
    for model in models:
        if not isinstance(model, dict):
            continue
        model_id = model.get("id")
        if not isinstance(model_id, str) or not _ID.match(model_id):
            raise PriceDataError("a model id is missing or has odd characters")
        record = _plain_record(model)
        if record is None or record.get("input") is None or record.get("output") is None:
            continue  # listed but not priced: the server leaves it unpriced
        row = {"input": _number(record["input"], f"{model_id} input")}
        row["output"] = _number(record["output"], f"{model_id} output")
        for field_name, target in (("cache_read", "cache_read"), ("cache_write_5m", "cache_write")):
            if record.get(field_name) is not None:
                row[target] = _number(record[field_name], f"{model_id} {field_name}")
        prices[model_id] = row
        raw_source = record.get("provenance")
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
    )


def load_file(path: Path) -> Table:
    return parse_dataset(path.read_bytes())


def dump_table(table: Table) -> str:
    """The table as a dataset file, so what is saved is exactly what is in use."""
    models = []
    for model_id, row in table.prices.items():
        source = table.provenance.get(model_id) or Provenance(None, None, None)
        models.append(
            {
                "id": model_id,
                "prices": [
                    {
                        "tier": "standard",
                        "input": row["input"],
                        "output": row["output"],
                        "cache_read": row.get("cache_read"),
                        "cache_write_5m": row.get("cache_write"),
                        "provenance": {
                            "confidence": source.confidence,
                            "verified_at": source.verified_at,
                            "source_url": source.source_url,
                        },
                    }
                ],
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
