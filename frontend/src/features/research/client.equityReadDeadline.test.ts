import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpClient } from "./client";

/**
 * The per-bar equity read's own deadline (ADR 0808): it waits its turn
 * behind other reads and can be tens of megabytes, so it gets 60 seconds
 * where the other research reads get 10. Fetch is a stub; nothing leaves
 * the process.
 */

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

type Outcome = { state: "pending" | "fulfilled" | "rejected"; error?: unknown };

function track(promise: Promise<unknown>): Outcome {
  const outcome: Outcome = { state: "pending" };
  promise.then(
    () => {
      outcome.state = "fulfilled";
    },
    (error: unknown) => {
      outcome.state = "rejected";
      outcome.error = error;
    },
  );
  return outcome;
}

function stubFetch(response: () => Promise<Response>): { signals: AbortSignal[] } {
  const signals: AbortSignal[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((_url: string, init?: RequestInit) => {
      if (init?.signal) signals.push(init.signal);
      return response();
    }),
  );
  return { signals };
}

describe("Per-bar equity read deadline", () => {
  it("waits 60 seconds for a response, then gives up and aborts the request", async () => {
    vi.useFakeTimers();
    const { signals } = stubFetch(() => new Promise<Response>(() => {}));
    const outcome = track(createHttpClient().getTimedEquity!("job-a"));

    await vi.advanceTimersByTimeAsync(59_999);
    expect(outcome.state).toBe("pending");
    expect(signals[0].aborted).toBe(false);

    await vi.advanceTimersByTimeAsync(1);
    expect(outcome.state).toBe("rejected");
    expect((outcome.error as Error).message).toBe("read timed out after 60000ms");
    expect(signals[0].aborted).toBe(true);
  });

  it("holds the same deadline over a body that never finishes", async () => {
    vi.useFakeTimers();
    stubFetch(async () => ({ ok: true, status: 200, json: () => new Promise<unknown>(() => {}) }) as Response);
    const outcome = track(createHttpClient().getTimedEquity!("job-a"));

    await vi.advanceTimersByTimeAsync(59_999);
    expect(outcome.state).toBe("pending");
    await vi.advanceTimersByTimeAsync(1);
    expect((outcome.error as Error).message).toBe("read timed out after 60000ms");
  });

  it("aborts the request when the caller drops the read, and leaves no deadline running once a read settles", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "fetch",
      vi.fn(
        (_url: string, init?: RequestInit) =>
          new Promise<Response>((_, reject) => {
            init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
          }),
      ),
    );
    const caller = new AbortController();
    const dropped = track(createHttpClient().getTimedEquity!("job-a", caller.signal));
    await vi.advanceTimersByTimeAsync(0);
    expect(vi.getTimerCount()).toBe(1);
    caller.abort();
    await vi.advanceTimersByTimeAsync(0);
    expect(dropped.state).toBe("rejected");
    expect((dropped.error as Error).name).toBe("AbortError");
    expect(vi.getTimerCount()).toBe(0);

    stubFetch(async () => ({ ok: false, status: 404, json: async () => ({ code: "equity_unavailable" }) }) as Response);
    await expect(createHttpClient().getTimedEquity!("job-a")).resolves.toEqual({ status: "unavailable" });
    expect(vi.getTimerCount()).toBe(0);
  });
});
