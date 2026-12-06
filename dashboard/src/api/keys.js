import client from "./client";

export const listKeys = () => client.get("/keys");
export const createKey = (name, scope) => client.post("/keys", { name, scope });
export const revokeKey = (id) => client.delete(`/keys/${encodeURIComponent(id)}`);
