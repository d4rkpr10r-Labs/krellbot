/**
 * Reopening the workstation in a browser that has not finished first-run
 * setup (KRELL-SIGNAL-20261010).
 *
 * - Until the session's outcome is known: "Connecting…", never the wizard.
 * - No session for this browser: the failed-session notice with both routes
 *   back (quit Krellbot, then start it again; or paste a reconnect token), no
 *   wizard and no retry, since none can work.
 * - Krellbot not answering: the notice with one retry, the existing one, and
 *   the way to quit it first if it is still open.
 * - A session and a home that already holds a paper run or a saved
 *   strategy: the workspace, with first-run setup recorded done, no
 *   celebration and no tour. An empty home, or a read that fails: the wizard.
 * - A wizard left mid-way resumes; a dismissed one goes straight to the
 *   shell without the gate.
 * - A reconnect link, or a token pasted on the notice, joins this browser to
 *   the running Krellbot; the token is never kept or shown.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { LoopbackSessionProbe } from "./loopbackSession";

const loopback = vi.hoisted(() => ({
  ensureLoopbackSession: vi.fn<() => Promise<boolean>>(),
  retryLoopbackSession: vi.fn<() => Promise<boolean>>(),
  probeLoopbackSession: vi.fn<(budgetMs?: number) => Promise<LoopbackSessionProbe | null>>(),
}));
vi.mock("./loopbackSession", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./loopbackSession")>()),
  ...loopback,
}));

const reconnect = vi.hoisted(() => ({
  redeemReconnectToken: vi.fn<(token: string) => Promise<void>>(),
}));
vi.mock("./session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./session")>()),
  ...reconnect,
}));

import { App } from "./App";
import {
  FIRST_RUN_WIZARD_STORAGE_KEY,
  readFirstRunWizardState,
  writeFirstRunWizardState,
} from "./features/onboarding/FirstRunWizard";
import { isFirstWinCelebrateShown } from "./features/onboarding/firstWinCelebratePersistence";
import { readWorkspaceSetupTourState } from "./features/onboarding/workspaceSetupTourPersistence";

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

const ARMED_RUN = {
  venue: "kraken",
  pair: "XXBTZUSD",
  mode: "paper",
  pack_id: "starter-dual-ma-crossover",
  entries_paused: false,
};

const SAVED_STRATEGY = {
  revision_id: "rev-saved-1",
  strategy_id: "starter-dual-ma-crossover",
  state: "validated",
  runnable: true,
  label: "Dual moving average",
  pair: "XXBTZUSD",
};

type HomeAnswer = { armed: unknown[]; drafts: unknown[] } | "fails" | "never";

/** The home reads the gate makes; every other request is answered 404. */
let homeReads: string[] = [];
let commandsSent = 0;

function stubHome(answer: HomeAnswer): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/v1/commands")) {
        commandsSent += 1;
      }
      const home = url.endsWith("/api/v1/paper/armed") || url.endsWith("/api/v1/strategies/drafts");
      if (method === "GET" && home) {
        homeReads.push(url);
        if (answer === "never") {
          return new Promise<Response>(() => undefined);
        }
        if (answer === "fails") {
          return Response.json({ detail: "unavailable" }, { status: 503 });
        }
        return url.endsWith("/api/v1/paper/armed")
          ? Response.json({ schema_version: "1", armed: answer.armed.length > 0, records: answer.armed })
          : Response.json({ schema_version: "1", drafts: answer.drafts });
      }
      return Response.json({ detail: "unused" }, { status: 404 });
    }),
  );
}

function gate(): HTMLElement {
  return screen.getByTestId("session-gate");
}

