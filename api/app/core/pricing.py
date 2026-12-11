import logging
import re
from pathlib import Path

from app.core.price_data import Provenance, Table, load_file
from app.core.pricing_local import LOCAL_PRICES

logger = logging.getLogger(__name__)

# Model prices, per 1M tokens (USD). Keys: input, output, cache_read and cache_write (both optional;
# cache_write is the 5-minute rate, Claude only). They come from a ModelPrices dataset: the
# snapshot bundled with the server, or a newer copy the price refresh has downloaded. Models the
# dataset does not list keep their entry in pricing_local.py.
BUNDLED_FILE = Path(__file__).resolve().parent.parent / "price_list" / "dataset.json"

MODEL_PRICES: dict[str, dict[str, float]] = {}
# Where each dataset price came from: confidence, date checked, source page.
PRICE_PROVENANCE: dict[str, Provenance] = {}
PRICE_DATASET_VERSION = "none"
PRICE_TABLE_UPDATED = "unknown"


# Make `table` the prices the server charges from. Each name is swapped with one assignment.
def use_table(table: Table) -> None:
    global MODEL_PRICES, PRICE_PROVENANCE, PRICE_DATASET_VERSION, PRICE_TABLE_UPDATED
    merged = {key: dict(value) for key, value in LOCAL_PRICES.items()}
    merged.update(table.prices)
    PRICE_PROVENANCE = dict(table.provenance)
    PRICE_DATASET_VERSION = table.version
    PRICE_TABLE_UPDATED = (table.generated_at or "unknown")[:10]
    MODEL_PRICES = merged


# Where the price for `model` was read from, or None for a local-only entry.
def price_provenance(model: str) -> Provenance | None:
    return PRICE_PROVENANCE.get(model)


use_table(load_file(BUNDLED_FILE))


# A known key only prices a longer model id when it sits on a boundary ("openrouter/<key>",
# "anthropic.<key>-v2:0", "<key>-20251001"). Substring matching is not allowed: it priced
# "o1" against any id containing "o1".
_BOUNDARY_BEFORE = r"(?:^|[/.:@])"
_BOUNDARY_AFTER = r"(?=$|[-:@/_])"

# Tier words change the price by a large factor. If the unmatched remainder of a model id
# starts with one, the base model's price is wrong, so report "unpriced" rather than guess.
_TIER_WORDS = frozenset(
    {
        "mini",
        "nano",
        "micro",
        "lite",
        "light",
        "flash",
        "pro",
        "turbo",
        "plus",
        "max",
        "small",
        "medium",
        "large",
        "fast",
        "preview",
        "codex",
        "image",
        "audio",
        "realtime",
        "search",
        "live",
    }
)

# Compiled patterns for one table. Tied to the table object, so installing a new table
# rebuilds them.
_pattern_cache: tuple[dict[str, dict[str, float]], list[tuple[str, re.Pattern[str]]]] | None = None


def _patterns(table: dict[str, dict[str, float]]) -> list[tuple[str, re.Pattern[str]]]:
    global _pattern_cache
    if _pattern_cache is None or _pattern_cache[0] is not table:
        _pattern_cache = (
            table,
            [
                (key, re.compile(_BOUNDARY_BEFORE + re.escape(key.lower()) + _BOUNDARY_AFTER))
                for key in sorted(table, key=len, reverse=True)
            ],
        )
    return _pattern_cache[1]


def _fuzzy_lookup(model: str) -> dict[str, float] | None:
    # One table for the whole lookup, even if a refresh swaps it meanwhile.
    table = MODEL_PRICES
    if "/" in model:
        short = model.split("/")[-1]
        if short in table:
            return table[short]

    lower = model.lower()
    for key, pattern in _patterns(table):
        match = pattern.search(lower)
        if not match:
            continue
        remainder = lower[match.end() :].lstrip("-:@/_")
        first_word = re.split(r"[-:@/_.0-9]", remainder, maxsplit=1)[0]
        if first_word in _TIER_WORDS:
            continue
        return table[key]

    return None


def get_price(model: str) -> dict[str, float] | None:
    prices = MODEL_PRICES.get(model) or _fuzzy_lookup(model)
    if prices is None and model.lower().endswith(":free"):
        # OpenRouter-style free tier ids (e.g. "vendor/model:free")
        prices = {"input": 0.0, "output": 0.0}
    if prices is None:
        logger.debug("[pricing] Unknown model %r - cost not estimated", model)
        return None
    return prices


# "free" (priced at zero), "priced", or "unpriced" (model missing from the table).
#
# Lets the UI tell a genuinely free model apart from one whose cost is simply unknown.
def price_status(model: str | None) -> str:
    if not model:
        return "unpriced"
    prices = get_price(model)
    if prices is None:
        return "unpriced"
    return "free" if not prices.get("input") and not prices.get("output") else "priced"


def calculate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    prices = get_price(model)
    if prices is None:
        return 0.0
    return (
        input_tokens * prices["input"] / 1_000_000
        + output_tokens * prices["output"] / 1_000_000
        + cache_read_tokens * prices.get("cache_read", 0.0) / 1_000_000
        + cache_write_tokens * prices.get("cache_write", 0.0) / 1_000_000
    )


def get_all_models() -> list[str]:
    return list(MODEL_PRICES.keys())
