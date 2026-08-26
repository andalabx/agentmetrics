import { useEffect, useMemo, useRef, useState } from "react";
import { getAgents, getAgentNames, getDailyCost, getMonthlyStats, getRecentRuns } from "../api/agents";
import { openActivityStream } from "../api/stream";
import { applyDashboardUpdate } from "./useLiveDashboardData";

const RECENT_RUN_LIMIT = 300;
const DAILY_WINDOW_DAYS = 7;

function toNumber(value) {
  const num = Number(value || 0);
  return Number.isFinite(num) ? num : 0;
}

function normalizeMonthly(payload) {
  if (!payload) return null;
  return {
    ...payload,
    all_time: payload.all_time ?? payload.alltime ?? { event_count: 0, total_cost_usd: 0 },
    this_month: payload.this_month ?? { event_count: 0, total_cost_usd: 0 },
    history: Array.isArray(payload.history) ? payload.history : [],
  };
}

function isSameUtcMonth(a, b) {
  return a.getUTCFullYear() === b.getUTCFullYear() && a.getUTCMonth() === b.getUTCMonth();
}

function sortDaily(rows) {
  return [...rows].sort((a, b) => String(a.date).localeCompare(String(b.date)));
}

function applyDailyCostUpdate(currentRows, event) {
  if (!event || event.type !== "dashboard_update") return currentRows;
  const data = event.data || {};
  const ts = new Date(data.last_seen || event.ts || Date.now());
  if (Number.isNaN(ts.getTime())) return currentRows;
  const date = ts.toISOString().slice(0, 10);
  const costUsd = toNumber(data.cost_usd);

  let found = false;
  const updated = currentRows.map((row) => {
    if (row.date !== date) return row;
    found = true;
    return {
      ...row,
      cost_usd: Number((toNumber(row.cost_usd) + costUsd).toFixed(6)),
      runs: toNumber(row.runs) + 1,
    };
  });

  const next = found
    ? updated
    : [...updated, { date, cost_usd: Number(costUsd.toFixed(6)), runs: 1 }];

  const cutoff = new Date();
  cutoff.setUTCDate(cutoff.getUTCDate() - (DAILY_WINDOW_DAYS - 1));
  const cutoffKey = cutoff.toISOString().slice(0, 10);
  return sortDaily(next).filter((row) => String(row.date) >= cutoffKey);
}

function applyMonthlyUpdate(current, event) {
  if (!current || !event || event.type !== "dashboard_update") return current;

  const data = event.data || {};
  const ts = new Date(data.last_seen || event.ts || Date.now());
  if (Number.isNaN(ts.getTime())) return current;

  const costUsd = toNumber(data.cost_usd);
  const eventMonth = ts.toISOString().slice(0, 7);
  const now = new Date();
  const currentMonth = now.toISOString().slice(0, 7);

  const allTime = {
    ...(current.all_time ?? { event_count: 0, total_cost_usd: 0 }),
    event_count: toNumber(current.all_time?.event_count) + 1,
    total_cost_usd: Number((toNumber(current.all_time?.total_cost_usd) + costUsd).toFixed(6)),
  };

  const thisMonth = isSameUtcMonth(ts, now)
    ? {
        ...(current.this_month ?? { event_count: 0, total_cost_usd: 0 }),
        event_count: toNumber(current.this_month?.event_count) + 1,
        total_cost_usd: Number((toNumber(current.this_month?.total_cost_usd) + costUsd).toFixed(6)),
      }
    : current.this_month;

  const historyMap = new Map((current.history ?? []).map((row) => [row.month, { ...row }]));
  const existing = historyMap.get(eventMonth) || { month: eventMonth, event_count: 0, total_cost_usd: 0 };
  historyMap.set(eventMonth, {
    ...existing,
    event_count: toNumber(existing.event_count) + 1,
    total_cost_usd: Number((toNumber(existing.total_cost_usd) + costUsd).toFixed(6)),
  });
  const history = [...historyMap.values()].sort((a, b) => String(a.month).localeCompare(String(b.month)));

  return {
    ...current,
    this_month: thisMonth,
    all_time: allTime,
    alltime: allTime,
    history: history.filter((row) => row.month <= currentMonth).slice(-6),
  };
}

