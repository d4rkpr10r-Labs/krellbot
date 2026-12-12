/**
 * Krell's and Deploy's reads never recover the page's session.
 *
 * A fresh load whose session start ended without a session leaves that
 * session to the shell: it says the start failed and offers its own
 * recovery. The three reads that wait for the page's session (Krell's
 * conversation, Deploy's live guardrails and live authorization) wait, then
 * send only themselves. No read sends a session request, so the page's CSRF
 * token stays empty whatever the engine would have answered, and the shell's
 * account of the session stays true. Krell's Try again does the same.
 *
 * Each test opens a fresh page: the modules are evaluated with the engine's
 * bootstrap meta in the page, as the page's script is before its first
 * render. Fake transport: no network, no keys, no orders.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const CONVERSATION = {
  schema_version: "1",
  ok: true,
  messages: [],
  profile: { mode: null },
  budget: null,
  connection: null,
};

const GUARDRAILS = {
  schema_version: "1",
  venue: "kraken",
  pair: null,
  pack: null,
  ok: false,
  code: "live_not_authorized",
  effect: "refused",
  blocking_codes: ["live_not_authorized"],
  rails: [{ id: "kill_switch", active: true, blocking: false, code: null, message: "kill switch clear" }],
};

const AUTHORIZATION = {
  release_policy: "paper_only",
  release_policy_code: "live_disabled_paper_only_release",
  confirmation_required: "LIVE",
};

const READS = [
  "GET /api/v1/krell/conversation",
  "GET /api/v1/operations/live-authorization",
  "GET /api/v1/operations/live-guardrails",
];

/**
 * The engine as this page meets it. It refuses the page's redeem: another tab
 * redeemed the one-time token first. `cookie` is the session the browser's
 * cookie names, if any; with one, the engine would answer a CSRF read with
 * that session's token, and every read with its data.
 */
function stubEngine(initial: { cookie: string | null }): { cookie: string | null; requests: string[] } {
  const engine = { cookie: initial.cookie, requests: [] as string[] };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://127.0.0.1").pathname;
      engine.requests.push(`${init?.method ?? "GET"} ${path}`);
      if (path === "/api/v1/session/bootstrap") return json({ detail: "token already redeemed" }, 403);
      if (path === "/api/v1/session/csrf" && engine.cookie !== null) {
        return json({ schema_version: "1", csrf_token: `csrf-${engine.cookie}` });
      }
      if (path === "/") {
        return new Response("<title>Krellbot</title>", { status: 200, headers: { "Content-Type": "text/html" } });
      }
      if (engine.cookie === null || path.startsWith("/api/v1/session/")) {
        return json({ detail: "session required" }, 403);
      }
      if (path === "/api/v1/krell/conversation") return json(CONVERSATION);
      if (path === "/api/v1/operations/live-guardrails") return json(GUARDRAILS);
      if (path === "/api/v1/operations/live-authorization") return json(AUTHORIZATION);
      return json({ detail: "not stubbed" }, 404);
    }),
  );
  return engine;
}

/** Session requests: the session routes, and a read of the shell for its token. */
function sessionRequests(engine: { requests: string[] }): string[] {
  return engine.requests.filter((request) => {
    const path = request.split(" ")[1] ?? "";
    return path.startsWith("/api/v1/session/") || path === "/";
  });
}

async function openFreshPage() {
  vi.resetModules();
  document.head.innerHTML = '<meta name="krellbot-bootstrap" content="tok-this-page">';
  // The page's age starts at 0 now; the views' timers stay real.
  vi.useFakeTimers({ toFake: ["performance"] });
  const { getCsrf } = await import("../session");
  const { ensureLoopbackSession } = await import("../loopbackSession");
  const { SESSION_WAIT_DEADLINE_MS } = await import("./sessionReady");
  const { createKrellClient } = await import("../features/krell/client");
  const { KrellConversationProvider } = await import("../features/krell/KrellConversationProvider");
  const { KrellConversation } = await import("../features/krell/KrellConversation");
  const { LiveGuardrails } = await import("../features/deployments/LiveGuardrails");
  const { LiveArmConfirm } = await import("../features/deployments/LiveArmConfirm");
  return {
    getCsrf,
    ensureLoopbackSession,
    SESSION_WAIT_DEADLINE_MS,
    createKrellClient,
    KrellConversationProvider,
    KrellConversation,
    LiveGuardrails,
    LiveArmConfirm,
  };
}

