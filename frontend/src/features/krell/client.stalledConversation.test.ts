import { expect, it, vi } from "vitest";
import { createKrellClient } from "./client";

vi.mock("../../api/sessionReady", () => ({ whenSessionReady: async () => false }));

it.each(["headers", "body"])("releases a stalled conversation read at %s and leaves retry to the user", async (phase) => {
  vi.useFakeTimers();
  try {
    const request = vi.fn(async (_url: string, init: RequestInit) => {
      if (request.mock.calls.length > 1) return new Response(JSON.stringify({ ok: true, messages: [] }));
      const stalled = new Promise<never>((_, reject) => {
        init.signal?.addEventListener("abort", () => reject(new DOMException("Timed out", "AbortError")));
      });
      return phase === "headers" ? stalled : ({ ok: true, json: () => stalled } as unknown as Response);
    });
    vi.stubGlobal("fetch", request);
    const client = createKrellClient();
    const read = client.conversation();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(request.mock.calls[0][1].signal?.aborted).toBe(true);
    await expect(read).resolves.toMatchObject({ ok: false, code: "network_error" });
    expect(request).toHaveBeenCalledTimes(1);
    await expect(client.conversation()).resolves.toMatchObject({ ok: true });
    expect(request).toHaveBeenCalledTimes(2);
    expect(vi.getTimerCount()).toBe(0);
  } finally {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  }
});
