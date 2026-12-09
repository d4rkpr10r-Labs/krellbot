// @vitest-environment-options {"url": "https://krellbot.example.ts.net/"}
/**
 * A page served off loopback (Tailscale Serve) whose session start fails is
 * not classified: every screen keeps what it shows for an unexplained
 * failure, and the probe sends nothing (KRELL-SIGNAL-20261010).
 *
 * - The first screen of a browser that has not finished setup: the wizard,
 *   never the failed-session notice.
 * - The wizard, after a retry fails: "Press … again to retry".
 * - Home: the unclassified notice, with Recover (the existing session's CSRF
 *   read) and the reconnect token field.
 * - Settings → This computer: the card it always showed.
 * None of them says Krellbot is not answering, or names the loopback routes.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient } from "./features/paper/client";
import type { ResearchClient } from "./features/research/client";
import type { StrategyClient } from "./features/strategies/client";
import {
  CONSUMER_STARTER_CARDS,
  CONSUMER_STARTER_CARD_ORDER,
} from "./features/strategies/consumerStarterCopy";
import type { StarterCatalogue, StarterExample } from "./features/strategies/StarterPicker.client";

const loopback = vi.hoisted(() => ({
  ensureLoopbackSession: vi.fn<() => Promise<boolean>>(),
  retryLoopbackSession: vi.fn<() => Promise<boolean>>(),
}));
// The probe is the real one: only the session start and its retry are faked.
vi.mock("./loopbackSession", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./loopbackSession")>()),
  ...loopback,
}));

const session = vi.hoisted(() => ({
  recoverCsrf: vi.fn<() => Promise<boolean>>(),
  redeemBootstrap: vi.fn<(token: string) => Promise<void>>(),
  redeemReconnectToken: vi.fn<(token: string) => Promise<void>>(),
  issueReconnectToken: vi.fn(() => Promise.reject(new Error("not stubbed"))),
}));
vi.mock("./session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./session")>()),
  ...session,
}));

import { App } from "./App";
import { FirstRunWizard, writeFirstRunWizardState } from "./features/onboarding/FirstRunWizard";
import { explainFailedSessionStart } from "./sessionStartProblem";
import { clickShellNav } from "./shell/navTestUtils";
import { WorkstationShell } from "./shell/WorkstationShell";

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

/** Every request the page makes; each is answered 404. */
let requested: string[] = [];

beforeEach(() => {
  window.localStorage.clear();
  requested = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      requested.push(typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url);
      return Response.json({ detail: "unused" }, { status: 404 });
    }),
  );
  loopback.ensureLoopbackSession.mockReset().mockResolvedValue(false);
  loopback.retryLoopbackSession.mockReset().mockResolvedValue(false);
  session.recoverCsrf.mockReset().mockResolvedValue(false);
  session.redeemBootstrap.mockReset();
  session.redeemReconnectToken.mockReset();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

/** The probe's two reads: the shell page and the session's CSRF route. */
function probeReads(): string[] {
  return requested.filter((url) => {
    const path = new URL(url, window.location.href).pathname;
    return path === "/" || path === "/api/v1/session/csrf";
  });
}

function expectNoLoopbackClassification(): void {
  expect(screen.queryByText(/not answering/i)).toBeNull();
  expect(screen.queryByText(/not connected to Krellbot/i)).toBeNull();
  expect(screen.queryByTestId("local-session-notice-relaunch")).toBeNull();
  expect(screen.queryByTestId("local-session-notice-reconnect")).toBeNull();
}

function catalogue(): StarterCatalogue {
  const examples: StarterExample[] = CONSUMER_STARTER_CARD_ORDER.map((id) => ({
    id,
    label: CONSUMER_STARTER_CARDS[id]!.title,
    description: "Educational example.",
    pack: { schema_version: 1, id, label: id, timeframe: "1h" },
  }));
  return { schema_version: "1", catalogue_version: "1", examples };
}

