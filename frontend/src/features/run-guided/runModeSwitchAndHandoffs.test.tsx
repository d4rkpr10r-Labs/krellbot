/**
 * The Run page's Guided | Advanced switch inside the shell (M39.12): its
 * default, that it is remembered, and that a hand-off which arrives with its
 * choices made opens Advanced for that visit without changing the stored mode.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperArmDraftSummary, PaperClient } from "../paper/client";
import type { PackLibraryClient } from "../packs/client";
import type { StrategyClient } from "../strategies/client";
import type { LibraryClient } from "../strategies/libraryClient";
import { writeWorkspaceSetupTourState } from "../onboarding/workspaceSetupTourPersistence";
import { WorkstationShell } from "../../shell/WorkstationShell";
import { clickShellNav } from "../../shell/navTestUtils";
import { readRunMode, writeRunMode } from "./runModePersistence";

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

const STARTER_PACK = {
  schema_version: 1,
  id: "starter-dual-ma-crossover",
  label: "Dual MA crossover (educational example)",
  timeframe: "1h",
};

type Engine = {
  profileMode: "standard" | "advanced" | null;
  conversationReads: number;
  armedPaper: boolean;
  /** When set, the profile read waits for this before answering. */
  profileGate?: Promise<void>;
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function stubEngine(engine: Engine): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://127.0.0.1");
      if (url.pathname === "/api/v1/krell/conversation") {
        engine.conversationReads += 1;
        await engine.profileGate;
        return json({
          ok: true,
          effect: "unchanged",
          messages: [],
          profile: { mode: engine.profileMode, answers: {} },
          budget: null,
          connection: null,
        });
      }
      if (url.pathname === "/api/v1/operations") {
        return json({
          schema_version: "1",
          live: {},
          deployments: engine.armedPaper
            ? [{ venue: "kraken", pair: "SUIUSD", pack_id: "trend", pack_version: "1", mode: "paper" }]
            : [],
          alerts: [],
        });
      }
      if (url.pathname === "/api/v1/packs/starters") {
        return json({
          schema_version: "1",
          catalogue_version: "1",
          examples: [
            {
              id: "starter-dual-ma-crossover",
              label: "Dual moving-average crossover",
              description: "Educational example for paper.",
              pack: STARTER_PACK,
            },
          ],
        });
      }
      return json({ ok: false, code: "not_stubbed" }, 404);
    }),
  );
}

function makePaperClient(over: Partial<PaperClient> = {}): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
    arm: vi.fn().mockResolvedValue({ schema_version: "1", code: "armed", ok: true, message: "armed" }),
    ...over,
  };
}

function makeStrategyClient(): StrategyClient {
  return {
    create: vi.fn().mockResolvedValue({ revision_id: "rev-starter", state: "draft", pack: STARTER_PACK, errors: [] }),
    edit: vi.fn(),
    validate: vi.fn().mockResolvedValue({ revision_id: "rev-starter", state: "validated", pack: STARTER_PACK, errors: [] }),
    arm: vi.fn(),
  };
}

const packClient: PackLibraryClient = {
  listInstalled: vi.fn().mockResolvedValue([]),
  redeemActivation: vi.fn(),
};

const libraryClient: LibraryClient = {
  listOwned: vi.fn().mockResolvedValue([]),
  getJson: vi.fn().mockResolvedValue({ revision_id: "rev-trend", state: "validated", bytes: "{}" }),
};

function renderShell(paperClient: PaperClient = makePaperClient()): void {
  render(
    <WorkstationShell
      paperClient={paperClient}
      strategyClient={makeStrategyClient()}
      packClient={packClient}
      libraryClient={libraryClient}
    />,
  );
}

async function bootstrapped(): Promise<void> {
  await waitFor(() => {
    expect(screen.getByTestId("kbot-shell").getAttribute("data-bootstrap-done")).toBe("1");
  });
}