async function settle(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 5; i += 1) await Promise.resolve();
  });
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  document.head.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("reads on a fresh load whose session start ended without a session", () => {
  it("send only themselves, once each: no session request, and the page's CSRF token stays empty", async () => {
    const page = await openFreshPage();
    // The browser holds the session of the tab whose redeem won.
    const engine = stubEngine({ cookie: "other-tab" });
    // The page's own start, on its first render: refused.
    await expect(page.ensureLoopbackSession()).resolves.toBe(false);
    expect(engine.requests).toEqual(["POST /api/v1/session/bootstrap"]);

    // A deep link mounts Deploy, and Krell reads its conversation, on that render.
    const { LiveGuardrails, LiveArmConfirm } = page;
    render(
      <>
        <LiveGuardrails />
        <LiveArmConfirm />
      </>,
    );
    const krellRead = page.createKrellClient().conversation();
    try {
      await settle();
      expect(sessionRequests(engine)).toEqual(["POST /api/v1/session/bootstrap"]);

      // Past the page's wait, the reads go out with the browser's cookie.
      act(() => {
        vi.advanceTimersByTime(page.SESSION_WAIT_DEADLINE_MS);
      });
      // Deploy's panels may show their answers while the Krell read is awaited.
      await act(async () => {
        await expect(krellRead).resolves.toMatchObject({ ok: true });
      });
      await screen.findByTestId("live-guardrails-result");
      await waitFor(() => {
        expect(screen.getByTestId("live-arm-confirm-refresh").textContent).toBe("Retry");
      });
      expect(screen.queryByTestId("live-guardrails-load-error")).toBeNull();
      expect(screen.queryByTestId("live-arm-confirm-load-error")).toBeNull();

      expect(engine.requests.slice(1).sort()).toEqual(READS);
      expect(sessionRequests(engine)).toEqual(["POST /api/v1/session/bootstrap"]);
      expect(page.getCsrf()).toBe("");
    } finally {
      // Should an expectation above fail, the Krell read still ends here, so
      // it cannot reach the next test's engine.
      await act(async () => {
        vi.advanceTimersByTime(page.SESSION_WAIT_DEADLINE_MS);
        await krellRead;
      });
    }
  });

  it("Krell's Try again sends only Krell's read: the engine's refusal shows, and once another tab's cookie is there the read is answered, still with no session request", async () => {
    const page = await openFreshPage();
    // The browser holds no session yet.
    const engine = stubEngine({ cookie: null });
    const conversationReads = (): number =>
      engine.requests.filter((request) => request === "GET /api/v1/krell/conversation").length;
    // A deep link to Krell: the page starts its session, and Krell mounts, on its first render.
    const pageStart = page.ensureLoopbackSession();
    const { KrellConversationProvider, KrellConversation } = page;
    render(
      <KrellConversationProvider surface="tab">
        <KrellConversation />
      </KrellConversationProvider>,
    );
    await act(async () => {
      await expect(pageStart).resolves.toBe(false);
    });
    act(() => {
      vi.advanceTimersByTime(page.SESSION_WAIT_DEADLINE_MS);
    });
    expect((await screen.findByRole("alert")).textContent).toBe("session required (http_403)");
    expect(conversationReads()).toBe(1);
    expect(sessionRequests(engine)).toEqual(["POST /api/v1/session/bootstrap"]);

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(conversationReads()).toBe(2);
    });
    expect((await screen.findByRole("alert")).textContent).toBe("session required (http_403)");
    expect(sessionRequests(engine)).toEqual(["POST /api/v1/session/bootstrap"]);
    expect(page.getCsrf()).toBe("");

    // Another tab redeems a session: the engine would now answer this page's
    // CSRF read with a token. Try again reads the conversation, and only that.
    engine.cookie = "other-tab";
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(conversationReads()).toBe(3);
      expect(screen.queryByRole("alert")).toBeNull();
      expect(screen.queryByText("Loading Krell…")).toBeNull();
    });
    expect(sessionRequests(engine)).toEqual(["POST /api/v1/session/bootstrap"]);
    expect(page.getCsrf()).toBe("");
  });
});
