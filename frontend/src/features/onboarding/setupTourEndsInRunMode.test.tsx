/**
 * The setup tour points at the Advanced paper controls while it runs. When
 * it ends on Run (Done, or Skip tour), Run goes back to the person's own
 * mode (M39.12): Guided when Guided is their mode, Advanced when they chose
 * Advanced. Ending the tour never stores a mode for them.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperArmDraftSummary, PaperClient } from "../paper/client";
import type { PackLibraryClient } from "../packs/client";
import type { StrategyClient } from "../strategies/client";
import type { LibraryClient } from "../strategies/libraryClient";
import { readRunMode, writeRunMode } from "../run-guided/runModePersistence";
import { WorkstationShell } from "../../shell/WorkstationShell";
import {
  readWorkspaceSetupTourState,
  writeWorkspaceSetupTourState,
  type WorkspaceSetupTourStepId,
} from "./workspaceSetupTourPersistence";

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

vi.mock("../../session", () => ({
  redeemBootstrap: (): Promise<void> => Promise.resolve(),
  recoverCsrf: (): Promise<boolean> => Promise.resolve(true),
  getCsrf: (): string => "csrf-test",
  issueReconnectToken: (): Promise<never> => Promise.reject(new Error("not stubbed")),
  redeemReconnectToken: (): Promise<void> => Promise.resolve(),
}));

const DRAFT: PaperArmDraftSummary = {
  revision_id: "rev-trend",
  strategy_id: "trend",
  state: "validated",
  runnable: true,
  label: "Trend follow",
  pair: "SUIUSD",
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
  timeframe: "1h",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** A paper run is going, and Krell's profile is `profileMode`. */
function stubEngine(profileMode: "standard" | "advanced" | null): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://127.0.0.1");
      if (url.pathname === "/api/v1/krell/conversation") {
        return json({
          ok: true,
          effect: "unchanged",
          messages: [],
          profile: { mode: profileMode, answers: {} },
          budget: null,
          connection: null,
        });
      }
      if (url.pathname === "/api/v1/operations") {
        return json({
          schema_version: "1",
          live: {},
          deployments: [
            { venue: "kraken", pair: "SUIUSD", pack_id: "trend", pack_version: "1", mode: "paper" },
          ],
          alerts: [],
        });
      }
      return json({ ok: false, code: "not_stubbed" }, 404);
    }),
  );
}

function paperClient(): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue({
      schema_version: "1",
      armed: true,
      mode: "paper",
      entries_paused: false,
      venue: "kraken",
      pair: "SUIUSD",
      pack_id: "trend",
    }),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
    arm: vi.fn(),
  };
}

function strategyClient(): StrategyClient {
  return { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
}

const packClient: PackLibraryClient = {
  listInstalled: vi.fn().mockResolvedValue([]),
  redeemActivation: vi.fn(),
};

const libraryClient: LibraryClient = {
  listOwned: vi.fn().mockResolvedValue([]),
  getJson: vi.fn().mockResolvedValue({ revision_id: "rev-trend", state: "validated", bytes: "{}" }),
};

/** Open the shell with the tour on `stepId`, which shows Run in Advanced. */
async function openTourOnRun(stepId: WorkspaceSetupTourStepId): Promise<void> {
  writeWorkspaceSetupTourState({ status: "active", stepId });
  render(
    <WorkstationShell
      paperClient={paperClient()}
      strategyClient={strategyClient()}
      packClient={packClient}
      libraryClient={libraryClient}
    />,
  );
  await waitFor(() => {
    expect(screen.getByTestId("kbot-shell").getAttribute("data-bootstrap-done")).toBe("1");
  });
  expect(await screen.findByTestId("paper-status-panel")).toBeTruthy();
  expect(pressed("Advanced")).toBe(true);
  expect(screen.getByTestId("workspace-setup-tour").getAttribute("data-setup-step")).toBe(stepId);
}

function pressed(name: "Guided" | "Advanced"): boolean {
  const button = within(screen.getByTestId("run-mode-switch")).getByRole("button", { name });
  return button.getAttribute("aria-pressed") === "true";
}

async function finishTour(): Promise<void> {
  const done = screen.getByTestId("workspace-setup-tour-next");
  await waitFor(() => {
    expect(done.textContent).toBe("Done");
  });
  await act(async () => {
    fireEvent.click(done);
  });
  expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the setup tour ends where the person was going", () => {
  it("Done shows Guided Run to a new person and stores no mode", async () => {
    stubEngine(null);
    await openTourOnRun("run");
    await finishTour();

    expect(await screen.findByTestId("run-guided")).toBeTruthy();
    expect(screen.queryByTestId("paper-status-panel")).toBeNull();
    expect(pressed("Guided")).toBe(true);
    expect(readRunMode()).toBeNull();
    expect(readWorkspaceSetupTourState().status).toBe("completed");
  });

  it("Done shows Guided Run when Guided is the stored mode", async () => {
    writeRunMode("guided");
    stubEngine("advanced");
    await openTourOnRun("run");
    await finishTour();

    expect(await screen.findByTestId("run-guided")).toBeTruthy();
    expect(pressed("Guided")).toBe(true);
    expect(readRunMode()).toBe("guided");
  });

  it("Done keeps Advanced Run when the person chose Advanced", async () => {
    writeRunMode("advanced");
    stubEngine(null);
    await openTourOnRun("run");
    await finishTour();

    expect(screen.getByTestId("paper-status-panel")).toBeTruthy();
    expect(screen.queryByTestId("run-guided")).toBeNull();
    expect(pressed("Advanced")).toBe(true);
    expect(readRunMode()).toBe("advanced");
  });

  it("Skip tour on a Run step also shows the person's own mode", async () => {
    stubEngine(null);
    await openTourOnRun("strategy");
    await act(async () => {
      fireEvent.click(screen.getByTestId("workspace-setup-tour-skip"));
    });
    expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();

    expect(await screen.findByTestId("run-guided")).toBeTruthy();
    expect(pressed("Guided")).toBe(true);
    expect(readRunMode()).toBeNull();
    expect(readWorkspaceSetupTourState().status).toBe("skipped");
  });
});
