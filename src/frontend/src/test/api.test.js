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
