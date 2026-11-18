from app.core.pricing import calculate_cost


def test_known_model():
    cost = calculate_cost("gpt-4o-mini", input_tokens=1_000_000, output_tokens=1_000_000)
    assert cost == 0.75  # $0.15 + $0.60


def test_unknown_model_returns_zero():
    # Unknown models return 0.0 (no longer falls back to gpt-4o pricing)
    cost = calculate_cost("unknown-model-xyz", input_tokens=1_000_000, output_tokens=1_000_000)
    assert cost == 0.0


def test_zero_tokens():
    cost = calculate_cost("gpt-4o", input_tokens=0, output_tokens=0)
    assert cost == 0.0


def test_small_call():
    # 1000 input + 500 output tokens on claude-haiku-4-5
    cost = calculate_cost("claude-haiku-4-5", input_tokens=1000, output_tokens=500)
    # (1000 * 1.00 + 500 * 5.00) / 1_000_000 = (1000 + 2500) / 1_000_000 = 0.0035
    assert abs(cost - 0.0035) < 1e-9


def test_short_key_does_not_match_inside_unrelated_id():
    # a short key must not match inside an unrelated id
    assert (
        calculate_cost("ollama-custom-o1x", input_tokens=1_000_000, output_tokens=1_000_000) == 0.0
    )


def test_provider_prefix_and_date_suffix_resolve_to_base_model():
    base = calculate_cost("claude-haiku-4-5", 1_000_000, 1_000_000)
    assert calculate_cost("openrouter/anthropic/claude-haiku-4-5", 1_000_000, 1_000_000) == base
    assert calculate_cost("claude-haiku-4-5-20251001", 1_000_000, 1_000_000) == base


def test_bedrock_style_id_resolves():
    assert calculate_cost("us.anthropic.claude-3-5-haiku-20241022-v1:0", 1_000_000, 0) == 0.80


def test_unlisted_tier_variant_is_unpriced_not_base_price():
    # gpt-4o-nano is not in the table; it must not inherit gpt-4o pricing
    assert calculate_cost("gpt-4o-nano", 1_000_000, 1_000_000) == 0.0


def test_free_tier_model_is_zero():
    assert calculate_cost("vendor/some-model:free", 1_000_000, 1_000_000) == 0.0


def test_current_claude_and_gpt5_prices():
    # Spot checks against the published tables (2026-11-17)
    assert calculate_cost("claude-opus-4-7", 1_000_000, 1_000_000) == 30.00  # $5 + $25
    assert calculate_cost("claude-haiku-4-5", 1_000_000, 1_000_000) == 6.00  # $1 + $5
    assert calculate_cost("claude-sonnet-5-5", 1_000_000, 1_000_000) == 12.00  # $2 + $10
    assert calculate_cost("gpt-5", 1_000_000, 1_000_000) == 11.25  # $1.25 + $10
    assert calculate_cost("o3", 1_000_000, 1_000_000) == 10.00  # $2 + $8


def test_gpt5_tier_variants_do_not_inherit_base_price():
    assert calculate_cost("gpt-5.4-mini", 1_000_000, 0) == 0.75
    assert calculate_cost("gpt-5-mini-2099-01-01", 1_000_000, 0) == 0.25


def test_price_status_distinguishes_free_priced_unpriced():
    from app.core.pricing import price_status

    assert price_status("gpt-4o") == "priced"
    assert price_status("vendor/some-model:free") == "free"
    assert price_status("ollama/llama3") == "free"
    assert price_status("totally-unknown-model") == "unpriced"
    assert price_status(None) == "unpriced"


def test_run_payload_includes_price_status():
    from datetime import UTC, datetime

    from app.schemas.agent import RecentRun

    run = RecentRun(
        trace_id="t",
        status="success",
        cost_usd=0.0,
        duration_ms=None,
        error_message=None,
        timestamp=datetime.now(UTC),
        model="meituan/longcat-2.5:free",
    )
    assert run.model_dump()["price_status"] == "free"
