from agentmetrics_shared.pricing import estimate_cost

M = 1_000_000


def test_current_claude_prices():
    # $5 + $25, not the retired $15/$75
    assert estimate_cost("claude-opus-4-7", M, M) == 30.00
    # retired Opus 4 keeps $15/$75
    assert estimate_cost("claude-opus-4-20250514", M, M) == 90.00
    assert estimate_cost("claude-haiku-4-5-20251001", M, M) == 6.00
    assert estimate_cost("claude-sonnet-5-5", M, M) == 12.00


def test_current_openai_prices():
    assert estimate_cost("gpt-5", M, M) == 11.25
    assert estimate_cost("openai/gpt-5.4", M, M) == 17.50
    assert estimate_cost("o3", M, M) == 10.00
    assert estimate_cost("o3-pro", M, M) == 100.00


def test_unlisted_tier_variant_does_not_inherit_base_price():
    assert estimate_cost("gpt-5.5-mini", M, M) is None
    assert estimate_cost("gpt-4o-nano", M, M) is None


def test_listed_tier_variants_still_resolve():
    assert estimate_cost("gpt-4o-mini", M, 0) == 0.15
    assert estimate_cost("gpt-5.4-mini", M, 0) == 0.75
