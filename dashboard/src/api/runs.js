import client from "./client";

export const getRuns = (params = {}) => client.get("/runs", { params });

// Download runs matching the filters. `format` is "csv" (a row per run) or "jsonl" (runs with steps).
export async function downloadRuns(params, format) {
  const res = await client.get("/runs/export", {
    params: { ...params, format },
    responseType: "blob",
  });
  const name =
    /filename="([^"]+)"/.exec(res.headers["content-disposition"] || "")?.[1] ??
    `agentmetrics-runs.${format}`;
  const url = URL.createObjectURL(res.data);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export const getRun = (traceId, agentId) =>
  client.get(`/runs/${encodeURIComponent(traceId)}`, {
    params: agentId ? { agent_id: agentId } : {},
  });
