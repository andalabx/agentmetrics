import client from "./client";

export const getRuns = (params = {}) => client.get("/runs", { params });

export const getRun = (traceId, agentId) =>
  client.get(`/runs/${encodeURIComponent(traceId)}`, { params: agentId ? { agent_id: agentId } : {} });
