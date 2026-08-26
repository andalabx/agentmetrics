import { useEffect, useMemo, useRef, useState } from "react";
import { getAlertHistory, getAlertRules } from "../api/alerts";
import { openActivityStream } from "../api/stream";

const FALLBACK_RULES = [
  { id: "preview-1", name: "High error rate", metric: "error_rate", operator: ">", threshold: "10%", window_minutes: 60, enabled: true },
  { id: "preview-2", name: "Run cost spike", metric: "cost_usd", operator: ">", threshold: "$15", window_minutes: 60, enabled: true },
  { id: "preview-3", name: "Latency p95", metric: "duration_ms", operator: ">", threshold: "3000ms", window_minutes: 30, enabled: false },
];

function sortRules(rules) {
  return [...rules].sort((a, b) => new Date(a.created_at || 0) - new Date(b.created_at || 0));
}

function applyRuleUpdate(currentRules, event) {
  if (!event || event.type !== "alert_rule_update") return currentRules;
  const data = event.data || {};
  const action = data.action;
  const rule = data.rule;
  const ruleId = data.rule_id || rule?.id;
  if (!ruleId) return currentRules;

  if (action === "deleted") {
    return currentRules.filter((item) => item.id !== ruleId);
  }

  if (!rule) return currentRules;
  const filtered = currentRules.filter((item) => item.id !== rule.id);
  return sortRules([...filtered, rule]);
}

function applyAlertEvent(currentHistory, event) {
  if (!event || event.type !== "alert_event") return currentHistory;
  const data = event.data || {};
  const id = data.id || event.id;
  const next = {
    id,
    rule_id: data.rule_id,
    rule_name: data.rule_name,
    metric: data.metric,
    operator: data.operator,
    threshold: data.threshold,
    value: data.value,
    agent_id: data.agent_id,
    window_minutes: data.window_minutes,
    notified: data.notified,
    fired_at: data.fired_at || new Date(event.ts || Date.now()).toISOString(),
  };
  const filtered = currentHistory.filter((item) => (item.id || `${item.rule_id}-${item.fired_at}`) !== id);
  return [next, ...filtered].slice(0, 100);
}

export function useLiveAlertsData() {
  const [loading, setLoading] = useState(true);
  const [rules, setRules] = useState([]);
  const [history, setHistory] = useState([]);
  const [rulesFailed, setRulesFailed] = useState(false);
  const [connection, setConnection] = useState("reconnecting");
  const seenEventKeysRef = useRef(new Set());

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      const [rulesRes, historyRes] = await Promise.allSettled([getAlertRules(), getAlertHistory()]);
      if (cancelled) return;

      if (rulesRes.status === "fulfilled") {
        const nextRules = rulesRes.value.data?.rules ?? rulesRes.value.data ?? [];
        setRules(Array.isArray(nextRules) ? sortRules(nextRules) : []);
        setRulesFailed(false);
      } else {
        setRules([]);
        setRulesFailed(true);
      }

      if (historyRes.status === "fulfilled") {
        const nextHistory = historyRes.value.data ?? [];
        setHistory(Array.isArray(nextHistory) ? nextHistory : []);
      } else {
        setHistory([]);
      }

      setLoading(false);
    }

    load();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const stream = openActivityStream(
      (event) => {
        if (!["alert_event", "alert_rule_update"].includes(event?.type)) return;
        const eventKey = event.id || `${event.type}-${event.ts}-${JSON.stringify(event.data || {})}`;
        if (seenEventKeysRef.current.has(eventKey)) return;
        seenEventKeysRef.current.add(eventKey);
        if (seenEventKeysRef.current.size > 1000) {
          seenEventKeysRef.current = new Set(Array.from(seenEventKeysRef.current).slice(-300));
        }
        if (event.type === "alert_rule_update") {
          setRules((prev) => applyRuleUpdate(prev, event));
          setRulesFailed(false);
        }
        if (event.type === "alert_event") {
          setHistory((prev) => applyAlertEvent(prev, event));
        }
      },
      () => {},
      (status) => setConnection(status)
    );

    return () => stream.cleanup();
  }, []);

  const displayedRules = useMemo(() => (rulesFailed ? FALLBACK_RULES : rules), [rules, rulesFailed]);

  return {
    loading,
    rules,
    history,
    rulesFailed,
    displayedRules,
    connection,
  };
}
