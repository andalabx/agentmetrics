# agentmetrics-shared

[![PyPI](https://img.shields.io/pypi/v/agentmetrics-shared?color=6366f1&label=pypi&logo=python&logoColor=white)](https://pypi.org/project/agentmetrics-shared)
[![License: MIT](https://img.shields.io/badge/license-MIT-6366f1)](https://github.com/andalabx/agentmetrics/blob/main/LICENSE)

Shared code for the AgentMetrics Python packages: the event schema, model pricing and secret redaction. It has no dependencies and runs on Python 3.9 and newer.

You do not need to install it yourself. [`agentmetrics`](https://pypi.org/project/agentmetrics/) (the SDK) and [`agentmetrics-server`](https://pypi.org/project/agentmetrics-server/) depend on it.

---

## What's included

| Module | Purpose |
|---|---|
| `events` | The event classes AgentMetrics sends and stores: `AgentEndEvent`, `ToolEndEvent`, `LlmOutputEvent`, `SessionStartEvent`, `SessionMetricsEvent` and `AuditEvent` |
| `pricing` | Cost of a model call from its token counts, with a built-in table of about 175 models from Anthropic, OpenAI, Google, xAI, Mistral, Cohere, DeepSeek, Z.ai, MiniMax, Alibaba and others |
| `redact` | Secret and PII scrubbing for events, with configurable redaction modes |

## Pricing

```python
from agentmetrics_shared import estimate_cost

estimate_cost("claude-opus-5", input_tokens=12_000, output_tokens=800)  # USD, or None if the model is unknown
```

Prices are in US dollars per million tokens and come from each vendor's own pricing page. The table says which page and when it was checked, and `PRICE_TABLE_UPDATED` in `agentmetrics_shared.pricing` holds the date of the last full check. A model the table does not know returns `None` instead of a guess (if LiteLLM is installed it is asked next). A variant with a different price (a `-mini`, `-image` or `-codex` model that is not listed) is also unpriced rather than charged at its parent's rate.

**This table is frozen.** AgentMetrics no longer uses it: the SDKs send token counts and the server prices runs from the [ModelPrices](https://modelprices.andalabx.com) list, which it keeps current. The table stays for code that calls `estimate_cost()` directly, is not updated any more (last checked 2026-12-08) and may be removed in a future major version. For current prices use ModelPrices.

Prices change, and a few are time-limited. Register your own with `agentmetrics_shared.pricing.register_prices()` or pass `cost_overrides` to `estimate_cost()`; both take priority over the built-in table.

---

## License

[MIT](https://github.com/andalabx/agentmetrics/blob/main/LICENSE)
