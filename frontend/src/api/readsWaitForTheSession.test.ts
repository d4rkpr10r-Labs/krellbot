/**
 * A read waits for the page's loopback session (`whenSessionReady`).
 *
 * A view opened by deep link mounts while the page is still redeeming its
 * one-time bootstrap token. Its reads wait for that start instead of going
 * out without a session. The wait only watches for the page's CSRF token: it
 * sends nothing of its own, so a start that ended without a session is never
 * recovered, redeemed again or retried by a read, and no read waits once the
 * page is `SESSION_WAIT_DEADLINE_MS` old.
 *
 * Each test opens a fresh page: this module graph is evaluated again with the
 * engine's bootstrap meta in the page (or without one, as after the token was
 * used), the way the page's script is evaluated before its first render.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

type FreshPage = {
  whenSessionReady: typeof import("./sessionReady").whenSessionReady;
  ensureLoopbackSession: typeof import("../loopbackSession").ensureLoopbackSession;
  getCsrf: typeof import("../session").getCsrf;
  recoverCsrf: typeof import("../session").recoverCsrf;
  redeemBootstrap: typeof import("../session").redeemBootstrap;
  SESSION_WAIT_DEADLINE_MS: number;
  SESSION_POLL_MS: number;
};

/** A fresh page served with `bootstrapToken` (null: served with none). */
async function openPage(bootstrapToken: string | null): Promise<FreshPage> {
  vi.resetModules();
  document.head.innerHTML =
    bootstrapToken === null ? "" : `<meta name="krellbot-bootstrap" content="${bootstrapToken}">`;
  const ready = await import("./sessionReady");
  const { ensureLoopbackSession } = await import("../loopbackSession");
  const { getCsrf, recoverCsrf, redeemBootstrap } = await import("../session");
  return {
    whenSessionReady: ready.whenSessionReady,
    ensureLoopbackSession,
    getCsrf,
    recoverCsrf,
    redeemBootstrap,
    SESSION_WAIT_DEADLINE_MS: ready.SESSION_WAIT_DEADLINE_MS,
    SESSION_POLL_MS: ready.SESSION_POLL_MS,
  };
}

