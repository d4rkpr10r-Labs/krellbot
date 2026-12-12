/**
 * A read waits for the page's loopback session (`whenSessionReady`).
 *
 * A view opened by deep link mounts while the page is still redeeming its
 * one-time bootstrap token. Its reads wait for that start instead of going
 * out without a session. Once the page's start has ended, a read never
 * redeems a token or fetches the shell, and no wait outlasts its deadline.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { ensureLoopbackSession } from "../loopbackSession";
import { clearCsrf, getCsrf, redeemBootstrap } from "../session";
import { SESSION_WAIT_DEADLINE_MS, whenSessionReady } from "./sessionReady";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function deferredResponse(): { promise: Promise<Response>; resolve(value: Response): void } {
  let resolve: (value: Response) => void = () => {};
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

/** Lets every already-settled promise callback run. */
async function settle(): Promise<void> {
  for (let i = 0; i < 5; i += 1) await Promise.resolve();
}

/** Each request as "METHOD path", in the order sent. */
function sent(fetchMock: ReturnType<typeof vi.fn>): string[] {
  return fetchMock.mock.calls.map(([input, init]) => `${(init as RequestInit | undefined)?.method ?? "GET"} ${String(input)}`);
}

afterEach(() => {
  vi.useRealTimers();
  document.head.innerHTML = "";
  clearCsrf();
  vi.unstubAllGlobals();
});

describe("whenSessionReady", () => {
  it("answers at once, sending nothing, while the page holds a session", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ csrf_token: "csrf-held" })));
    await redeemBootstrap("tok-held");
    const fetchMock = vi.fn(async () => json({}));
    vi.stubGlobal("fetch", fetchMock);

    await expect(whenSessionReady()).resolves.toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(getCsrf()).toBe("csrf-held");
  });

  it("waits for the page's bootstrap still on its way, and sends nothing of its own", async () => {
    document.head.innerHTML = '<meta name="krellbot-bootstrap" content="tok-page">';
    const bootstrap = deferredResponse();
    const fetchMock = vi.fn(() => bootstrap.promise);
    vi.stubGlobal("fetch", fetchMock);

    // The page starts its session on the first render, as App does.
    const pageStart = ensureLoopbackSession();
    let answered: boolean | null = null;
    void whenSessionReady().then((ok) => {
      answered = ok;
    });
    await settle();
    expect(answered).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    bootstrap.resolve(json({ csrf_token: "csrf-page" }));
    await expect(pageStart).resolves.toBe(true);
    await settle();
    expect(answered).toBe(true);
    expect(getCsrf()).toBe("csrf-page");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toBe("/api/v1/session/bootstrap");
  });

  it("answers false, and never rejects, when the engine refuses the page's session", async () => {
    document.head.innerHTML = '<meta name="krellbot-bootstrap" content="tok-refused">';
    const bootstrap = deferredResponse();
    vi.stubGlobal("fetch", vi.fn(() => bootstrap.promise));

    const pageStart = ensureLoopbackSession();
    const waiting = whenSessionReady();
    bootstrap.resolve(json({ detail: "invalid bootstrap token" }, 403));

    await expect(pageStart).resolves.toBe(false);
    await expect(waiting).resolves.toBe(false);
    expect(getCsrf()).toBe("");
  });

  it("stops waiting at its deadline when the page's start never answers, and leaves that start alone", async () => {
    document.head.innerHTML = '<meta name="krellbot-bootstrap" content="tok-stalled">';
    const bootstrap = deferredResponse();
    const fetchMock = vi.fn(() => bootstrap.promise);
    vi.stubGlobal("fetch", fetchMock);
    vi.useFakeTimers();

    const pageStart = ensureLoopbackSession();
    try {
      let answered: boolean | null = null;
      void whenSessionReady().then((ok) => {
        answered = ok;
      });
      await vi.advanceTimersByTimeAsync(SESSION_WAIT_DEADLINE_MS - 1);
      await settle();
      expect(answered).toBeNull();

      await vi.advanceTimersByTimeAsync(1);
      await settle();
      expect(answered).toBe(false);
      expect(sent(fetchMock)).toEqual(["POST /api/v1/session/bootstrap"]);
    } finally {
      // Whatever happened above, nothing is left in flight for the next test.
      vi.useRealTimers();
      bootstrap.resolve(json({ csrf_token: "csrf-late" }));
      await pageStart;
    }
    // The page's own start was left alone: it ended as it would have.
    await expect(pageStart).resolves.toBe(true);
    expect(getCsrf()).toBe("csrf-late");
  });

  it("once the page's start has ended without a session, reads only the existing session's CSRF: it never redeems a token or fetches the shell", async () => {
    // The shell would still offer its unused token to a retry.
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/v1/session/csrf") return json({ detail: "session required" }, 403);
      if (String(input) === "/") {
        return new Response('<meta name="krellbot-bootstrap" content="tok-unused">', {
          status: 200,
          headers: { "Content-Type": "text/html" },
        });
      }
      return json({ csrf_token: "csrf-redeemed" });
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(whenSessionReady()).resolves.toBe(false);
    expect(sent(fetchMock)).toEqual(["GET /api/v1/session/csrf"]);
    expect(getCsrf()).toBe("");
  });

  it("on a page whose start has not begun, the read starts it once and the page's own start shares it", async () => {
    // A harness without App: the view's effect runs before the shell's.
    document.head.innerHTML = '<meta name="krellbot-bootstrap" content="tok-first">';
    const fetchMock = vi.fn(async () => json({ csrf_token: "csrf-first" }));
    vi.stubGlobal("fetch", fetchMock);

    const waiting = whenSessionReady();
    const shellStart = ensureLoopbackSession();
    await expect(waiting).resolves.toBe(true);
    await expect(shellStart).resolves.toBe(true);
    expect(sent(fetchMock)).toEqual(["POST /api/v1/session/bootstrap"]);
    expect(getCsrf()).toBe("csrf-first");
  });
});
