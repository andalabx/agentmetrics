import client from "./client";

export const getAgents = () => client.get("/agents");

export const getAgent = (agentId) => client.get(`/agents/${encodeURIComponent(agentId)}`);

export const getRecommendations = () => client.get("/recommendations");

export const getRecommendation = (id) => client.get(`/recommendations/${encodeURIComponent(id)}`);

export const getAgentRecommendations = (agentId) =>
  client.get("/recommendations", { params: { agent_id: agentId } });

export const updateRecommendation = (id, status, snoozeDays) =>
  client.patch(`/recommendations/${encodeURIComponent(id)}`, {
    status,
    ...(snoozeDays ? { snooze_days: snoozeDays } : {}),
  });

export const applyRecommendation = (id) =>
  client.post(`/recommendations/${encodeURIComponent(id)}/apply`);

export const getRecommendationSettings = () => client.get("/recommendations/settings");

export const updateRecommendationSettings = (notify) =>
  client.patch("/recommendations/settings", { notify });

export const deleteAgent = (agentId) => client.delete(`/agents/${encodeURIComponent(agentId)}`);

export const getAgentNames = () => client.get("/agents/names");

export const renameAgent = (agentId, name) =>
  client.put(`/agents/${encodeURIComponent(agentId)}/name`, { name });

export const getMonthlyStats = () => client.get("/stats/monthly");

export const getAgentRuns = (agentId, { limit = 50, offset = 0 } = {}) =>
  client.get(`/agents/${encodeURIComponent(agentId)}/runs`, { params: { limit, offset } });

export const getWeekComparison = () => client.get("/stats/week-comparison");

export const getAgentHourly = (agentId) =>
  client.get(`/agents/${encodeURIComponent(agentId)}/hourly`);

export const getDailyCost = (days = 30) => client.get("/stats/daily-cost", { params: { days } });
