// api.js - all calls from the frontend to the agent API live here.
// API base URL: defaults to http://localhost:8000; override with VITE_API_URL when deploying.
// VITE_API_URL=/api is the Kubernetes build: the page calls the address it was loaded from, and the nginx
// that serves it forwards /api/ask to the API (k8s/base/frontend-nginx.conf). VITE_API_URL=/ would be the
// page's own address without a prefix. A trailing slash is dropped, so the paths below start with one.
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

// Was the answer helpful? A comment only when it was not. The API logs it for the offline demand report
// (python -m training.demand); no model is called.
export async function sendFeedback(sessionId, helpful, comment = "") {
  const res = await fetch(`${API_URL}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, helpful, comment }),
  });
  if (!res.ok) throw new Error(`POST /feedback failed: ${res.status}`);
  return res.json();
}
