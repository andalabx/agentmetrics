import client from "./client";

export const getChannels = () => client.get("/channels");
export const createChannel = (data) => client.post("/channels", data);
export const updateChannel = (id, data) => client.patch(`/channels/${id}`, data);
export const deleteChannel = (id) => client.delete(`/channels/${id}`);
export const testChannel = (id) => client.post(`/channels/${id}/test`);
