// api.js - all calls from the frontend to the agent API live here.
// API base URL: defaults to http://localhost:8000; override with VITE_API_URL when deploying.
// VITE_API_URL=/ means the page's own address: on Kubernetes one Ingress serves the page and routes
// /ask to the API (k8s/ingress.yaml). A trailing slash is dropped, so the paths below start with one.
const API_URL = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/+$/, "");

// Ask a question. Reuse the id from the last response to keep context.
export async function ask(question, sessionId) {
  const res = await fetch(`${API_URL}/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, session_id: sessionId }),
  });
  if (res.status === 429) throw await rateLimitError(res);
  if (!res.ok) throw new Error(`POST /ask failed: ${res.status}`);
  return res.json();
}

// 429: the API has a limit on questions (src/agent/agent/ratelimit.py). Its body says which limit
// and how long to wait: { detail: { limit, retry_after_s, message } }.
async function rateLimitError(res) {
  const body = await res.json().catch(() => ({}));
  const detail = body?.detail || {};
  const err = new Error(detail.message || "Too many questions right now. Please try again in a minute.");
  err.rateLimited = true;
  err.retryAfter = detail.retry_after_s ?? null;
  return err;
}

// Forget a conversation ("New chat").
export async function forgetSession(sessionId) {
  await fetch(`${API_URL}/sessions/${sessionId}`, { method: "DELETE" });
}
