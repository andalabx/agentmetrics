// How an alert rule's metric is named and printed, shared by the rules list and the alert detail.
export const METRIC_CONFIG = {
  error_rate: {
    label: "Error rate",
    fmt: (v) => `${(v * 100).toFixed(0)}%`,
    hint: "0–1, e.g. 0.1 = 10% of runs failing",
  },
  cost_usd: {
    label: "Cost per hour",
    fmt: (v) => `$${Number(v).toFixed(2)}`,
    hint: "USD within the window",
  },
  duration_ms: {
    label: "Latency p95",
    fmt: (v) => `${Number(v).toLocaleString()} ms`,
    hint: "milliseconds",
  },
  run_count: {
    label: "Run count",
    fmt: (v) => Number(v).toLocaleString(),
    hint: "runs within the window",
  },
  loop_count: {
    label: "Loops / retries",
    fmt: (v) => Number(v).toLocaleString(),
    hint: "iterations within the window",
  },
};

export const OP_SYMBOL = { gt: ">", gte: "≥", lt: "<", lte: "≤" };

export const fmtValue = (metric, value) =>
  value == null ? "—" : (METRIC_CONFIG[metric]?.fmt(value) ?? Number(value).toLocaleString());