beforeEach(() => {
  window.localStorage.clear();
  homeReads = [];
  commandsSent = 0;
  loopback.ensureLoopbackSession.mockReset();
  loopback.retryLoopbackSession.mockReset();
  loopback.probeLoopbackSession.mockReset();
  reconnect.redeemReconnectToken.mockReset();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe("the first screen waits for the session's outcome", () => {
  it("shows Connecting… and no first-run setup while the session start is out", async () => {
    loopback.ensureLoopbackSession.mockReturnValue(new Promise<boolean>(() => undefined));
    stubHome({ armed: [], drafts: [] });
    render(<App />);

    expect(gate().getAttribute("data-session-gate")).toBe("connecting");
    expect(within(gate()).getByRole("status").textContent).toBe("Connecting…");
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
    expect(screen.queryByTestId("kbot-shell")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
    expect(loopback.probeLoopbackSession).not.toHaveBeenCalled();
    expect(homeReads).toEqual([]);
  });
});

describe("a browser Krellbot cannot connect", () => {
  it("with no session gets the notice and both routes back, never the wizard or a retry", async () => {
    loopback.ensureLoopbackSession.mockResolvedValue(false);
    loopback.probeLoopbackSession.mockResolvedValue("no_session");
    stubHome({ armed: [ARMED_RUN], drafts: [] });
    render(<App />);

    const notice = await screen.findByTestId("local-session-notice");
    expect(gate().getAttribute("data-session-gate")).toBe("no_session");
    expect(notice.getAttribute("data-session-problem")).toBe("no_session");
    expect(within(gate()).getByRole("alert")).toBeDefined();
    expect(notice.textContent).toContain("This browser is not connected to Krellbot.");
    expect(notice.textContent).toContain(
      "Krellbot is running at this address, and your strategies and paper runs are kept.",
    );
    expect(screen.getByTestId("local-session-notice-relaunch").textContent).toBe(
      "Quit Krellbot first: press Ctrl+C in the window where it is running, or close that window. " +
        "Then start Krellbot again and use the page it opens or the address it prints.",
    );
    expect(notice.textContent).not.toMatch(/on this computer|new tab/i);
    expect(screen.getByTestId("local-session-notice-reconnect").textContent).toBe(
      "Or, in a browser that is still connected, open Settings → This computer, choose Show reconnect code, and paste the token here.",
    );
    expect(screen.getByLabelText("Reconnect token")).toBeDefined();

    expect(screen.queryByTestId("app-home-recover-session")).toBeNull();
    expect(document.body.textContent).not.toMatch(/again to retry/i);
    expect(document.body.textContent).not.toMatch(/Recover the local session/i);
    expect(document.body.textContent).not.toMatch(/Start with a free paper strategy/i);
    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
    expect(screen.queryByTestId("kbot-shell")).toBeNull();
    expect(loopback.retryLoopbackSession).not.toHaveBeenCalled();
    expect(homeReads).toEqual([]);
    // The probe gets what is left of the start's 10 s deadline.
    const budget = loopback.probeLoopbackSession.mock.calls[0]?.[0] ?? 0;
    expect(budget).toBeGreaterThan(0);
    expect(budget).toBeLessThanOrEqual(10_000);
  });

  it("that is not answering offers one retry, the existing one, and then opens the first screen", async () => {
    loopback.ensureLoopbackSession.mockResolvedValue(false);
    loopback.probeLoopbackSession.mockResolvedValue("unreachable");
    loopback.retryLoopbackSession.mockResolvedValue(true);
    stubHome({ armed: [], drafts: [] });
    render(<App />);

    const notice = await screen.findByTestId("local-session-notice");
    expect(notice.getAttribute("data-session-problem")).toBe("unreachable");
    expect(notice.textContent).toContain("Krellbot is not answering at this address.");
    expect(notice.textContent).toContain("It may have been closed.");
    expect(screen.getByTestId("local-session-notice-relaunch").textContent).toBe(
      "If it is still open, quit it first: press Ctrl+C in the window where it is running, or close " +
        "that window. Then start Krellbot again and use the page it opens or the address it prints.",
    );
    expect(notice.textContent).not.toMatch(/on this computer|new tab/i);
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Recover the local session",
    ]);
    expect(screen.queryByTestId("app-home-reconnect-paste")).toBeNull();
    expect(screen.queryByTestId("first-run-wizard")).toBeNull();

    fireEvent.click(screen.getByTestId("app-home-recover-session"));
    const wizard = await screen.findByTestId("first-run-wizard");
    expect(wizard.getAttribute("data-wizard-step")).toBe("welcome");
    expect(loopback.retryLoopbackSession).toHaveBeenCalledTimes(1);
    expect(homeReads).toHaveLength(2);
    expect(screen.queryByTestId("session-gate")).toBeNull();
  });

  it("reads again why after a retry that fails, and drops the retry once none can work", async () => {
    loopback.ensureLoopbackSession.mockResolvedValue(false);
    loopback.probeLoopbackSession
      .mockResolvedValueOnce("unreachable")
      .mockResolvedValueOnce("no_session");
    loopback.retryLoopbackSession.mockResolvedValue(false);
    stubHome({ armed: [], drafts: [] });
    render(<App />);

    fireEvent.click(await screen.findByTestId("app-home-recover-session"));
    await waitFor(() =>
      expect(screen.getByTestId("local-session-notice").getAttribute("data-session-problem")).toBe(
        "no_session",
      ),
    );
    expect(loopback.retryLoopbackSession).toHaveBeenCalledTimes(1);
    expect(loopback.probeLoopbackSession).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("app-home-recover-session")).toBeNull();
    expect(screen.getByTestId("app-home-reconnect-paste")).toBeDefined();
    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
  });

  it("joins the running Krellbot with a pasted reconnect token and opens the existing run", async () => {
    loopback.ensureLoopbackSession.mockResolvedValue(false);
    loopback.probeLoopbackSession.mockResolvedValue("no_session");
    reconnect.redeemReconnectToken.mockResolvedValue(undefined);
    stubHome({ armed: [ARMED_RUN], drafts: [] });
    render(<App />);

    fireEvent.change(await screen.findByTestId("app-home-reconnect-token-input"), {
      target: { value: "  tok-from-settings  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Join with reconnect token" }));

    expect(await screen.findByTestId("kbot-shell")).toBeDefined();
    expect(reconnect.redeemReconnectToken).toHaveBeenCalledTimes(1);
    expect(reconnect.redeemReconnectToken).toHaveBeenCalledWith("tok-from-settings");
    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
    expect(readFirstRunWizardState()).toMatchObject({ status: "completed", stepId: "win" });
    expect(JSON.stringify({ ...window.localStorage })).not.toContain("tok-from-settings");
    expect(window.location.href).not.toContain("tok-from-settings");
    expect(commandsSent).toBe(0);
  });

  it("keeps the notice and says why when a pasted token is refused", async () => {
    loopback.ensureLoopbackSession.mockResolvedValue(false);
    loopback.probeLoopbackSession.mockResolvedValue("no_session");
    reconnect.redeemReconnectToken.mockRejectedValue(new Error("reconnect redeem failed: 404"));
    stubHome({ armed: [ARMED_RUN], drafts: [] });
    render(<App />);

    fireEvent.change(await screen.findByTestId("app-home-reconnect-token-input"), {
      target: { value: "tok-expired" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Join with reconnect token" }));

    expect((await screen.findByTestId("app-home-reconnect-paste-error")).textContent).toBe(
      "reconnect redeem failed: 404",
    );
    expect(screen.getByTestId("local-session-notice")).toBeDefined();
    expect(screen.queryByTestId("kbot-shell")).toBeNull();
    expect(homeReads).toEqual([]);
  });
});

describe("a browser with a session and no first-run record", () => {
  it("opens the workspace when the home has a paper run, recording setup done with no celebration or tour", async () => {
    loopback.ensureLoopbackSession.mockResolvedValue(true);
    stubHome({ armed: [ARMED_RUN], drafts: [] });
    render(<App />);

    expect(await screen.findByTestId("kbot-shell")).toBeDefined();
    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
    expect(screen.queryByTestId("session-gate")).toBeNull();
    expect(readFirstRunWizardState()).toMatchObject({ status: "completed", stepId: "win" });
    expect(isFirstWinCelebrateShown()).toBe(true);
    expect(readWorkspaceSetupTourState().status).not.toBe("active");
    expect(screen.queryByTestId("first-win-celebrate")).toBeNull();
    expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();
    expect(homeReads).toHaveLength(2);
    expect(loopback.probeLoopbackSession).not.toHaveBeenCalled();
    expect(commandsSent).toBe(0);
  });

  it("opens the workspace when the home has a saved strategy", async () => {
    loopback.ensureLoopbackSession.mockResolvedValue(true);
    stubHome({ armed: [], drafts: [SAVED_STRATEGY] });
    render(<App />);

    expect(await screen.findByTestId("kbot-shell")).toBeDefined();
    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
    expect(readFirstRunWizardState()).toMatchObject({ status: "completed", stepId: "win" });
    expect(isFirstWinCelebrateShown()).toBe(true);
  });

  it("opens the wizard when the home is empty", async () => {
    loopback.ensureLoopbackSession.mockResolvedValue(true);
    stubHome({ armed: [], drafts: [] });
    render(<App />);

    const wizard = await screen.findByTestId("first-run-wizard");
    expect(wizard.getAttribute("data-wizard-step")).toBe("welcome");
    expect(screen.queryByTestId("kbot-shell")).toBeNull();
    expect(homeReads).toHaveLength(2);
    expect(isFirstWinCelebrateShown()).toBe(false);
  });

  it("opens the wizard when the home read fails", async () => {
    loopback.ensureLoopbackSession.mockResolvedValue(true);
    stubHome("fails");
    render(<App />);

    const wizard = await screen.findByTestId("first-run-wizard");
    expect(wizard.getAttribute("data-wizard-step")).toBe("welcome");
    expect(screen.queryByTestId("kbot-shell")).toBeNull();
    expect(window.localStorage.getItem(FIRST_RUN_WIZARD_STORAGE_KEY)).toBeNull();
  });
});

describe("a browser that already has a first-run record", () => {
  it("resumes a wizard left mid-way without reading the home", async () => {
    writeFirstRunWizardState({
      status: "active",
      stepId: "start_paper",
      selectedStarterId: "starter-dual-ma-crossover",
      revisionId: "rev-saved-1",
      marketVenue: "kraken",
    });
    loopback.ensureLoopbackSession.mockResolvedValue(true);
    stubHome({ armed: [ARMED_RUN], drafts: [SAVED_STRATEGY] });
    render(<App />);

    expect(gate().getAttribute("data-session-gate")).toBe("connecting");
    const wizard = await screen.findByTestId("first-run-wizard");
    expect(wizard.getAttribute("data-wizard-step")).toBe("start_paper");
    expect(homeReads).toEqual([]);
    expect(readFirstRunWizardState().status).toBe("active");
  });

  it("goes straight to the shell when the wizard was dismissed, without the gate", async () => {
    writeFirstRunWizardState({ status: "skipped", stepId: "choose", selectedStarterId: null });
    loopback.ensureLoopbackSession.mockResolvedValue(true);
    stubHome({ armed: [ARMED_RUN], drafts: [] });
    render(<App />);

    expect(screen.getByTestId("kbot-shell")).toBeDefined();
    expect(screen.queryByTestId("session-gate")).toBeNull();
    expect(homeReads).toEqual([]);
    await act(async () => {
      await Promise.resolve();
    });
    expect(loopback.probeLoopbackSession).not.toHaveBeenCalled();
    expect(readFirstRunWizardState().status).toBe("skipped");
  });
});

describe("a reconnect link on a browser without a first-run record", () => {
  it("is redeemed before the first screen and taken out of the address", async () => {
    window.history.replaceState(window.history.state, "", "/?view=run&reconnect=tok-link-1");
    reconnect.redeemReconnectToken.mockResolvedValue(undefined);
    loopback.ensureLoopbackSession.mockResolvedValue(false);
    stubHome({ armed: [], drafts: [] });
    render(<App />);

    expect(window.location.search).toBe("?view=run");
    const wizard = await screen.findByTestId("first-run-wizard");
    expect(wizard.getAttribute("data-wizard-step")).toBe("welcome");
    expect(reconnect.redeemReconnectToken).toHaveBeenCalledTimes(1);
    expect(reconnect.redeemReconnectToken).toHaveBeenCalledWith("tok-link-1");
    expect(loopback.ensureLoopbackSession).not.toHaveBeenCalled();
    expect(homeReads).toHaveLength(2);
  });
});