/** The page's clock: its age (`performance.now()`) starts at 0 here, with its timers. */
function startPageClock(): void {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function html(body: string): Response {
  return new Response(body, { status: 200, headers: { "Content-Type": "text/html" } });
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

/** Tracks one wait's answer without awaiting it. */
function watch(wait: Promise<boolean>): { answer: boolean | null } {
  const seen: { answer: boolean | null } = { answer: null };
  void wait.then((ok) => {
    seen.answer = ok;
  });
  return seen;
}

afterEach(() => {
  vi.useRealTimers();
  document.head.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("whenSessionReady", () => {
  it("answers at once, sending nothing, while the page holds a session", async () => {
    const page = await openPage(null);
    vi.stubGlobal("fetch", vi.fn(async () => json({ csrf_token: "csrf-held" })));
    await page.redeemBootstrap("tok-held");
    const fetchMock = vi.fn(async () => json({}));
    vi.stubGlobal("fetch", fetchMock);

    await expect(page.whenSessionReady()).resolves.toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(page.getCsrf()).toBe("csrf-held");
  });

  it.each([300, 3_000])(
    "waits for the page's bootstrap answered after %i ms, and sends nothing of its own",
    async (answeredAfterMs) => {
      const page = await openPage("tok-page");
      startPageClock();
      const bootstrap = deferredResponse();
      const fetchMock = vi.fn(() => bootstrap.promise);
      vi.stubGlobal("fetch", fetchMock);

      // The page starts its session on the first render, as App does.
      const pageStart = page.ensureLoopbackSession();
      const waiting = watch(page.whenSessionReady());
      await vi.advanceTimersByTimeAsync(answeredAfterMs);
      expect(waiting.answer).toBeNull();
      expect(fetchMock).toHaveBeenCalledTimes(1);

      bootstrap.resolve(json({ csrf_token: "csrf-page" }));
      await expect(pageStart).resolves.toBe(true);
      // The wait sees the token at its next look.
      await vi.advanceTimersByTimeAsync(page.SESSION_POLL_MS);
      expect(waiting.answer).toBe(true);
      expect(page.getCsrf()).toBe("csrf-page");
      expect(fetchMock).toHaveBeenCalledTimes(1);
      const [url] = fetchMock.mock.calls[0] as unknown as [string];
      expect(url).toBe("/api/v1/session/bootstrap");
    },
  );

  it("answers false by the page's deadline, and never rejects, when the engine refuses the page's session", async () => {
    const page = await openPage("tok-refused");
    startPageClock();
    const bootstrap = deferredResponse();
    const fetchMock = vi.fn(() => bootstrap.promise);
    vi.stubGlobal("fetch", fetchMock);

    const pageStart = page.ensureLoopbackSession();
    const waiting = page.whenSessionReady();
    bootstrap.resolve(json({ detail: "invalid bootstrap token" }, 403));

    await expect(pageStart).resolves.toBe(false);
    await vi.advanceTimersByTimeAsync(page.SESSION_WAIT_DEADLINE_MS);
    await expect(waiting).resolves.toBe(false);
    expect(page.getCsrf()).toBe("");
    expect(sent(fetchMock)).toEqual(["POST /api/v1/session/bootstrap"]);
  });

  it("stops waiting at its deadline when the page's start never answers, and leaves that start alone", async () => {
    const page = await openPage("tok-stalled");
    const bootstrap = deferredResponse();
    const fetchMock = vi.fn(() => bootstrap.promise);
    vi.stubGlobal("fetch", fetchMock);
    startPageClock();

    const pageStart = page.ensureLoopbackSession();
    try {
      let answered: boolean | null = null;
      void page.whenSessionReady().then((ok) => {
        answered = ok;
      });
      await vi.advanceTimersByTimeAsync(page.SESSION_WAIT_DEADLINE_MS - 1);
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
    expect(page.getCsrf()).toBe("csrf-late");
  });

  it("once the page's start has ended without a session, sends nothing: a session the browser's cookie still names is never read in", async () => {
    // Another tab redeemed the token first: the engine refuses this page's
    // redeem, while the browser holds that tab's cookie, so the engine would
    // answer a CSRF read with a token.
    const page = await openPage("tok-page");
    startPageClock();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/v1/session/bootstrap") return json({ detail: "token already redeemed" }, 403);
      if (String(input) === "/api/v1/session/csrf") return json({ csrf_token: "csrf-other-tab" });
      if (String(input) === "/") return html("<title>Krellbot</title>");
      return json({ detail: "not stubbed" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    await expect(page.ensureLoopbackSession()).resolves.toBe(false);
    fetchMock.mockClear();

    const early = watch(page.whenSessionReady());
    await vi.advanceTimersByTimeAsync(page.SESSION_WAIT_DEADLINE_MS);
    expect(early.answer).toBe(false);
    // A read made later (Try again, Refresh, a view opened from the nav) answers at once.
    const later = watch(page.whenSessionReady());
    await settle();
    expect(later.answer).toBe(false);

    expect(sent(fetchMock)).toEqual([]);
    expect(page.getCsrf()).toBe("");
  });

  it("once the page's start has ended without a session, never redeems the token the shell still offers or fetches the shell", async () => {
    // The page's redeem never reached the engine, so its token is unused and
    // a fresh read of the shell would still carry it.
    const page = await openPage("tok-page");
    startPageClock();
    let redeems = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/v1/session/bootstrap" && ++redeems === 1) {
        throw new TypeError("Failed to fetch");
      }
      if (String(input) === "/api/v1/session/bootstrap") return json({ csrf_token: "csrf-redeemed" });
      if (String(input) === "/api/v1/session/csrf") return json({ detail: "session required" }, 403);
      if (String(input) === "/") return html('<meta name="krellbot-bootstrap" content="tok-page">');
      return json({ detail: "not stubbed" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    await expect(page.ensureLoopbackSession()).resolves.toBe(false);
    fetchMock.mockClear();

    const early = watch(page.whenSessionReady());
    await vi.advanceTimersByTimeAsync(page.SESSION_WAIT_DEADLINE_MS);
    expect(early.answer).toBe(false);
    const later = watch(page.whenSessionReady());
    await settle();
    expect(later.answer).toBe(false);

    expect(sent(fetchMock)).toEqual([]);
    expect(page.getCsrf()).toBe("");
  });

  it("ends a wait when the shell's own recovery sets the token, and adds no request to it", async () => {
    const page = await openPage("tok-page");
    startPageClock();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/v1/session/bootstrap") return json({ detail: "token already redeemed" }, 403);
      if (String(input) === "/api/v1/session/csrf") return json({ csrf_token: "csrf-recovered" });
      return json({ detail: "not stubbed" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    await expect(page.ensureLoopbackSession()).resolves.toBe(false);
    fetchMock.mockClear();

    const waiting = watch(page.whenSessionReady());
    await vi.advanceTimersByTimeAsync(2_000);
    expect(waiting.answer).toBeNull();
    expect(sent(fetchMock)).toEqual([]);

    // The person chooses Recover the local session: the shell reads the session's CSRF.
    await expect(page.recoverCsrf()).resolves.toBe(true);
    await vi.advanceTimersByTimeAsync(page.SESSION_POLL_MS);
    expect(waiting.answer).toBe(true);
    expect(sent(fetchMock)).toEqual(["GET /api/v1/session/csrf"]);
    expect(page.getCsrf()).toBe("csrf-recovered");
  });

  it("on a page served without a bootstrap token (a reload), answers at once and sends nothing: the read carries the cookie the browser holds", async () => {
    const page = await openPage(null);
    startPageClock();
    const csrfRead = deferredResponse();
    const fetchMock = vi.fn(() => csrfRead.promise);
    vi.stubGlobal("fetch", fetchMock);

    // A reload starts by reading the existing session's CSRF, as App does.
    const pageStart = page.ensureLoopbackSession();
    const waiting = watch(page.whenSessionReady());
    await settle();
    expect(waiting.answer).toBe(false);
    expect(sent(fetchMock)).toEqual(["GET /api/v1/session/csrf"]);

    csrfRead.resolve(json({ csrf_token: "csrf-reloaded" }));
    await expect(pageStart).resolves.toBe(true);
    await expect(page.whenSessionReady()).resolves.toBe(true);
    expect(sent(fetchMock)).toEqual(["GET /api/v1/session/csrf"]);
  });

  it("on a page whose start has not begun, waits for the page's own start and starts none itself", async () => {
    // A harness without App: the view's effect runs before the shell's.
    const page = await openPage("tok-first");
    startPageClock();
    const fetchMock = vi.fn(async () => json({ csrf_token: "csrf-first" }));
    vi.stubGlobal("fetch", fetchMock);

    const waiting = watch(page.whenSessionReady());
    await vi.advanceTimersByTimeAsync(page.SESSION_POLL_MS * 4);
    expect(waiting.answer).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
    // The token is still the page's to redeem.
    expect(document.querySelector('meta[name="krellbot-bootstrap"]')?.getAttribute("content")).toBe("tok-first");

    const shellStart = page.ensureLoopbackSession();
    await expect(shellStart).resolves.toBe(true);
    await vi.advanceTimersByTimeAsync(page.SESSION_POLL_MS);
    expect(waiting.answer).toBe(true);
    expect(sent(fetchMock)).toEqual(["POST /api/v1/session/bootstrap"]);
    expect(page.getCsrf()).toBe("csrf-first");
  });
});
