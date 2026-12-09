/**
 * A failed session start is explained, never repaired, by a read-only probe.
 *
 * - The server answers, this browser has no session and the shell offers no
 *   unused bootstrap token: "no_session".
 * - A network error, a deadline or a non-403 answer: "unreachable".
 * - An unused bootstrap token on offer, or a session that answers now:
 *   "retryable".
 * - A page that is not on loopback: no answer at all (null), so the screens
 *   keep their unexplained-failure notice.
 * The probe only reads. It never redeems, stores, replays or shows a token,
 * and it never contacts anything but this loopback page's own origin.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { probeLoopbackSession } from "./loopbackSession";
import { clearCsrf, getCsrf } from "./session";

const ORIGIN = "http://127.0.0.1:8765";
const UNUSED = "tok-unused-bootstrap-1";
const CSRF = "csrf-secret-1";

type Call = { url: string; init: RequestInit };

function page(html: string, options: { status?: number; type?: string } = {}): Response {
  return new Response(html, {
    status: options.status ?? 200,
    headers: { "Content-Type": options.type ?? "text/html; charset=utf-8" },
  });
}

function shellWithoutToken(): Response {
  return page('<!doctype html><html><head><title>Krellbot</title></head><body><div id="root"></div></body></html>');
}

function shellWithToken(token = UNUSED): Response {
  return page(`<!doctype html><html><head><meta name="krellbot-bootstrap" content="${token}"></head><body></body></html>`);
}

function json(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubFetch(answer: (url: string) => Promise<Response> | Response): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      calls.push({ url, init: init ?? {} });
      return answer(url);
    }),
  );
  return calls;
}

function answers(shell: () => Response, csrf: () => Response): (url: string) => Promise<Response> {
  return async (url) => {
    if (url === "/") return shell();
    if (url === "/api/v1/session/csrf") return csrf();
    throw new Error(`unexpected request ${url}`);
  };
}

function expectOnlyReads(calls: Call[]): void {
  for (const call of calls) {
    expect(call.init.method).toBe("GET");
    expect(call.init.credentials).toBe("include");
    expect(call.init.cache).toBe("no-store");
    expect(call.init.redirect).toBe("error");
    expect(call.init.body).toBeUndefined();
    expect(call.url.startsWith("/")).toBe(true);
  }
  expect(calls.some((call) => call.url.includes("bootstrap"))).toBe(false);
  expect(calls.some((call) => call.url.includes("reconnect"))).toBe(false);
}

let setItem: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  clearCsrf();
  window.localStorage.clear();
  window.sessionStorage.clear();
  vi.stubGlobal("location", new URL(`${ORIGIN}/`));
  setItem = vi.spyOn(Storage.prototype, "setItem");
});

afterEach(() => {
  clearCsrf();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.head.innerHTML = "";
});

function expectNothingKept(): void {
  expect(getCsrf()).toBe("");
  expect(setItem).not.toHaveBeenCalled();
  expect(window.localStorage.length).toBe(0);
  expect(window.sessionStorage.length).toBe(0);
  expect(document.querySelector('meta[name="krellbot-bootstrap"]')).toBeNull();
  expect(document.documentElement.innerHTML.includes(UNUSED)).toBe(false);
  expect(document.documentElement.innerHTML.includes(CSRF)).toBe(false);
}

describe("probeLoopbackSession explains a failed session start", () => {
  it("says no session when the server answers 403 and the shell offers no unused token", async () => {
    const calls = stubFetch(answers(shellWithoutToken, () => json({ detail: "session required" }, 403)));

    await expect(probeLoopbackSession()).resolves.toBe("no_session");

    expect(calls.map((call) => call.url)).toEqual(["/", "/api/v1/session/csrf"]);
    expectOnlyReads(calls);
    expectNothingKept();
  });

  it("says a retry can work while the shell still offers an unused token, and never redeems or keeps it", async () => {
    const calls = stubFetch(answers(() => shellWithToken(), () => json({ detail: "session required" }, 403)));

    const found = await probeLoopbackSession();

    expect(found).toBe("retryable");
    expect(JSON.stringify(found).includes(UNUSED)).toBe(false);
    expect(calls.map((call) => call.url)).toEqual(["/"]);
    expectOnlyReads(calls);
    expectNothingKept();
  });

  it("says a retry can work when this browser's session answers, without reading or keeping its CSRF", async () => {
    const csrf = json({ csrf_token: CSRF }, 200);
    const read = vi.spyOn(csrf, "json");
    const text = vi.spyOn(csrf, "text");
    const calls = stubFetch(answers(shellWithoutToken, () => csrf));

    await expect(probeLoopbackSession()).resolves.toBe("retryable");

    expect(read).not.toHaveBeenCalled();
    expect(text).not.toHaveBeenCalled();
    expectOnlyReads(calls);
    expectNothingKept();
  });

  it("says unreachable when the request fails on the network", async () => {
    const calls = stubFetch(() => Promise.reject(new TypeError("Failed to fetch")));

    await expect(probeLoopbackSession()).resolves.toBe("unreachable");

    expect(calls.map((call) => call.url)).toEqual(["/"]);
    expectNothingKept();
  });

  it.each([401, 404, 500, 503])("says unreachable when the session read answers %i", async (status) => {
    stubFetch(answers(shellWithoutToken, () => json({ detail: "nope" }, status)));

    await expect(probeLoopbackSession()).resolves.toBe("unreachable");
    expectNothingKept();
  });

  it.each([
    ["a 503 page", () => page("starting", { status: 503 })],
    ["a JSON answer", () => json({ detail: "not found" }, 200)],
    ["a 403 page", () => page("forbidden", { status: 403 })],
  ])("says unreachable when the shell read returns %s, without asking for the session", async (_name, shell) => {
    const calls = stubFetch(answers(shell, () => json({ detail: "session required" }, 403)));

    await expect(probeLoopbackSession()).resolves.toBe("unreachable");
    expect(calls.map((call) => call.url)).toEqual(["/"]);
  });

  it("says unreachable at its deadline when nothing answers, aborts its read and leaves no timer", async () => {
    vi.useFakeTimers();
    const calls = stubFetch(() => new Promise<Response>(() => {}));
    let found: string | null = null;
    void probeLoopbackSession(4000).then((value) => {
      found = value;
    });

    await vi.advanceTimersByTimeAsync(3999);
    expect(found).toBeNull();
    await vi.advanceTimersByTimeAsync(1);
    expect(found).toBe("unreachable");
    expect(calls).toHaveLength(1);
    expect(calls[0]!.init.signal?.aborted).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
    expectNothingKept();
  });

  it("says unreachable when a late answer arrives after the deadline", async () => {
    vi.useFakeTimers();
    let late: (response: Response) => void = () => {};
    stubFetch(
      (url) =>
        url === "/"
          ? new Promise<Response>((resolve) => {
              late = resolve;
            })
          : json({ detail: "session required" }, 403),
    );
    let found: string | null = null;
    void probeLoopbackSession(1000).then((value) => {
      found = value;
    });

    await vi.advanceTimersByTimeAsync(1000);
    late(shellWithToken());
    await vi.advanceTimersByTimeAsync(1);
    expect(found).toBe("unreachable");
  });

  it("says unreachable without a request when no time is left", async () => {
    const calls = stubFetch(() => shellWithoutToken());

    await expect(probeLoopbackSession(0)).resolves.toBe("unreachable");
    await expect(probeLoopbackSession(-5)).resolves.toBe("unreachable");
    expect(calls).toEqual([]);
  });

  it.each([
    "https://krellbot.example.ts.net/",
    "http://192.168.1.20:8765/",
    "http://krellbot.local:8765/",
    "https://127.0.0.1:8765/",
  ])("never contacts or classifies a page served from %s", async (url) => {
    vi.stubGlobal("location", new URL(url));
    const calls = stubFetch(() => shellWithoutToken());

    await expect(probeLoopbackSession()).resolves.toBeNull();
    await expect(probeLoopbackSession(0)).resolves.toBeNull();
    expect(calls).toEqual([]);
    expectNothingKept();
  });

  it("reads the page from localhost the same way", async () => {
    vi.stubGlobal("location", new URL("http://localhost:8765/"));
    const calls = stubFetch(answers(shellWithoutToken, () => json({ detail: "session required" }, 403)));

    await expect(probeLoopbackSession()).resolves.toBe("no_session");
    expectOnlyReads(calls);
  });

  it("counts a shell with two tokens as offering none", async () => {
    const doubled = () =>
      page(
        '<html><head><meta name="krellbot-bootstrap" content="a"><meta name="krellbot-bootstrap" content="b"></head></html>',
      );
    stubFetch(answers(doubled, () => json({ detail: "session required" }, 403)));

    await expect(probeLoopbackSession()).resolves.toBe("no_session");
  });

  it("counts an empty token as none", async () => {
    stubFetch(answers(() => shellWithToken("   "), () => json({ detail: "session required" }, 403)));

    await expect(probeLoopbackSession()).resolves.toBe("no_session");
  });
});
