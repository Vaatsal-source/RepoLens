import { getToken } from "../lib/session";

const rawUrl = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8001";
export const API_BASE_URL = rawUrl.replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(message, status, retryAfter) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter ?? null;
  }
}

async function request(path, { method = "GET", body, auth = true, signal } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (auth) {
    const token = getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, { method, headers, signal, body: body ? JSON.stringify(body) : undefined });
  } catch {
    throw new ApiError("Can't reach the server. Check that the backend is running, then try again.", 0);
  }
  if (response.status === 204) return null;
  let data = null;
  try {
    data = await response.json();
  } catch {
    /* non-JSON error body */
  }
  if (!response.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : Array.isArray(data?.detail) ? "Please check the fields and try again." : "Something went wrong. Please try again.";
    throw new ApiError(detail, response.status, Number(response.headers.get("Retry-After")) || null);
  }
  return data;
}

export const signup = (email, password, displayName) =>
  request("/api/auth/signup", { method: "POST", auth: false, body: { email, password, display_name: displayName } });
export const login = (email, password) => request("/api/auth/login", { method: "POST", auth: false, body: { email, password } });
export const getMe = () => request("/api/me");

export const listRepos = () => request("/api/repos");
export const deleteRepo = (id) => request(`/api/repos/${encodeURIComponent(id)}`, { method: "DELETE" });
export const enqueueIngest = (repositoryUrl, repositoryId) =>
  request("/api/ingest", { method: "POST", body: { repository_url: repositoryUrl.trim(), repository_id: repositoryId.trim() } });
export const getJob = (jobId) => request(`/api/ingest/jobs/${jobId}`);

/**
 * Streams an answer as newline-delimited JSON events:
 * status | notice | sources | token | error | done
 */
export async function streamAnswer(query, repositoryId, onEvent, signal) {
  const token = getToken();
  let response;
  try {
    response = await fetch(`${API_BASE_URL}/api/search/stream`, {
      method: "POST",
      signal,
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ query: query.trim(), repository_id: repositoryId }),
    });
  } catch (err) {
    if (err.name === "AbortError") return;
    throw new ApiError("Can't reach the server. Check that the backend is running, then try again.", 0);
  }
  if (!response.ok) {
    let detail = "Something went wrong. Please try again.";
    try { detail = (await response.json()).detail || detail; } catch { /* keep default */ }
    throw new ApiError(typeof detail === "string" ? detail : "Please check your question and try again.", response.status, Number(response.headers.get("Retry-After")) || null);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let newline;
    while ((newline = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (line) {
        try { onEvent(JSON.parse(line)); } catch { /* ignore a malformed line */ }
      }
    }
  }
}

export async function checkBackendHealth() {
  try {
    const response = await fetch(`${API_BASE_URL}/api/health`);
    return response.ok;
  } catch {
    return false;
  }
}