function pressed(name: "Guided" | "Advanced"): boolean {
  const button = within(screen.getByTestId("run-mode-switch")).getByRole("button", { name });
  return button.getAttribute("aria-pressed") === "true";
}

let engine: Engine;

beforeEach(() => {
  window.localStorage.clear();
  engine = { profileMode: null, conversationReads: 0, armedPaper: false };
  stubEngine(engine);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the Run page's Guided | Advanced switch", () => {
  it("opens Guided for a new person, and Advanced still renders the paper status panel", async () => {
    renderShell();
    await bootstrapped();
    clickShellNav("Run");
    expect(await screen.findByTestId("run-guided")).toBeTruthy();
    expect(pressed("Guided")).toBe(true);
    expect(pressed("Advanced")).toBe(false);
    expect(screen.queryByTestId("paper-status-panel")).toBeNull();
    expect(engine.conversationReads).toBe(1);

    fireEvent.click(within(screen.getByTestId("run-mode-switch")).getByRole("button", { name: "Advanced" }));
    expect(await screen.findByTestId("paper-status-panel")).toBeTruthy();
    expect(screen.queryByTestId("run-guided")).toBeNull();
    expect(pressed("Advanced")).toBe(true);
    expect(readRunMode()).toBe("advanced");
  });

  it("shows a neutral subtitle and no mode while Krell's profile is being read", async () => {
    let release: () => void = () => undefined;
    engine.profileGate = new Promise<void>((resolve) => {
      release = resolve;
    });
    renderShell();
    await bootstrapped();
    clickShellNav("Run");
    expect(await screen.findByTestId("run-mode-pending")).toBeTruthy();
    expect(screen.getByText("Start, watch and stop paper runs with pretend money.")).toBeTruthy();
    expect(screen.queryByText(/one step at a time/)).toBeNull();
    expect(screen.queryByText(/watch last runs/)).toBeNull();
    expect(pressed("Guided")).toBe(false);
    expect(pressed("Advanced")).toBe(false);
    await act(async () => {
      release();
    });
    expect(await screen.findByTestId("run-guided")).toBeTruthy();
    expect(screen.getByText(/one step at a time/)).toBeTruthy();
  });

  it("opens Advanced when Krell's profile is advanced, without storing it", async () => {
    engine.profileMode = "advanced";
    renderShell();
    await bootstrapped();
    clickShellNav("Run");
    expect(await screen.findByTestId("paper-status-panel")).toBeTruthy();
    expect(pressed("Advanced")).toBe(true);
    expect(readRunMode()).toBeNull();
  });

  it("remembers the choice across a reload, and reads no profile once one is stored", async () => {
    renderShell();
    await bootstrapped();
    clickShellNav("Run");
    await screen.findByTestId("run-guided");
    fireEvent.click(within(screen.getByTestId("run-mode-switch")).getByRole("button", { name: "Advanced" }));
    await screen.findByTestId("paper-status-panel");
    cleanup();

    engine.conversationReads = 0;
    renderShell();
    await bootstrapped();
    clickShellNav("Run");
    expect(await screen.findByTestId("paper-status-panel")).toBeTruthy();
    expect(pressed("Advanced")).toBe(true);

    fireEvent.click(within(screen.getByTestId("run-mode-switch")).getByRole("button", { name: "Guided" }));
    expect(await screen.findByTestId("run-guided")).toBeTruthy();
    cleanup();

    renderShell();
    await bootstrapped();
    clickShellNav("Run");
    expect(await screen.findByTestId("run-guided")).toBeTruthy();
    expect(engine.conversationReads).toBe(0);
  });
});