function eventToRun(event) {
  if (!event || event.type !== "dashboard_update") return null;
  const data = event.data || {};
  return {
    trace_id: data.trace_id || event.id || `${event.agent_id || data.agent_id}-${event.ts}`,
    status: data.status || "success",
    cost_usd: Number(toNumber(data.cost_usd).toFixed(6)),
    duration_ms: data.duration_ms ?? null,
    error_message: data.error_message ?? null,
    timestamp: data.last_seen || new Date(event.ts || Date.now()).toISOString(),
    model: data.model || null,
    input_tokens: data.input_tokens ?? null,
    output_tokens: data.output_tokens ?? null,
  };
}

function applyRunUpdate(currentRuns, event) {
  const nextRun = eventToRun(event);
  if (!nextRun) return currentRuns;
  const key = `${nextRun.trace_id}-${nextRun.timestamp}`;
  const filtered = currentRuns.filter((run) => `${run.trace_id}-${run.timestamp}` !== key);
  return [nextRun, ...filtered].slice(0, RECENT_RUN_LIMIT);
}

export function useLiveCostData() {
  const [loading, setLoading] = useState(true);
  const [agents, setAgents] = useState([]);
  const [namesMap, setNamesMap] = useState({});
  const [monthly, setMonthly] = useState(null);
  const [dailyCost, setDailyCost] = useState([]);
  const [runs, setRuns] = useState([]);
  const [connection, setConnection] = useState("reconnecting");
  const seenEventKeysRef = useRef(new Set());

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      try {
        const [agentsRes, namesRes, monthlyRes, dailyRes, recentRunsRes] = await Promise.allSettled([
          getAgents(),
          getAgentNames(),
          getMonthlyStats(),
          getDailyCost(DAILY_WINDOW_DAYS),
          getRecentRuns({ limit: RECENT_RUN_LIMIT }),
        ]);

        if (cancelled) return;
        setAgents(agentsRes.status === "fulfilled" ? (agentsRes.value.data?.agents ?? agentsRes.value.data ?? []) : []);
        setNamesMap(namesRes.status === "fulfilled" ? (namesRes.value.data ?? {}) : {});
        setMonthly(monthlyRes.status === "fulfilled" ? normalizeMonthly(monthlyRes.value.data) : null);
        setDailyCost(dailyRes.status === "fulfilled" ? sortDaily(dailyRes.value.data ?? []) : []);
        setRuns(recentRunsRes.status === "fulfilled" ? (recentRunsRes.value.data?.runs ?? recentRunsRes.value.data ?? []) : []);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const stream = openActivityStream(
      (event) => {
        if (event?.type !== "dashboard_update") return;
        const eventKey = event.id || event.data?.trace_id || `${event.agent_id}-${event.ts}`;
        if (seenEventKeysRef.current.has(eventKey)) return;
        seenEventKeysRef.current.add(eventKey);
        if (seenEventKeysRef.current.size > 1000) {
          seenEventKeysRef.current = new Set(Array.from(seenEventKeysRef.current).slice(-300));
        }
        setAgents((prev) => applyDashboardUpdate(prev, event));
        setMonthly((prev) => applyMonthlyUpdate(prev, event));
        setDailyCost((prev) => applyDailyCostUpdate(prev, event));
        setRuns((prev) => applyRunUpdate(prev, event));
      },
      () => {},
      (status) => setConnection(status)
    );

    return () => stream.cleanup();
  }, []);

  const totals = useMemo(() => {
    const totalSpend = Number(monthly?.all_time?.total_cost_usd ?? monthly?.alltime?.total_cost_usd ?? agents.reduce((sum, agent) => sum + Number(agent.total_cost || 0), 0));
    const monthSpend = Number(monthly?.this_month?.total_cost_usd ?? 0);
    const totalRuns = agents.reduce((sum, agent) => sum + Number(agent.total_calls || 0), 0);
    const avgPerRun = totalRuns ? totalSpend / totalRuns : 0;
    const topAgent = [...agents].sort((a, b) => Number(b.total_cost || 0) - Number(a.total_cost || 0))[0] || null;
    return { totalSpend, monthSpend, totalRuns, avgPerRun, topAgent };
  }, [agents, monthly]);

  return {
    loading,
    agents,
    namesMap,
    monthly,
    dailyCost,
    runs,
    totals,
    connection,
  };
}
