from __future__ import annotations

import json
import logging
import re
import urllib.request
from typing import Any, Optional

logger = logging.getLogger(__name__)


# (input_per_M, output_per_M, cache_read_per_M | None, cache_write_per_M | None)
_T = tuple[float, float, Optional[float], Optional[float]]

# Keys are matched by prefix, longest first, so "claude-opus-4-20250514" finds "claude-opus-4"
# and "gpt-4o-mini" is found before "gpt-4o". Each block below names the vendor page its prices come
# from. The Python SDK, the server and the TypeScript package each hold a copy of this table, and a
# test fails when the Python and TypeScript copies disagree. The server prices from its own list.
PRICE_TABLE_UPDATED = "2026-12-08"

MODEL_PRICING: dict[str, _T] = {
    # Open-weight models are sold by many providers at different prices. These are OpenRouter's
    # listed prices on 2026-12-08, one provider's price and not a vendor list price. Moonshot's
    # own pricing page showed no prices, and the Kimi K3 prices on OpenRouter were inconsistent,
    # so K3 is left out.
    "kimi-k2.7-code": (0.63, 3.50, 0.15, None),
    "kimi-k2.6": (0.95, 4.00, 0.16, None),
    "kimi-k2.5": (0.50, 2.50, 0.15, None),
    # OpenAI, developers.openai.com/api/docs/pricing, standard tier, prompts up to 272K (checked
    # 2026-12-08).
    "gpt-6.2-astra": (8.00, 40.00, 0.40, None),
    "gpt-6.2-sol": (2.00, 10.00, 0.10, None),
    "gpt-6-astra": (10.00, 50.00, 1.00, None),
    "gpt-6.1-sol": (2.00, 10.00, 0.10, None),
    "gpt-6.1-terra": (1.00, 5.00, 0.05, None),
    "gpt-6-sol": (2.00, 10.00, 0.20, None),
    "gpt-6-luna": (0.10, 0.50, 0.01, None),
    "gpt-5.3-codex": (1.75, 14.00, 0.175, None),
    "chat-latest": (5.00, 30.00, 0.50, None),
    "gpt-5-search-api": (1.25, 10.00, 0.125, None),
    # OpenAI Codex models that the pricing page does not list; OpenRouter shows these prices.
    "gpt-5.1-codex-mini": (0.25, 2.00, 0.025, None),
    "gpt-5.1-codex": (1.25, 10.00, 0.125, None),
    # Anthropic, platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-08). Cache
    # write is the 5-minute rate.
    "claude-sonnet-4-6": (3.00, 15.00, 0.30, 3.75),
    "claude-sonnet-4-5": (3.00, 15.00, 0.30, 3.75),
    # Google Gemini API pricing page (aistudio.google.com/docs/pricing), paid tier, standard.
    # Gemini 3.8 and 3.6 Flash are 0.75 / 3.75 (cache 0.075) through 2026-12-31 and 1.50 / 7.50
    # (cache 0.15) from 2027-01-01.
    "gemini-4-carbon": (4.00, 20.00, 0.20, None),
    "gemini-4-neon": (3.00, 15.00, 0.15, None),
    "gemini-4-hydrogen": (1.50, 7.50, 0.075, None),
    "gemini-4-argon": (4.00, 20.00, 0.20, None),
    "gemini-3.8-flash": (0.75, 3.75, 0.075, None),
    "gemini-3.6-flash": (0.75, 3.75, 0.075, None),
    "gemini-3.5-flash-lite": (0.30, 2.50, 0.03, None),
    # Google models whose prices come from OpenRouter, which matched Google's page for every model
    # checked. Gemini 3.1 Pro is for prompts up to 200K.
    "gemini-3.7-flash": (0.75, 3.75, 0.075, None),
    "gemini-3.5-flash": (1.50, 9.00, 0.15, None),
    "gemini-3.1-pro-preview": (2.00, 12.00, 0.20, None),
    "gemini-3.1-flash-lite": (0.25, 1.50, 0.025, None),
    "gemini-3-flash-preview": (0.50, 3.00, 0.05, None),
    "gemini-2.5-flash-lite": (0.10, 0.40, 0.01, None),
    # xAI, docs.grok.com/docs/models. For prompts of 200K or more every token costs double.
    "grok-4.7": (2.00, 6.00, 0.50, None),
    "grok-4.6": (2.00, 6.00, 0.50, None),
    "grok-4.5": (2.00, 6.00, 0.30, None),
    "grok-4.3": (1.25, 2.50, 0.20, None),
    "grok-4.20": (1.25, 2.50, 0.20, None),
    # Mistral, docs.mistral.ai/inference/pricing (checked 2026-12-08). The -latest aliases are
    # left out because the page does not say what they point to.
    "mistral-large-4": (0.70, 2.10, 0.07, None),
    "mistral-large-2512": (0.50, 1.50, 0.05, None),
    "mistral-small-4": (0.15, 0.60, 0.015, None),
    "mistral-small-2603": (0.15, 0.60, 0.015, None),
    "ministral-14b": (0.20, 0.20, 0.02, None),
    "ministral-8b": (0.15, 0.15, 0.015, None),
    "ministral-3b": (0.10, 0.10, 0.01, None),
    "magistral-medium": (2.00, 5.00, None, None),
    "magistral-small": (0.50, 1.50, None, None),
    # Cohere. The pricing FAQ on cohere.com/pricing gives the older versions; Command A and
    # Command A+ come from OpenRouter.
    "command-a-plus": (0.30, 1.50, 0.15, None),
    "command-a": (2.50, 10.00, None, None),
    "command-r7b": (0.0375, 0.15, None, None),
    "command-r-plus-04-2024": (3.00, 15.00, None, None),
    "command-r-03-2024": (0.50, 1.50, None, None),
    # DeepSeek, api-docs.deepseek.com/quick_start/pricing, peak-hour rates (off-peak is half). Old
    # names are billed at the Flash price.
    "deepseek-flash": (0.30, 1.20, 0.006, None),
    "deepseek-v4.1-flash": (0.30, 1.20, 0.006, None),
    "deepseek-v4-flash": (0.30, 1.20, 0.006, None),
    "deepseek-v4-pro": (1.32, 3.96, 0.044, None),
    # Z.ai GLM, docs.z.ai/guides/overview/pricing (checked 2026-12-08, USD).
    "glm-5.4": (1.40, 4.40, 0.26, None),
    "glm-5.3-flashx": (0.37, 1.25, 0.075, None),
    "glm-5.3-flash": (0.15, 0.50, 0.03, None),
    "glm-5.3": (1.40, 4.40, 0.26, None),
    "glm-5.2": (1.40, 4.40, 0.26, None),
    "glm-5.1": (1.40, 4.40, 0.26, None),
    "glm-5": (1.00, 3.20, 0.20, None),
    "glm-4.7-flashx": (0.07, 0.40, 0.01, None),
    "glm-4.7-flash": (0.00, 0.00, 0.00, None),
    "glm-4.7": (0.60, 2.20, 0.11, None),
    "glm-4.6v-flashx": (0.04, 0.40, 0.004, None),
    "glm-4.6v-flash": (0.00, 0.00, 0.00, None),
    "glm-4.6v": (0.30, 0.90, 0.05, None),
    "glm-4.6": (0.60, 2.20, 0.11, None),
    "glm-4.5v": (0.60, 1.80, 0.11, None),
    "glm-4.5-airx": (1.10, 4.50, 0.22, None),
    "glm-4.5-air": (0.20, 1.10, 0.03, None),
    "glm-4.5-x": (2.20, 8.90, 0.45, None),
    "glm-4.5-flash": (0.00, 0.00, 0.00, None),
    "glm-4.5": (0.60, 2.20, 0.11, None),
    # MiniMax, platform.minimax.io/docs/guides/pricing-paygo (checked 2026-12-08). M3 is the
    # standard rate for prompts up to 512K.
    "minimax-m4": (0.80, 3.10, 0.05, None),
    "minimax-m3.1-flash": (0.15, 0.60, 0.015, None),
    "minimax-m3": (0.30, 1.20, 0.06, None),
    # Alibaba Qwen, alibabacloud.com/help/en/model-studio/model-pricing, international (Singapore)
    # USD, lowest prompt-size tier.
    "qwen4-max": (1.50, 4.50, None, None),
    "qwen3.8-max": (2.00, 6.00, None, None),
    "qwen3.7-max": (2.50, 7.50, None, None),
    "qwen-max": (1.60, 6.40, None, None),
    "qwen3.8-flash": (0.15, 0.47, None, None),
    "qwen3.7-flash": (0.03, 0.13, None, None),
    "qwen3.6-flash": (0.25, 1.50, None, None),
    "qwen3.5-flash": (0.10, 0.40, None, None),
    "qwen-flash": (0.05, 0.40, None, None),
    # Prices follow platform.claude.com/docs/en/about-claude/pricing and
    # developers.openai.com/api/docs/pricing (standard tier, short context).
    "claude-fable-5-2": (8.00, 40.00, 0.2, 10.00),
    "claude-fable-5-1": (10.00, 50.00, 0.25, 12.50),
    "claude-fable-5": (10.00, 50.00, 1.00, 12.50),
    "claude-mythos-5-2": (8.00, 40.00, 0.2, 10.00),
    "claude-mythos-5-1": (10.00, 50.00, 0.25, 12.50),
    "claude-mythos-5": (10.00, 50.00, 1.00, 12.50),
    "claude-opus-5-5": (4.00, 20.00, 0.2, 5.00),
    "claude-opus-5": (5.00, 25.00, 0.5, 6.25),
    "claude-opus-4-8": (5.00, 25.00, 0.5, 6.25),
    "claude-opus-4-7": (5.00, 25.00, 0.5, 6.25),
    "claude-opus-4-6": (5.00, 25.00, 0.5, 6.25),
    "claude-opus-4-5": (5.00, 25.00, 0.5, 6.25),
    "claude-opus-4-1": (15.00, 75.00, 1.50, 18.75),
    "claude-sonnet-5-5": (2.00, 10.00, 0.1, 2.50),
    "claude-sonnet-5": (2.00, 10.00, 0.2, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-haiku-4-5": (1.00, 5.00, 0.1, 1.25),
    "gpt-5.6-sol": (5.00, 30.00, 0.50, None),
    "gpt-5.6-terra": (2.00, 12.00, 0.2, None),
    "gpt-5.6-luna": (0.20, 1.20, 0.02, None),
    "gpt-5.5-pro": (30.00, 180.00, None, None),
    "gpt-5.5": (5.00, 30.00, 0.5, None),
    "gpt-5.4-mini": (0.75, 4.50, 0.075, None),
    "gpt-5.4-nano": (0.20, 1.25, 0.02, None),
    "gpt-5.2-pro": (21.00, 168.00, None, None),
    "gpt-5.2": (1.75, 14.00, 0.175, None),
    "gpt-5.1": (1.25, 10.00, 0.125, None),
    "gpt-5-pro": (15.00, 120.00, None, None),
    "gpt-5-mini": (0.25, 2.00, 0.025, None),
    "gpt-5-nano": (0.05, 0.40, 0.005, None),
    "gpt-5": (1.25, 10.00, 0.125, None),
    "o3-pro": (20.00, 80.00, None, None),
    "claude-opus-4": (15.00, 75.00, 1.50, 18.75),
    "claude-sonnet-4": (3.00, 15.00, 0.30, 3.75),
    "claude-haiku-4": (1.00, 5.00, 0.1, 1.25),
    "claude-3-7-sonnet": (3.00, 15.00, 0.30, 3.75),
    "claude-3-5-sonnet": (3.00, 15.00, 0.30, 3.75),
    "claude-3-5-haiku": (0.80, 4.00, 0.08, 1.00),
    "claude-3-opus": (15.00, 75.00, 1.50, 18.75),
    "claude-3-haiku": (0.25, 1.25, 0.03, 0.30),
    "claude-3-sonnet": (3.00, 15.00, None, None),
    "gpt-4.1-nano": (0.10, 0.40, 0.025, None),
    "gpt-4.1-mini": (0.40, 1.60, 0.10, None),
    "gpt-4.1": (2.00, 8.00, 0.50, None),
    "gpt-4o-mini": (0.15, 0.60, 0.075, None),
    "gpt-4o": (2.50, 10.00, 1.25, None),
    "gpt-4-turbo": (10.00, 30.00, None, None),
    "gpt-4": (30.00, 60.00, None, None),
    "gpt-3.5-turbo": (0.50, 1.50, None, None),
    "o3-mini": (1.10, 4.40, 0.55, None),
    "o3": (2.00, 8.00, 0.5, None),
    "o1-mini": (1.10, 4.40, 0.55, None),
    "o1": (15.00, 60.00, 7.50, None),
    "gemini-2.5-pro": (1.25, 10.00, 0.125, None),
    "gemini-2.5-flash": (0.30, 2.50, 0.03, None),
    "gemini-2.0-flash": (0.10, 0.40, None, None),
    "gemini-1.5-pro": (1.25, 5.00, None, None),
    "gemini-1.5-flash": (0.075, 0.30, None, None),
    "deepseek-reasoner": (0.28, 0.42, 0.028, None),
    "deepseek-chat": (0.28, 0.42, 0.028, None),
    "deepseek-coder": (0.28, 0.42, 0.028, None),
    "llama-4-maverick": (0.35, 1.00, 0.17, None),
    "llama-4-scout": (0.10, 0.30, None, None),
    "llama-3.3-70b": (0.59, 0.79, 0.295, None),
    "qwen3-235b": (0.14, 0.80, 0.05, None),
    "qwen3-32b": (0.08, 0.28, None, None),
    "trinity-large": (0.25, 1.00, 0.25, 0.25),
    "trinity-mini": (0.045, 0.15, 0.045, 0.045),
    "kimi-k2": (0.50, 2.80, None, None),
    "deepseek-v3": (0.27, 1.00, None, None),
    "deepseek-r1": (0.50, 2.15, 0.35, None),
    "gpt-5.4-pro": (30.00, 180.00, None, None),
    "gpt-5.4": (2.50, 15.00, 0.25, None),
    "anthropic.claude-opus-5-5": (4.00, 20.00, None, None),
    "anthropic.claude-opus-5": (5.00, 25.00, None, None),
    "anthropic.claude-opus-4-8": (5.00, 25.00, None, None),
    "anthropic.claude-opus-4-7": (5.00, 25.00, None, None),
    "anthropic.claude-opus-4-6": (5.00, 25.00, None, None),
    "anthropic.claude-opus-4-5": (5.00, 25.00, None, None),
    "anthropic.claude-opus-4-1": (15.00, 75.00, None, None),
    "anthropic.claude-sonnet-5-5": (2.00, 10.00, None, None),
    "anthropic.claude-sonnet-5": (2.00, 10.00, None, None),
    "anthropic.claude-haiku-5-5": (0.10, 0.50, None, None),
    "anthropic.claude-haiku-4-5": (1.00, 5.00, None, None),
    "anthropic.claude-opus-4": (15.00, 75.00, None, None),
    "anthropic.claude-sonnet-4": (3.00, 15.00, None, None),
    "anthropic.claude-haiku-4": (0.80, 4.00, None, None),
    "anthropic.claude-3-5-sonnet": (3.00, 15.00, None, None),
    "anthropic.claude-3-5-haiku": (0.80, 4.00, None, None),
    "amazon.nova-pro": (0.80, 3.20, None, None),
    "amazon.nova-lite": (0.06, 0.24, None, None),
    "amazon.nova-micro": (0.035, 0.14, None, None),
}

_SORTED_KEYS: list[str] = sorted(MODEL_PRICING, key=len, reverse=True)

# Tier words change the price by a large factor. A model id whose unmatched remainder starts
# with one of these must not inherit the base model's price (e.g. "gpt-5.5-mini" vs "gpt-5.5").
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


def _prefix_matches(model: str, key: str) -> bool:
    if not model.startswith(key):
        return False
    # A key only matches at a boundary: "gpt-4" must not price "gpt-4o-nano" or "gpt-4.1-x".
    if len(model) > len(key) and model[len(key)] not in "-:@/_":
        return False
    # Skip separators, version digits and dots ("gpt-5" + ".5-mini") to reach the first word.
    rest = re.sub(r"^[-:@/_.0-9]+", "", model[len(key) :])
    first = re.split(r"[-:@/_.0-9]", rest, maxsplit=1)[0]
    return first not in _TIER_WORDS


_RUNTIME_REGISTRY: dict[str, _T] = {}
_SORTED_RUNTIME: list[str] = []


# Register model prices at startup. Each entry maps a model id (or prefix) to a dict with input,
# output, cache_read and cache_write, or to a 4-tuple. They beat the static table, and cost_overrides
# passed to estimate_cost() beat them.
def register_prices(
    catalog: dict[str, dict[str, float | None] | _T],
) -> None:
    global _SORTED_RUNTIME
    for model, pricing in catalog.items():
        key = model.lower()
        if isinstance(pricing, dict):
            cache_read = pricing.get("cache_read")
            cache_write = pricing.get("cache_write")
            entry: _T = (
                float(pricing.get("input") or 0),
                float(pricing.get("output") or 0),
                None if cache_read is None else float(cache_read),
                None if cache_write is None else float(cache_write),
            )
        else:
            entry = pricing
        _RUNTIME_REGISTRY[key] = entry
    _SORTED_RUNTIME = sorted(_RUNTIME_REGISTRY, key=len, reverse=True)
    logger.debug("agentmetrics: registered %d model price entries", len(_RUNTIME_REGISTRY))


# Try litellm's model cost database. Returns None if litellm is not installed
# or the model is not in its database.
def _try_litellm(
    model_lower: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
) -> float | None:
    try:
        import litellm  # type: ignore[import-not-found]  # litellm is an optional dependency

        cost_map: dict[str, Any] = getattr(litellm, "model_cost", None) or {}
        if not cost_map:
            return None

        # litellm uses exact model IDs; try exact, then strip date suffix
        import re

        entry = cost_map.get(model_lower) or cost_map.get(re.sub(r"-\d{8}$", "", model_lower))
        if not entry:
            return None

        in_per_m = (entry.get("input_cost_per_token") or 0) * 1_000_000
        out_per_m = (entry.get("output_cost_per_token") or 0) * 1_000_000
        cr_raw = entry.get("cache_read_input_token_cost")
        cw_raw = entry.get("cache_creation_input_token_cost")
        cr_per_m: float | None = float(cr_raw) * 1_000_000 if cr_raw is not None else None
        cw_per_m: float | None = float(cw_raw) * 1_000_000 if cw_raw is not None else None

        return _compute(
            (in_per_m, out_per_m, cr_per_m, cw_per_m),
            input_tokens,
            output_tokens,
            cache_read_tokens,
            cache_write_tokens,
        )
    except Exception:
        return None


_OPENROUTER_CACHE: dict[str, _T] = {}
_SORTED_OPENROUTER: list[str] = []


# Load live prices from OpenRouter's /api/v1/models once at startup and cache them for the process.
# Returns the number of models loaded. Needs network access and an OpenRouter API key.
def populate_from_openrouter(
    api_key: str,
    base_url: str = "https://openrouter.ai",
    timeout: int = 15,
) -> int:
    global _SORTED_OPENROUTER
    url = f"{base_url.rstrip('/')}/api/v1/models"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data: dict[str, Any] = json.loads(resp.read())
    except Exception as exc:
        logger.warning("agentmetrics: populate_from_openrouter failed: %s", exc)
        return 0

    loaded = 0
    for m in data.get("data", []):
        model_id = (m.get("id") or "").lower()
        if not model_id:
            continue
        p = m.get("pricing") or {}
        prompt = p.get("prompt")
        completion = p.get("completion")
        if prompt is None and completion is None:
            continue
        in_per_m = float(prompt or 0) * 1_000_000
        out_per_m = float(completion or 0) * 1_000_000
        cr_raw = p.get("cache_read") or p.get("cached_prompt") or p.get("input_cache_read")
        cw_raw = p.get("cache_write") or p.get("cache_creation") or p.get("input_cache_write")
        cr_per_m: float | None = float(cr_raw) * 1_000_000 if cr_raw is not None else None
        cw_per_m: float | None = float(cw_raw) * 1_000_000 if cw_raw is not None else None
        key = model_id.split("/", 1)[1] if "/" in model_id else model_id
        _OPENROUTER_CACHE[key] = (in_per_m, out_per_m, cr_per_m, cw_per_m)
        loaded += 1

    _SORTED_OPENROUTER = sorted(_OPENROUTER_CACHE, key=len, reverse=True)
    logger.info("agentmetrics: loaded %d model prices from OpenRouter", loaded)
    return loaded


# USD cost for a model and its token counts, or None when the model is unknown (it never guesses).
# Prices come from, in order: cost_overrides, register_prices(), the static table, LiteLLM, then the
# OpenRouter cache. A "provider/" prefix is stripped and versioned ids match by prefix.
def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    cost_overrides: dict[str, _T] | None = None,
) -> float | None:
    if not any([input_tokens, output_tokens, cache_read_tokens, cache_write_tokens]):
        return 0.0

    model_lower = (model or "").lower().strip()
    if not model_lower:
        return None

    if "/" in model_lower:
        model_lower = model_lower.split("/", 1)[1]

    if cost_overrides:
        for key in sorted(cost_overrides, key=len, reverse=True):
            if model_lower.startswith(key.lower()):
                return _compute(
                    cost_overrides[key],
                    input_tokens,
                    output_tokens,
                    cache_read_tokens,
                    cache_write_tokens,
                )

    for key in _SORTED_RUNTIME:
        if _prefix_matches(model_lower, key):
            return _compute(
                _RUNTIME_REGISTRY[key],
                input_tokens,
                output_tokens,
                cache_read_tokens,
                cache_write_tokens,
            )

    for key in _SORTED_KEYS:
        if _prefix_matches(model_lower, key):
            return _compute(
                MODEL_PRICING[key],
                input_tokens,
                output_tokens,
                cache_read_tokens,
                cache_write_tokens,
            )

    litellm_result = _try_litellm(
        model_lower, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens
    )
    if litellm_result is not None:
        return litellm_result

    for key in _SORTED_OPENROUTER:
        if model_lower.startswith(key) or model_lower == key:
            return _compute(
                _OPENROUTER_CACHE[key],
                input_tokens,
                output_tokens,
                cache_read_tokens,
                cache_write_tokens,
            )

    # unknown model — never guesses
    return None


def _compute(
    prices: _T,
    in_t: int,
    out_t: int,
    cache_read: int,
    cache_write: int,
) -> float:
    in_p: float = prices[0] or 0.0
    out_p: float = prices[1] or 0.0
    cr_p: float | None = prices[2] if len(prices) > 2 else None
    cw_p: float | None = prices[3] if len(prices) > 3 else None

    cost = (in_t / 1_000_000.0) * in_p + (out_t / 1_000_000.0) * out_p
    if cache_read and cr_p is not None:
        cost += (cache_read / 1_000_000.0) * cr_p
    if cache_write and cw_p is not None:
        cost += (cache_write / 1_000_000.0) * cw_p
    return round(cost, 6)