function renderShell(): void {
  const paperClient: PaperClient = {
    getStatus: vi.fn(async () => ({ schema_version: "1", armed: false })),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  };
  const researchClient = {
    submitRun: vi.fn(),
    cancelJob: vi.fn(),
    getResult: vi.fn().mockResolvedValue(null),
    getJob: vi.fn(),
    getResultDownload: vi.fn(),
  } as unknown as ResearchClient;
  const strategyClient: StrategyClient = {
    create: vi.fn(),
    edit: vi.fn(),
    validate: vi.fn(),
    arm: vi.fn(),
  };
  render(
    <WorkstationShell
      paperClient={paperClient}
      researchClient={researchClient}
      strategyClient={strategyClient}
    />,
  );
}

describe("a page off loopback whose session start fails", () => {
  it("is served from a host that is not loopback", () => {
    expect(window.location.origin).toBe("https://krellbot.example.ts.net");
  });

  it("opens the wizard as the first screen, never the failed-session notice", async () => {
    render(<App />);

    expect(await screen.findByTestId("first-run-wizard")).toBeDefined();
    expect(screen.queryByTestId("session-gate")).toBeNull();
    expect(screen.queryByTestId("local-session-notice")).toBeNull();
    expect(probeReads()).toEqual([]);
  });

  it("keeps the wizard's Press … again to retry", async () => {
    writeFirstRunWizardState({ status: "active", stepId: "choose", selectedStarterId: null });
    const strategyClient: StrategyClient = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
    const retrySession = vi.fn<() => Promise<boolean>>().mockResolvedValue(false);
    render(
      <FirstRunWizard
        strategyClient={strategyClient}
        loadStarters={async () => catalogue()}
        sessionReady={Promise.resolve(false)}
        retrySession={retrySession}
        classifySessionFailure={explainFailedSessionStart}
      />,
    );
    fireEvent.click(await screen.findByTestId("first-run-wizard-use-starter-mean-reversion-band"));

    const alert = await screen.findByTestId("first-run-wizard-choose-error");
    expect(alert.textContent).toBe(
      "Could not save that strategy: The local workstation session is unavailable. Press Try Mean reversion again to retry.",
    );
    expect(retrySession).toHaveBeenCalledTimes(1);
    expect(strategyClient.create).not.toHaveBeenCalled();
    expect(probeReads()).toEqual([]);
  });

  it("keeps Home's unclassified notice, whose Recover re-reads the existing session", async () => {
    renderShell();

    const panel = await screen.findByTestId("app-home-session-failure");
    const notice = within(panel).getByTestId("local-session-notice");
    expect(notice.getAttribute("data-session-problem")).toBe("unclassified");
    expect(notice.textContent).toContain(
      "The local session could not start. Areas that need it will show their own errors, and nothing can be saved or changed until the session recovers. Navigation still works offline.",
    );
    expect(within(panel).getByTestId("app-home-reconnect-paste").textContent).toContain(
      "Or paste a short-lived reconnect token from a browser that already has a local session — no process restart needed.",
    );
    expectNoLoopbackClassification();

    fireEvent.click(within(panel).getByTestId("app-home-recover-session"));
    expect((await screen.findByTestId("apphome-recover-error")).textContent).toBe(
      "Recovery failed: recovery refused",
    );
    expect(session.recoverCsrf).toHaveBeenCalledTimes(1);
    expect(loopback.retryLoopbackSession).not.toHaveBeenCalled();
    expect(session.redeemBootstrap).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.getByTestId("local-session-notice").getAttribute("data-session-problem")).toBe(
        "unclassified",
      ),
    );
    expect(screen.getByTestId("app-home-recover-session")).toBeDefined();
    expectNoLoopbackClassification();
    expect(probeReads()).toEqual([]);
  });

  it("keeps the card Settings → This computer always showed", async () => {
    renderShell();
    await screen.findByTestId("app-home-session-failure");
    clickShellNav("Settings");
    fireEvent.click(screen.getByTestId("settings-nav-computer"));

    const card = await screen.findByTestId("settings-session-failure");
    expect(within(card).queryByTestId("local-session-notice")).toBeNull();
    expect(within(card).getByTestId("settings-recover-session")).toBeDefined();
    expect(within(card).getByTestId("settings-reconnect-paste")).toBeDefined();
    expectNoLoopbackClassification();
    expect(probeReads()).toEqual([]);
  });
});
