// Unit tests: the API client (src/api.js), the network replaced by a fake fetch.
import { afterEach, describe, expect, it, vi } from "vitest";
import { ask, forgetSession } from "../api.js";

afterEach(() => vi.unstubAllGlobals());

describe("ask", () => {
  it("posts the question and session id to /ask and returns the response", async () => {
    const fetch = vi.fn(() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ answer: "hi" }) }));
    vi.stubGlobal("fetch", fetch);
    expect(await ask("What is uv?", "s1")).toEqual({ answer: "hi" });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toMatch(/\/ask$/);
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ question: "What is uv?", session_id: "s1" });
  });

  it("throws on an HTTP error", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: false, status: 500 })));
    await expect(ask("q", null)).rejects.toThrow("POST /ask failed: 500");
  });

  it("turns a 429 into an error with the API's message and the seconds to wait", async () => {
    const detail = { error: "rate_limited", limit: "client", retry_after_s: 42, message: "Please try again in 42 seconds." };
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: false, status: 429, json: () => Promise.resolve({ detail }) })));
    const err = await ask("q", null).catch((e) => e);
    expect(err.message).toBe("Please try again in 42 seconds.");
    expect(err.rateLimited).toBe(true);
    expect(err.retryAfter).toBe(42);
  });

  it("still reports a 429 whose body cannot be read", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: false, status: 429, json: () => Promise.reject(new Error("not JSON")) })));
    const err = await ask("q", null).catch((e) => e);
    expect(err.rateLimited).toBe(true);
    expect(err.message).toMatch(/Too many questions/);
    expect(err.retryAfter).toBeNull();
  });
});

describe("forgetSession", () => {
  it("sends DELETE /sessions/{id}", async () => {
    const fetch = vi.fn(() => Promise.resolve({ ok: true }));
    vi.stubGlobal("fetch", fetch);
    await forgetSession("s1");
    const [url, init] = fetch.mock.calls[0];
    expect(url).toMatch(/\/sessions\/s1$/);
    expect(init.method).toBe("DELETE");
  });
});

describe("API base URL", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  async function urlCalledWith(base) {
    vi.resetModules();                     // api.js reads VITE_API_URL when it is loaded
    vi.stubEnv("VITE_API_URL", base);
    const fetch = vi.fn(() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) }));
    vi.stubGlobal("fetch", fetch);
    const api = await import("../api.js");
    await api.ask("q", null);
    return fetch.mock.calls[0][0];
  }

  it("is the page's own address with VITE_API_URL=/", async () => {
    expect(await urlCalledWith("/")).toBe("/ask");
  });

  it("is /api on the page's own address in the Kubernetes build (nginx forwards /api/ask)", async () => {
    expect(await urlCalledWith("/api")).toBe("/api/ask");
    expect(await urlCalledWith("/api/")).toBe("/api/ask");
  });

  it("drops a trailing slash", async () => {
    expect(await urlCalledWith("http://api.example:8000/")).toBe("http://api.example:8000/ask");
  });
});
