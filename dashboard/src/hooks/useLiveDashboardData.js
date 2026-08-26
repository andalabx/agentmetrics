import { useCallback, useEffect, useRef, useState } from "react";
import { getAgents, getAgentNames, getMonthlyStats } from "../api/agents";
import { getFleetHealth } from "../api/fleet";
import { openActivityStream } from "../api/stream";

function normalizeAgents(payload) {
  return payload?.data?.agents ?? payload?.data ?? [];
}

function normalizeNames(payload) {
  return payload?.data ?? {};
}

function toNumber(value) {
  const num = Number(value || 0);
  return Number.isFinite(num) ? num : 0;
}

export function applyDashboardUpdate(currentAgents, event) {
  if (!event || event.type !== "dashboard_update") return currentAgents;

  const data = event.data || {};
  const agentId = event.agent_id || data.agent_id;
  if (!agentId) return currentAgents;

  const status = data.status;
  const costUsd = toNumber(data.cost_usd);
  const lastSeen = data.last_seen || new Date(event.ts || Date.now()).toISOString();

  let found = false;
  const updated = currentAgents.map((agent) => {
    if (agent.agent_id !== agentId) return agent;
    found = true;

    const totalCalls = toNumber(agent.total_calls) + 1;
    const successful = toNumber(agent.successful) + (status === "success" ? 1 : 0);
    const failed = toNumber(agent.failed) + (status === "failed" ? 1 : 0);
    const totalCost = toNumber(agent.total_cost) + costUsd;

    return {
      ...agent,
      total_calls: totalCalls,
      successful,
      failed,
      total_cost: Number(totalCost.toFixed(6)),
      avg_cost: Number((totalCalls > 0 ? totalCost / totalCalls : 0).toFixed(6)),
      success_rate: Number((totalCalls > 0 ? (successful / totalCalls) * 100 : 0).toFixed(1)),
      last_seen: lastSeen,
    };
  });

  if (found) return updated;

  const totalCalls = 1;
  const successful = status === "success" ? 1 : 0;
  const failed = status === "failed" ? 1 : 0;
  return [
    {
      agent_id: agentId,
      total_calls: totalCalls,
      successful,
      failed,
      total_cost: Number(costUsd.toFixed(6)),
      avg_cost: Number(costUsd.toFixed(6)),
      success_rate: Number(((successful / totalCalls) * 100).toFixed(1)),
      last_seen: lastSeen,
    },
    ...updated,
  ];
}

export function useLiveDashboardData({ includeMonthly = false, includeFleetHealth = false } = {}) {
  const [loading, setLoading] = useState(true);
  const [agents, setAgents] = useState([]);
  const [namesMap, setNamesMap] = useState({});
  const [monthly, setMonthly] = useState(null);
  const [fleetHealth, setFleetHealth] = useState(null);
  const [connection, setConnection] = useState("reconnecting");
  const refreshTimerRef = useRef(null);
  const seenEventKeysRef = useRef(new Set());

  const refreshDerived = useCallback(async () => {
    const tasks = [];
    if (includeMonthly) tasks.push(getMonthlyStats().then((res) => setMonthly(res.data)).catch(() => {}));
    if (includeFleetHealth) tasks.push(getFleetHealth().then((res) => setFleetHealth(res.data)).catch(() => {}));
    if (!tasks.length) return;
    await Promise.allSettled(tasks);
  }, [includeFleetHealth, includeMonthly]);

  const scheduleDerivedRefresh = useCallback(() => {
    if (!includeMonthly && !includeFleetHealth) return;
    clearTimeout(refreshTimerRef.current);
    refreshTimerRef.current = setTimeout(() => {
      refreshDerived();
    }, 750);
  }, [includeFleetHealth, includeMonthly, refreshDerived]);

  const loadInitial = useCallback(async () => {
    setLoading(true);
    try {
      const tasks = [getAgents(), getAgentNames()];
      if (includeMonthly) tasks.push(getMonthlyStats());
      if (includeFleetHealth) tasks.push(getFleetHealth());

      const results = await Promise.allSettled(tasks);
      const [agentsRes, namesRes, monthlyRes, fleetRes] = results;

      setAgents(agentsRes.status === "fulfilled" ? normalizeAgents(agentsRes.value) : []);
      setNamesMap(namesRes.status === "fulfilled" ? normalizeNames(namesRes.value) : {});
      if (includeMonthly) setMonthly(monthlyRes?.status === "fulfilled" ? monthlyRes.value.data : null);
      if (includeFleetHealth) {
        const fleetResult = includeMonthly ? fleetRes : monthlyRes;
        setFleetHealth(fleetResult?.status === "fulfilled" ? fleetResult.value.data : null);
      }
    } finally {
      setLoading(false);
    }
  }, [includeFleetHealth, includeMonthly]);

  useEffect(() => {
    loadInitial();
  }, [loadInitial]);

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
        scheduleDerivedRefresh();
      },
      () => {},
      (status) => setConnection(status)
    );

    return () => {
      clearTimeout(refreshTimerRef.current);
      stream.cleanup();
    };
  }, [scheduleDerivedRefresh]);

  return {
    loading,
    agents,
    namesMap,
    monthly,
    fleetHealth,
    connection,
    refresh: loadInitial,
  };
}