describe("hand-offs that arrive with their choices made", () => {
  it("the home starter hand-off opens Advanced for that visit and keeps the stored mode", async () => {
    writeRunMode("guided");
    renderShell();
    await bootstrapped();
    fireEvent.click(screen.getByTestId("app-home-cta-paper"));
    const starter = await screen.findByTestId("starter-picker-item-starter-dual-ma-crossover");
    fireEvent.click(within(starter).getByRole("button"));

    expect(await screen.findByTestId("paper-status-panel")).toBeTruthy();
    expect(screen.queryByTestId("run-guided")).toBeNull();
    expect(pressed("Advanced")).toBe(true);
    expect(readRunMode()).toBe("guided");

    clickShellNav("Workspace");
    clickShellNav("Run");
    expect(await screen.findByTestId("run-guided")).toBeTruthy();
    expect(readRunMode()).toBe("guided");
  });

  it("the setup tour's one-click paper start opens Advanced for that visit and keeps the stored mode", async () => {
    writeRunMode("guided");
    writeWorkspaceSetupTourState({ status: "active", stepId: "run" });
    const paperClient = makePaperClient();
    renderShell(paperClient);
    await bootstrapped();
    // The tour shows Run on its own; choosing Guided there is the person's choice.
    fireEvent.click(
      within(await screen.findByTestId("run-mode-switch")).getByRole("button", { name: "Guided" }),
    );
    expect(await screen.findByTestId("run-guided")).toBeTruthy();

    const start = screen.getByTestId("workspace-setup-tour-next");
    expect(start.textContent).toBe("Start paper run");
    await act(async () => {
      fireEvent.click(start);
    });
    await waitFor(() => {
      expect(paperClient.arm).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByTestId("paper-status-panel")).toBeTruthy();
    expect(pressed("Advanced")).toBe(true);
    expect(readRunMode()).toBe("guided");

    clickShellNav("Workspace");
    clickShellNav("Run");
    expect(await screen.findByTestId("run-guided")).toBeTruthy();
  });

  it("a fleet market link opens Advanced for that visit and keeps the stored mode", async () => {
    writeRunMode("guided");
    window.history.replaceState(null, "", "/?view=workstation&venue=kraken&pair=SUIUSD");
    renderShell();
    await bootstrapped();
    expect(await screen.findByTestId("paper-status-panel")).toBeTruthy();
    expect(pressed("Advanced")).toBe(true);
    expect(readRunMode()).toBe("guided");
  });

  it("Home's Open paper run opens Advanced for that visit and keeps the stored mode", async () => {
    writeRunMode("guided");
    engine.armedPaper = true;
    renderShell();
    await bootstrapped();
    await waitFor(() => {
      expect(screen.getByTestId("app-home-cta-paper").textContent).toBe("Open paper run");
    });
    fireEvent.click(screen.getByTestId("app-home-cta-paper"));
    expect(await screen.findByTestId("paper-status-panel")).toBeTruthy();
    expect(pressed("Advanced")).toBe(true);
    expect(readRunMode()).toBe("guided");
  });

  it("Guided's rehearsal pointer opens Advanced, where the rehearsal lives, for that visit only", async () => {
    writeRunMode("guided");
    renderShell();
    await bootstrapped();
    clickShellNav("Run");
    const pointer = await screen.findByTestId("run-guided-rehearsal");
    fireEvent.click(within(pointer).getByRole("button", { name: "Show it in Advanced" }));
    expect(await screen.findByTestId("paper-rehearsal-disclosure")).toBeTruthy();
    expect(pressed("Advanced")).toBe(true);
    expect(readRunMode()).toBe("guided");
  });

  it("watching a running paper run from Guided opens Advanced for that visit only", async () => {
    writeRunMode("guided");
    engine.armedPaper = true;
    renderShell();
    await bootstrapped();
    clickShellNav("Run");
    const note = await screen.findByTestId("run-guided-running");
    fireEvent.click(within(note).getByRole("link", { name: "See every detail in Advanced" }));
    expect(await screen.findByTestId("paper-status-panel")).toBeTruthy();
    expect(pressed("Advanced")).toBe(true);
    expect(readRunMode()).toBe("guided");

    clickShellNav("Workspace");
    clickShellNav("Run");
    expect(await screen.findByTestId("run-guided")).toBeTruthy();
  });
});
