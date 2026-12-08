import logging
import re

# Update this date whenever model prices are refreshed.
PRICE_TABLE_UPDATED = "2026-12-08"

logger = logging.getLogger(__name__)

# Model pricing -- per 1M tokens (USD).
# Keys: input, output, cache_read (optional), cache_write (optional).
# cache_read is the price of a cached input token. cache_write is the 5-minute rate (Claude only).
# Unmapped models fall back to _fuzzy_lookup; unknown models return None.
MODEL_PRICES: dict[str, dict[str, float]] = {
    # Open-weight models are sold by many providers at different prices. These are OpenRouter's
    # listed prices on 2026-12-08, one provider's price and not a vendor list price. Moonshot's
    # own pricing page showed no prices, and the Kimi K3 prices on OpenRouter were inconsistent,
    # so K3 is left out.
    "kimi-k2.7-code": {"input": 0.63, "output": 3.50, "cache_read": 0.15},
    "kimi-k2.6": {"input": 0.95, "output": 4.00, "cache_read": 0.16},
    "kimi-k2.5": {"input": 0.50, "output": 2.50, "cache_read": 0.15},
    "llama-4-maverick": {"input": 0.35, "output": 1.00, "cache_read": 0.17},
    "llama-4-scout": {"input": 0.10, "output": 0.30},
    # OpenAI, developers.openai.com/api/docs/pricing, standard tier, prompts up to 272K (checked
    # 2026-12-08).
    "gpt-6.2-astra": {"input": 8.00, "output": 40.00, "cache_read": 0.40},
    "gpt-6.2-sol": {"input": 2.00, "output": 10.00, "cache_read": 0.10},
    "gpt-6-astra": {"input": 10.00, "output": 50.00, "cache_read": 1.00},
    "gpt-6.1-sol": {"input": 2.00, "output": 10.00, "cache_read": 0.10},
    "gpt-6.1-terra": {"input": 1.00, "output": 5.00, "cache_read": 0.05},
    "gpt-6-sol": {"input": 2.00, "output": 10.00, "cache_read": 0.20},
    "gpt-6-luna": {"input": 0.10, "output": 0.50, "cache_read": 0.01},
    "gpt-5.3-codex": {"input": 1.75, "output": 14.00, "cache_read": 0.175},
    "chat-latest": {"input": 5.00, "output": 30.00, "cache_read": 0.50},
    "gpt-5-search-api": {"input": 1.25, "output": 10.00, "cache_read": 0.125},
    # OpenAI Codex models that the pricing page does not list; OpenRouter shows these prices.
    "gpt-5.1-codex-mini": {"input": 0.25, "output": 2.00, "cache_read": 0.025},
    "gpt-5.1-codex": {"input": 1.25, "output": 10.00, "cache_read": 0.125},
    # Google Gemini API pricing page (aistudio.google.com/docs/pricing), paid tier, standard.
    # Gemini 3.8 and 3.6 Flash are 0.75 / 3.75 (cache 0.075) through 2026-12-31 and 1.50 / 7.50
    # (cache 0.15) from 2027-01-01.
    "gemini-4-carbon": {"input": 4.00, "output": 20.00, "cache_read": 0.20},
    "gemini-4-neon": {"input": 3.00, "output": 15.00, "cache_read": 0.15},
    "gemini-4-hydrogen": {"input": 1.50, "output": 7.50, "cache_read": 0.075},
    "gemini-4-argon": {"input": 4.00, "output": 20.00, "cache_read": 0.20},
    "gemini-3.8-flash": {"input": 0.75, "output": 3.75, "cache_read": 0.075},
    "gemini-3.6-flash": {"input": 0.75, "output": 3.75, "cache_read": 0.075},
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50, "cache_read": 0.03},
    # Google models whose prices come from OpenRouter, which matched Google's page for every model
    # checked. Gemini 3.1 Pro is for prompts up to 200K.
    "gemini-3.7-flash": {"input": 0.75, "output": 3.75, "cache_read": 0.075},
    "gemini-3.5-flash": {"input": 1.50, "output": 9.00, "cache_read": 0.15},
    "gemini-3.1-pro-preview": {"input": 2.00, "output": 12.00, "cache_read": 0.20},
    "gemini-3.1-flash-lite": {"input": 0.25, "output": 1.50, "cache_read": 0.025},
    "gemini-3-flash-preview": {"input": 0.50, "output": 3.00, "cache_read": 0.05},
    "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40, "cache_read": 0.01},
    # xAI, docs.grok.com/docs/models. For prompts of 200K or more every token costs double.
    "grok-4.7": {"input": 2.00, "output": 6.00, "cache_read": 0.50},
    "grok-4.6": {"input": 2.00, "output": 6.00, "cache_read": 0.50},
    "grok-4.5": {"input": 2.00, "output": 6.00, "cache_read": 0.30},
    "grok-4.3": {"input": 1.25, "output": 2.50, "cache_read": 0.20},
    "grok-4.20": {"input": 1.25, "output": 2.50, "cache_read": 0.20},
    # Mistral, docs.mistral.ai/inference/pricing (checked 2026-12-08). The -latest aliases are
    # left out because the page does not say what they point to.
    "mistral-large-4": {"input": 0.70, "output": 2.10, "cache_read": 0.07},
    "mistral-large-2512": {"input": 0.50, "output": 1.50, "cache_read": 0.05},
    "mistral-small-4": {"input": 0.15, "output": 0.60, "cache_read": 0.015},
    "mistral-small-2603": {"input": 0.15, "output": 0.60, "cache_read": 0.015},
    "ministral-14b": {"input": 0.20, "output": 0.20, "cache_read": 0.02},
    "ministral-8b": {"input": 0.15, "output": 0.15, "cache_read": 0.015},
    "ministral-3b": {"input": 0.10, "output": 0.10, "cache_read": 0.01},
    "magistral-medium": {"input": 2.00, "output": 5.00},
    "magistral-small": {"input": 0.50, "output": 1.50},
    # Cohere. The pricing FAQ on cohere.com/pricing gives the older versions; Command A and
    # Command A+ come from OpenRouter.
    "command-a-plus": {"input": 0.30, "output": 1.50, "cache_read": 0.15},
    "command-a": {"input": 2.50, "output": 10.00},
    "command-r7b": {"input": 0.0375, "output": 0.15},
    "command-r-plus-04-2024": {"input": 3.00, "output": 15.00},
    "command-r-03-2024": {"input": 0.50, "output": 1.50},
    # DeepSeek, api-docs.deepseek.com/quick_start/pricing, peak-hour rates (off-peak is half). Old
    # names are billed at the Flash price.
    "deepseek-flash": {"input": 0.30, "output": 1.20, "cache_read": 0.006},
    "deepseek-v4.1-flash": {"input": 0.30, "output": 1.20, "cache_read": 0.006},
    "deepseek-v4-flash": {"input": 0.30, "output": 1.20, "cache_read": 0.006},
    "deepseek-v4-pro": {"input": 1.32, "output": 3.96, "cache_read": 0.044},
    # Z.ai GLM, docs.z.ai/guides/overview/pricing (checked 2026-12-08, USD).
    "glm-5.4": {"input": 1.40, "output": 4.40, "cache_read": 0.26},
    "glm-5.3-flashx": {"input": 0.37, "output": 1.25, "cache_read": 0.075},
    "glm-5.3-flash": {"input": 0.15, "output": 0.50, "cache_read": 0.03},
    "glm-5.3": {"input": 1.40, "output": 4.40, "cache_read": 0.26},
    "glm-5.2": {"input": 1.40, "output": 4.40, "cache_read": 0.26},
    "glm-5.1": {"input": 1.40, "output": 4.40, "cache_read": 0.26},
    "glm-5": {"input": 1.00, "output": 3.20, "cache_read": 0.20},
    "glm-4.7-flashx": {"input": 0.07, "output": 0.40, "cache_read": 0.01},
    "glm-4.7-flash": {"input": 0.00, "output": 0.00, "cache_read": 0.00},
    "glm-4.7": {"input": 0.60, "output": 2.20, "cache_read": 0.11},
    "glm-4.6v-flashx": {"input": 0.04, "output": 0.40, "cache_read": 0.004},
    "glm-4.6v-flash": {"input": 0.00, "output": 0.00, "cache_read": 0.00},
    "glm-4.6v": {"input": 0.30, "output": 0.90, "cache_read": 0.05},
    "glm-4.6": {"input": 0.60, "output": 2.20, "cache_read": 0.11},
    "glm-4.5v": {"input": 0.60, "output": 1.80, "cache_read": 0.11},
    "glm-4.5-airx": {"input": 1.10, "output": 4.50, "cache_read": 0.22},
    "glm-4.5-air": {"input": 0.20, "output": 1.10, "cache_read": 0.03},
    "glm-4.5-x": {"input": 2.20, "output": 8.90, "cache_read": 0.45},
    "glm-4.5-flash": {"input": 0.00, "output": 0.00, "cache_read": 0.00},
    "glm-4.5": {"input": 0.60, "output": 2.20, "cache_read": 0.11},
    # MiniMax, platform.minimax.io/docs/guides/pricing-paygo (checked 2026-12-08). M3 is the
    # standard rate for prompts up to 512K.
    "minimax-m4": {"input": 0.80, "output": 3.10, "cache_read": 0.05},
    "minimax-m3.1-flash": {"input": 0.15, "output": 0.60, "cache_read": 0.015},
    "minimax-m3": {"input": 0.30, "output": 1.20, "cache_read": 0.06},
    # Alibaba Qwen, alibabacloud.com/help/en/model-studio/model-pricing, international (Singapore)
    # USD, lowest prompt-size tier.
    "qwen4-max": {"input": 1.50, "output": 4.50},
    "qwen3.8-max": {"input": 2.00, "output": 6.00},
    "qwen3.7-max": {"input": 2.50, "output": 7.50},
    "qwen-max": {"input": 1.60, "output": 6.40},
    "qwen3.8-flash": {"input": 0.15, "output": 0.47},
    "qwen3.7-flash": {"input": 0.03, "output": 0.13},
    "qwen3.6-flash": {"input": 0.25, "output": 1.50},
    "qwen3.5-flash": {"input": 0.10, "output": 0.40},
    "qwen-flash": {"input": 0.05, "output": 0.40},
    # Anthropic. Source: platform.claude.com/docs/en/about-claude/pricing.
    # cache_write is the 5-minute rate. Haiku 5.5 is tiered by prompt size; the <=100k rate is used.
    "claude-fable-5-2": {"input": 8.00, "output": 40.00, "cache_read": 0.20, "cache_write": 10.00},
    "claude-fable-5-1": {"input": 10.00, "output": 50.00, "cache_read": 0.25, "cache_write": 12.50},
    "claude-fable-5": {"input": 10.00, "output": 50.00, "cache_read": 1.00, "cache_write": 12.50},
    "claude-mythos-5-2": {"input": 8.00, "output": 40.00, "cache_read": 0.20, "cache_write": 10.00},
    "claude-mythos-5-1": {
        "input": 10.00,
        "output": 50.00,
        "cache_read": 0.25,
        "cache_write": 12.50,
    },
    "claude-mythos-5": {"input": 10.00, "output": 50.00, "cache_read": 1.00, "cache_write": 12.50},
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00},
    "claude-opus-5": {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-8": {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-7": {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-6": {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-5": {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-1": {"input": 15.00, "output": 75.00, "cache_read": 1.50, "cache_write": 18.75},
    "claude-opus-4": {"input": 15.00, "output": 75.00, "cache_read": 1.50, "cache_write": 18.75},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.10, "cache_write": 2.50},
    "claude-sonnet-5": {"input": 2.00, "output": 10.00, "cache_read": 0.20, "cache_write": 2.50},
    "claude-sonnet-4-6": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-sonnet-4-5": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-sonnet-4": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-sonnet-3-7": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125},
    "claude-haiku-4-5": {"input": 1.00, "output": 5.00, "cache_read": 0.10, "cache_write": 1.25},
    "claude-haiku-4-5-20251001": {
        "input": 1.00,
        "output": 5.00,
        "cache_read": 0.10,
        "cache_write": 1.25,
    },
    # Older Claude 3.x ids are not on the current pricing page; values below are historical.
    "claude-3-7-sonnet-20250219": {
        "input": 3.00,
        "output": 15.00,
        "cache_read": 0.30,
        "cache_write": 3.75,
    },
    "claude-3-5-sonnet-20241022": {
        "input": 3.00,
        "output": 15.00,
        "cache_read": 0.30,
        "cache_write": 3.75,
    },
    "claude-3-5-sonnet-20240620": {
        "input": 3.00,
        "output": 15.00,
        "cache_read": 0.30,
        "cache_write": 3.75,
    },
    "claude-3-5-haiku-20241022": {
        "input": 0.80,
        "output": 4.00,
        "cache_read": 0.08,
        "cache_write": 1.00,
    },
    "claude-3-opus-20240229": {
        "input": 15.00,
        "output": 75.00,
        "cache_read": 1.50,
        "cache_write": 18.75,
    },
    "claude-3-sonnet-20240229": {
        "input": 3.00,
        "output": 15.00,
        "cache_read": 0.30,
        "cache_write": 3.75,
    },
    "claude-3-haiku-20240307": {
        "input": 0.25,
        "output": 1.25,
        "cache_read": 0.03,
        "cache_write": 0.30,
    },
    "gpt-4o": {"input": 2.50, "output": 10.00, "cache_read": 1.25},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60, "cache_read": 0.075},
    "gpt-4o-2024-11-20": {"input": 2.50, "output": 10.00},
    "gpt-4-turbo": {"input": 10.00, "output": 30.00},
    "gpt-4": {"input": 30.00, "output": 60.00},
    "gpt-3.5-turbo": {"input": 0.50, "output": 1.50},
    "gpt-4.5-preview": {"input": 75.00, "output": 150.00},
    "o1": {"input": 15.00, "output": 60.00, "cache_read": 7.5},
    "o1-mini": {"input": 1.10, "output": 4.40, "cache_read": 0.55},
    "o1-preview": {"input": 15.00, "output": 60.00},
    "o3": {"input": 2.00, "output": 8.00, "cache_read": 0.5},
    "o3-mini": {"input": 1.10, "output": 4.40, "cache_read": 0.55},
    "o4-mini": {"input": 1.10, "output": 4.40},
    "gpt-5": {"input": 1.25, "output": 10.00, "cache_read": 0.125},
    "gpt-5.4": {"input": 2.50, "output": 15.00, "cache_read": 0.25},
    # OpenAI GPT-5 family. Source: developers.openai.com/api/docs/pricing, standard tier, short context.
    "gpt-5.6-sol": {"input": 5.00, "output": 30.00, "cache_read": 0.50},
    "gpt-5.6-terra": {"input": 2.00, "output": 12.00, "cache_read": 0.2},
    "gpt-5.6-luna": {"input": 0.20, "output": 1.20, "cache_read": 0.02},
    "gpt-5.5-pro": {"input": 30.00, "output": 180.00},
    "gpt-5.5": {"input": 5.00, "output": 30.00, "cache_read": 0.5},
    "gpt-5.4-pro": {"input": 30.00, "output": 180.00},
    "gpt-5.4-mini": {"input": 0.75, "output": 4.50, "cache_read": 0.075},
    "gpt-5.4-nano": {"input": 0.20, "output": 1.25, "cache_read": 0.02},
    "gpt-5.2-pro": {"input": 21.00, "output": 168.00},
    "gpt-5.2": {"input": 1.75, "output": 14.00, "cache_read": 0.175},
    "gpt-5.1": {"input": 1.25, "output": 10.00, "cache_read": 0.125},
    "gpt-5-pro": {"input": 15.00, "output": 120.00},
    "gpt-5-mini": {"input": 0.25, "output": 2.00, "cache_read": 0.025},
    "gpt-5-nano": {"input": 0.05, "output": 0.40, "cache_read": 0.005},
    "o3-pro": {"input": 20.00, "output": 80.00},
    "gpt-4.1": {"input": 2.00, "output": 8.00, "cache_read": 0.5},
    "gpt-4.1-mini": {"input": 0.40, "output": 1.60, "cache_read": 0.1},
    "gpt-4.1-nano": {"input": 0.10, "output": 0.40, "cache_read": 0.025},
    "openai-codex/gpt-5.4": {"input": 2.50, "output": 15.00},
    "openai-codex/gpt-4.1": {"input": 2.00, "output": 8.00},
    "gemini-2.0-flash": {"input": 0.10, "output": 0.40},
    "gemini-2.0-flash-lite": {"input": 0.075, "output": 0.30},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00, "cache_read": 0.125},
    "gemini-2.5-flash": {"input": 0.30, "output": 2.50, "cache_read": 0.03},
    "gemini-1.5-pro": {"input": 1.25, "output": 5.00},
    "gemini-1.5-flash": {"input": 0.075, "output": 0.30},
    "gemini-1.5-flash-8b": {"input": 0.0375, "output": 0.15},
    "gemini-1.0-pro": {"input": 0.50, "output": 1.50},
    # Meta Llama (via inference providers; approximate)
    "meta-llama/llama-3.3-70b-instruct": {"input": 0.59, "output": 0.79, "cache_read": 0.295},
    "meta-llama/llama-3.1-405b-instruct": {"input": 3.00, "output": 3.00},
    "meta-llama/llama-3.1-70b-instruct": {"input": 0.72, "output": 0.72},
    "meta-llama/llama-3.1-8b-instruct": {"input": 0.05, "output": 0.08, "cache_read": 0.025},
    "llama-3.3-70b": {"input": 0.59, "output": 0.79, "cache_read": 0.295},
    "llama-3.1-70b": {"input": 0.72, "output": 0.72},
    "llama-3.1-8b": {"input": 0.05, "output": 0.08, "cache_read": 0.025},
    "llama-2-70b": {"input": 0.70, "output": 0.90},
    "llama-2-13b": {"input": 0.20, "output": 0.20},
    "mistral-large-2411": {"input": 2.00, "output": 6.00},
    "mistral-8x7b-instruct": {"input": 0.70, "output": 0.70},
    "mistral-7b-instruct": {"input": 0.25, "output": 0.25},
    "mistral-nemo": {"input": 0.15, "output": 0.15},
    "command-r-plus": {"input": 3.00, "output": 15.00},
    "command-r": {"input": 0.50, "output": 1.50},
    "command-r-plus-08-2024": {"input": 2.50, "output": 10.00},
    "command-r-08-2024": {"input": 0.15, "output": 0.60},
    "command": {"input": 1.00, "output": 2.00},
    "command-light": {"input": 0.30, "output": 0.60},
    "deepseek-chat": {"input": 0.28, "output": 0.42, "cache_read": 0.028},
    "deepseek-reasoner": {"input": 0.28, "output": 0.42, "cache_read": 0.028},
    "deepseek-coder": {"input": 0.28, "output": 0.42, "cache_read": 0.028},
    "groq/llama-3.3-70b-versatile": {"input": 0.59, "output": 0.79},
    "groq/llama-3.1-70b-versatile": {"input": 0.59, "output": 0.79},
    "groq/llama-3.1-8b-instant": {"input": 0.05, "output": 0.08},
    "groq/mixtral-8x7b-32768": {"input": 0.24, "output": 0.24},
    "groq/gemma2-9b-it": {"input": 0.20, "output": 0.20},
    "together/llama-3.1-405b-instruct": {"input": 3.50, "output": 3.50},
    "together/llama-3.1-70b-instruct": {"input": 0.88, "output": 0.88},
    "together/mixtral-8x7b-instruct": {"input": 0.60, "output": 0.60},
    "anthropic.claude-3-5-sonnet-20241022-v2:0": {
        "input": 3.00,
        "output": 15.00,
        "cache_read": 0.30,
        "cache_write": 3.75,
    },
    "anthropic.claude-3-5-haiku-20241022-v1:0": {
        "input": 0.80,
        "output": 4.00,
        "cache_read": 0.08,
        "cache_write": 1.00,
    },
    "anthropic.claude-3-opus-20240229-v1:0": {
        "input": 15.00,
        "output": 75.00,
        "cache_read": 1.50,
        "cache_write": 18.75,
    },
    "amazon.titan-text-express-v1": {"input": 0.20, "output": 0.60},
    "amazon.nova-pro-v1:0": {"input": 0.80, "output": 3.20},
    "amazon.nova-lite-v1:0": {"input": 0.06, "output": 0.24},
    "amazon.nova-micro-v1:0": {"input": 0.035, "output": 0.14},
    "meta.llama3-70b-instruct-v1:0": {"input": 0.99, "output": 0.99},
    "meta.llama3-8b-instruct-v1:0": {"input": 0.30, "output": 0.60},
    "mistral.mistral-large-2402-v1:0": {"input": 4.00, "output": 12.00},
    "mistral.mixtral-8x7b-instruct-v0:1": {"input": 0.45, "output": 0.70},
    "azure/gpt-4o": {"input": 2.50, "output": 10.00},
    "azure/gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "azure/gpt-4-turbo": {"input": 10.00, "output": 30.00},
    # Ollama (local — $0 cost, captured for latency/quality tracking)
    "ollama/llama3": {"input": 0.0, "output": 0.0},
    "ollama/llama3.1": {"input": 0.0, "output": 0.0},
    "ollama/mistral": {"input": 0.0, "output": 0.0},
    "ollama/mixtral": {"input": 0.0, "output": 0.0},
    "ollama/codellama": {"input": 0.0, "output": 0.0},
    "ollama/phi3": {"input": 0.0, "output": 0.0},
    "ollama/gemma2": {"input": 0.0, "output": 0.0},
}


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

_pattern_cache: list[tuple[str, re.Pattern[str]]] | None = None


def _patterns() -> list[tuple[str, re.Pattern[str]]]:
    global _pattern_cache
    if _pattern_cache is None or len(_pattern_cache) != len(MODEL_PRICES):
        _pattern_cache = [
            (key, re.compile(_BOUNDARY_BEFORE + re.escape(key.lower()) + _BOUNDARY_AFTER))
            for key in sorted(MODEL_PRICES, key=len, reverse=True)
        ]
    return _pattern_cache


def _fuzzy_lookup(model: str) -> dict[str, float] | None:
    if "/" in model:
        short = model.split("/")[-1]
        if short in MODEL_PRICES:
            return MODEL_PRICES[short]

    lower = model.lower()
    for key, pattern in _patterns():
        match = pattern.search(lower)
        if not match:
            continue
        remainder = lower[match.end() :].lstrip("-:@/_")
        first_word = re.split(r"[-:@/_.0-9]", remainder, maxsplit=1)[0]
        if first_word in _TIER_WORDS:
            continue
        return MODEL_PRICES[key]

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
