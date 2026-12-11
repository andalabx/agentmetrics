# What the measures mean, in the units the API uses. Matches docs/alerts.md.

GLOSSARY: dict[str, dict[str, str]] = {
    "error_rate": {
        "meaning": "The share of runs in the window that failed.",
        "unit": "A fraction from 0 to 1. 0.1 is 10% of runs.",
        "notes": "Needs at least 5 runs in the window before an alert can fire on it.",
    },
    "success_rate": {
        "meaning": "The share of runs that succeeded.",
        "unit": "A percentage from 0 to 100 in agent summaries.",
        "notes": "Runs, not steps. A run is one whole agent execution.",
    },
    "latency_p95": {
        "meaning": "The run time that 95 out of 100 runs finished within.",
        "unit": "Milliseconds.",
        "notes": "Also called duration_ms in alert rules. Needs at least 5 runs in the window.",
    },
    "duration_ms": {
        "meaning": "How long a run took, or in an alert rule the 95th percentile of run time.",
        "unit": "Milliseconds.",
        "notes": "30000 is 30 seconds.",
    },
    "cost_usd": {
        "meaning": "What runs cost, worked out from the model and its token counts.",
        "unit": "US dollars.",
        "notes": "A cost of 0 with price_status free or unpriced does not mean cheap.",
    },
    "run_count": {
        "meaning": "How many runs started in the window.",
        "unit": "A count.",
        "notes": "Runs, not steps or tool calls.",
    },
    "loop_count": {
        "meaning": "How often the same tool was called 3 times in a row inside one run, added up over the window.",
        "unit": "A count.",
        "notes": "A sign the agent is stuck.",
    },
    "secrets_blocked_count": {
        "meaning": "How many secrets the client removed from run text before sending it.",
        "unit": "A count.",
        "notes": "On in strict and moderate redaction, off in debug.",
    },
    "mttr_ms": {
        "meaning": "Mean time to recover: how long an agent usually takes to succeed again after a failure.",
        "unit": "Milliseconds.",
        "notes": "0 means there was no failure to recover from.",
    },
    "price_status": {
        "meaning": "Whether a cost can be trusted: priced, free (the model costs nothing) or unpriced (no price known).",
        "unit": "One of priced, free, unpriced.",
        "notes": "Unpriced runs add nothing to spend.",
    },
    "price_basis": {
        "meaning": "How far a run's cost can be trusted: verified (the price comes from the vendor's own page) or estimate (one reseller, an unverified or an old hand-kept price).",
        "unit": "One of verified, estimate; empty when the run is unpriced or free.",
        "notes": "Quote an estimate as approximate.",
    },
    "cache_read_tokens": {
        "meaning": "Input tokens read from the model provider's prompt cache, billed at a lower price.",
        "unit": "Tokens.",
        "notes": "Zero with cache figures reported means the cache is not being used.",
    },
    "health_score": {
        "meaning": "The fleet health score: success, cost, alerts and latency combined.",
        "unit": "A number from 0 to 100.",
        "notes": "The breakdown says which part is weakest.",
    },
}
