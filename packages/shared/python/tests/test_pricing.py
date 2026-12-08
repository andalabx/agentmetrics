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


def test_openai_gpt_6_and_the_corrected_gpt_5_6_sol():
    # OpenAI lists 5 / 30 for gpt-5.6-sol. The table used to say 4 / 20.
    assert estimate_cost("gpt-5.6-sol", M, M) == 35.00
    assert estimate_cost("gpt-6.2-astra", M, M) == 48.00
    assert estimate_cost("gpt-6.2-sol", M, M) == 12.00
    assert estimate_cost("gpt-6-luna", M, M) == 0.60
    assert estimate_cost("gpt-6.1-terra", M, 0, cache_read_tokens=M) == 1.05


def test_variants_with_a_different_price_do_not_inherit_the_base_price():
    # Image, codex and realtime variants are billed differently, so they are unpriced unless listed.
    assert estimate_cost("gpt-5.4-image-2", M, M) is None
    assert estimate_cost("gpt-5.1-codex-mini", M, 0) == 0.25
    assert estimate_cost("gpt-5.3-codex", M, M) == 15.75
    assert estimate_cost("gemini-4-live", M, M) is None


def test_google_xai_and_mistral_models():
    assert estimate_cost("gemini-4-carbon", M, M) == 24.00
    assert estimate_cost("gemini-3.5-flash-lite", M, M) == 2.80
    assert estimate_cost("gemini-3.5-flash-lite-preview", M, M) is None
    assert estimate_cost("grok-4.20-0309-reasoning", M, M) == 3.75
    assert estimate_cost("grok-4.7", M, M) == 8.00
    assert estimate_cost("mistral-large-4-0", M, M) == 2.80
    assert estimate_cost("mistral-large-2512", M, M) == 2.00


def test_deepseek_glm_minimax_and_qwen_models():
    assert estimate_cost("deepseek-v4-pro", M, M) == 5.28
    assert estimate_cost("deepseek-v4-flash", M, M) == 1.50
    assert estimate_cost("glm-5.4", M, M) == 5.80
    assert estimate_cost("glm-4.5v", M, M) == 2.40
    assert estimate_cost("glm-4.5-air", M, M) == 1.30
    assert estimate_cost("glm-4.7-flash", M, M) == 0.0
    assert estimate_cost("minimax-m4", M, M) == 3.90
    assert estimate_cost("minimax-m3.1", M, M) is None
    assert estimate_cost("qwen4-max", M, M) == 6.00


def test_every_listed_model_has_a_sane_price():
    from agentmetrics_shared.pricing import MODEL_PRICING

    for key, (inp, out, read, write) in MODEL_PRICING.items():
        assert inp >= 0 and out >= 0, key
        assert read is None or read <= inp or "claude" in key, key
        assert write is None or write >= inp, key
