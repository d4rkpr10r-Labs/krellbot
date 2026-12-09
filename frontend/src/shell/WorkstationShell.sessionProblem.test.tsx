/**
 * The shell says why its session start failed, and offers only what can
 * work (KRELL-SIGNAL-20261010). A probe of the failure decides Home's
 * session-failure panel:
 * - no session for this browser: no retry, the routes back and the token
 *   field;
 * - a retry that can work (an unused bootstrap token is on offer): Recover
 *   uses the existing retry, which can redeem it;
 * - Krellbot not answering: Recover re-reads the existing session's CSRF
 *   and, when that fails, reads again why.
 * Settings → This computer shows the same notice for the same finding, and
 * keeps the card it always showed when the finding is not one it names.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { LoopbackSessionProbe } from "../loopbackSession";
import type { PaperClient } from "../features/paper/client";
import type { ResearchClient } from "../features/research/client";
import type { StrategyClient } from "../features/strategies/client";

const loopback = vi.hoisted(() => ({
  ensureLoopbackSession: vi.fn<() => Promise<boolean>>(),
  retryLoopbackSession: vi.fn<() => Promise<boolean>>(),
  probeLoopbackSession: vi.fn<(budgetMs?: number) => Promise<LoopbackSessionProbe | null>>(),
}));
vi.mock("../loopbackSession", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../loopbackSession")>()),
  ...loopback,
}));

const session = vi.hoisted(() => ({
  recoverCsrf: vi.fn<() => Promise<boolean>>(),
  redeemBootstrap: vi.fn<(token: string) => Promise<void>>(),
  redeemReconnectToken: vi.fn<(token: string) => Promise<void>>(),
  issueReconnectToken: vi.fn(() => Promise.reject(new Error("not stubbed"))),
}));
vi.mock("../session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../session")>()),
  ...session,
}));

import { clickShellNav } from "./navTestUtils";
import { WorkstationShell } from "./WorkstationShell";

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

beforeEach(() => {
  loopback.ensureLoopbackSession.mockReset().mockResolvedValue(false);
  loopback.retryLoopbackSession.mockReset();
  loopback.probeLoopbackSession.mockReset();
  session.recoverCsrf.mockReset();
  session.redeemBootstrap.mockReset();
  session.redeemReconnectToken.mockReset();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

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

async function failurePanel(): Promise<HTMLElement> {
  return screen.findByTestId("app-home-session-failure");
}

describe("Home after a failed session start", () => {
  it("offers no retry when this browser has no session, only the routes back", async () => {
    loopback.probeLoopbackSession.mockResolvedValue("no_session");
    renderShell();

    const panel = await failurePanel();
    const notice = within(panel).getByTestId("local-session-notice");
    expect(notice.getAttribute("data-session-problem")).toBe("no_session");
    expect(within(panel).getByTestId("local-session-notice-relaunch")).toBeDefined();
    expect(within(panel).getByTestId("local-session-notice-reconnect")).toBeDefined();
    expect(within(panel).getByTestId("app-home-reconnect-paste")).toBeDefined();
    expect(within(panel).queryByTestId("app-home-recover-session")).toBeNull();
    expect(screen.queryByText(/Start with a free paper strategy/i)).toBeNull();
    expect(loopback.retryLoopbackSession).not.toHaveBeenCalled();
    expect(session.recoverCsrf).not.toHaveBeenCalled();
  });

  it("recovers with the existing retry when an unused bootstrap token is on offer", async () => {
    loopback.probeLoopbackSession.mockResolvedValue("retryable");
    loopback.retryLoopbackSession.mockResolvedValue(true);
    renderShell();

    const panel = await failurePanel();
    expect(within(panel).getByTestId("local-session-notice").getAttribute("data-session-problem")).toBe(
      "unclassified",
    );
    fireEvent.click(within(panel).getByTestId("app-home-recover-session"));
    await waitFor(() => expect(screen.queryByTestId("app-home-session-failure")).toBeNull());
    expect(loopback.retryLoopbackSession).toHaveBeenCalledTimes(1);
    expect(session.recoverCsrf).not.toHaveBeenCalled();
  });

  it("re-reads the existing session when Krellbot was not answering, then reads again why", async () => {
    loopback.probeLoopbackSession
      .mockResolvedValueOnce("unreachable")
      .mockResolvedValueOnce("no_session");
    session.recoverCsrf.mockResolvedValue(false);
    renderShell();

    const panel = await failurePanel();
    expect(within(panel).getByTestId("local-session-notice").getAttribute("data-session-problem")).toBe(
      "unreachable",
    );
    expect(within(panel).queryByTestId("app-home-reconnect-paste")).toBeNull();
    fireEvent.click(within(panel).getByTestId("app-home-recover-session"));

    await waitFor(() =>
      expect(screen.getByTestId("local-session-notice").getAttribute("data-session-problem")).toBe(
        "no_session",
      ),
    );
    expect(session.recoverCsrf).toHaveBeenCalledTimes(1);
    expect(loopback.retryLoopbackSession).not.toHaveBeenCalled();
    expect(loopback.probeLoopbackSession).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("app-home-recover-session")).toBeNull();
  });
});

describe("Settings → This computer after a failed session start", () => {
  async function openThisComputer(): Promise<HTMLElement> {
    await failurePanel();
    clickShellNav("Settings");
    fireEvent.click(screen.getByTestId("settings-nav-computer"));
    return screen.findByTestId("settings-session-failure");
  }

  it("shows Home's notice with no retry when this browser has no session", async () => {
    loopback.probeLoopbackSession.mockResolvedValue("no_session");
    renderShell();

    const card = await openThisComputer();
    expect(within(card).getByTestId("local-session-notice").getAttribute("data-session-problem")).toBe(
      "no_session",
    );
    expect(within(card).getByTestId("local-session-notice-relaunch")).toBeDefined();
    expect(within(card).getByTestId("local-session-notice-reconnect")).toBeDefined();
    expect(within(card).getByTestId("app-home-reconnect-paste")).toBeDefined();
    expect(within(card).queryByRole("button", { name: /recover the local session/i })).toBeNull();
    expect(screen.queryByTestId("settings-recover-session")).toBeNull();
    expect(loopback.retryLoopbackSession).not.toHaveBeenCalled();
    expect(session.recoverCsrf).not.toHaveBeenCalled();
  });

  it("keeps the card it always showed while a retry can work", async () => {
    loopback.probeLoopbackSession.mockResolvedValue("retryable");
    renderShell();

    const card = await openThisComputer();
    expect(within(card).queryByTestId("local-session-notice")).toBeNull();
    expect(within(card).getByTestId("settings-recover-session")).toBeDefined();
    expect(within(card).getByTestId("settings-reconnect-paste")).toBeDefined();
  });
});
