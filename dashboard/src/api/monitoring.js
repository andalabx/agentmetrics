import client from "./client";

export const getMonitoring = () => client.get("/monitoring");

export const getAgentMonitoring = (agentId) =>
  client.get(`/agents/${encodeURIComponent(agentId)}/monitoring`);

export const updateAgentMonitoring = (agentId, data) =>
  client.patch(`/agents/${encodeURIComponent(agentId)}/monitoring`, data);
