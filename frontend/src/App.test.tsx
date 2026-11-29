import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { writeFirstRunWizardState } from "./features/onboarding/FirstRunWizard";
import { chooseAdvancedRunMode } from "./features/run-guided/runModeTestUtils";
import type { PaperClient } from "./features/paper/client";
import type {
  ResearchClient,
  StoredResult,
} from "./features/research/client";
import type {
  Pack as StrategyPack,
  StrategyClient,
} from "./features/strategies/client";
import { WorkstationShell } from "./shell/WorkstationShell";
import { clickShellNav } from "./shell/navTestUtils";

afterEach(cleanup);

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver =
      ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

/** App shell suites exercise post-wizard IA; cold-open gate is pinned elsewhere. */
beforeEach(() => {
  writeFirstRunWizardState({
    status: "skipped",
    stepId: "welcome",
    selectedStarterId: null,
  });
});

function makePaperClient(
  overrides: Partial<PaperClient> = {},
): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue({
      schema_version: "1",
      armed: false,
    }),
    pauseEntries: vi.fn().mockResolvedValue({
      schema_version: "1",
      code: "entries_paused",
      ok: true,
    }),
    resumeEntries: vi.fn().mockResolvedValue({
      schema_version: "1",
      code: "entries_resumed",
      ok: true,
    }),
    disarm: vi.fn().mockResolvedValue({
      schema_version: "1",
      code: "disarmed",
      ok: true,
    }),
    ...overrides,
  };
}

function makeResearchClient(
  overrides: Partial<ResearchClient> = {},
): ResearchClient {
  const blob = new Blob(['{"ok":true}'], { type: "application/json" });
  const download = {
    ok: true,
    status: 200,
    blob: vi.fn().mockResolvedValue(blob),
  } as unknown as Response;
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-research-1", state: "queued" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(null),
    getJob: vi.fn().mockResolvedValue({
      id: "job-research-1",
      state: "succeeded",
    }),
    getResultDownload: vi.fn().mockResolvedValue(download),
    ...overrides,
  };
}

function makeStrategyClient(
  overrides: Partial<StrategyClient> = {},
): StrategyClient {
  return {
    create: vi.fn().mockImplementation(async (pack: StrategyPack) => ({
      revision_id: "rev-research-1",
      state: "draft" as const,
      pack,
      errors: [],
      outcome: "created" as const,
    })),
    edit: vi.fn().mockImplementation(
      async (_parent: string, pack: StrategyPack) => ({
        revision_id: "rev-research-2",
        state: "draft" as const,
        pack,
        errors: [],
        outcome: "created" as const,
      }),
    ),
    validate: vi.fn().mockImplementation(
      async (revision_id: string) => ({
        revision_id,
        state: "validated" as const,
        pack: {},
        errors: [],
      }),
    ),
    arm: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

function makeSavedPack(): StrategyPack {
  return {
    id: "trend-follow",
    timeframe: "1h",
    indicators: { sma20: { fn: "sma" } },
    entry: ["close", ">", "sma20"],
    exit: ["close", "<", "sma20"],
  };
}

async function savePackViaStrategies(): Promise<void> {
  clickShellNav("Strategies");
  fireEvent.change(screen.getByLabelText(/raw json/i), {
    target: { value: JSON.stringify(makeSavedPack()) },
  });
  fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
  await screen.findByTestId("editor-revision-id");
}

const sampleStoredResult: StoredResult = {
  legacy_receipt: {
    equity: 123.45,
    max_drawdown: -8.5,
    fee_bps: 40,
    trades: [
      { side: "buy", qty: 1 },
      { side: "sell", qty: 1 },
      { side: "buy", qty: 1 },
    ],
    data_manifest_sha256: "deadbeef",
  },
  trace: [
    {
      bar_ts: 1000,
      input: { ts_ms: 1000, open: 1, high: 1, low: 1, close: 1.5, volume: 0 },
      conditions: [{ path: ".all[0]", outcome: true }],
    },
    {
      bar_ts: 2000,
      input: { ts_ms: 2000, open: 1.6, high: 1.7, low: 1.55, close: 1.65, volume: 0 },
      conditions: [{ path: ".any[0]", outcome: false }],
    },
    {
      bar_ts: 3000,
      input: { ts_ms: 3000, open: 1.7, high: 1.75, low: 1.6, close: 1.72, volume: 0 },
      conditions: [{ path: ".any[0]", outcome: true }],
    },
  ],
};

function fillResearchInputs(): void {
  fireEvent.change(screen.getByLabelText(/dataset path/i), {
    target: { value: "fixtures/synthetic.csv" },
  });
  fireEvent.change(screen.getByLabelText(/pack path/i), {
    target: { value: "fixtures/pack.json" },
  });
  fireEvent.change(screen.getByLabelText(/fee basis points/i), {
    target: { value: "40" },
  });
  fireEvent.change(screen.getByLabelText(/^from$/i), {
    target: { value: "0" },
  });
  fireEvent.change(screen.getByLabelText(/^to$/i), {
    target: { value: "1000" },
  });
  fireEvent.change(screen.getByLabelText(/holdout from/i), {
    target: { value: "1100" },
  });
  fireEvent.change(screen.getByLabelText(/holdout to/i), {
    target: { value: "1200" },
  });
}

async function runResearchToCompletion(): Promise<void> {
  fireEvent.click(screen.getByTestId("research-run"));
  await screen.findByTestId("research-job-id");
  await waitFor(() => {
    expect(screen.queryByTestId("research-result")).not.toBeNull();
  });
}

describe("App shell", () => {
  it("renders the beginner AppHome front door", () => {
    render(<App />);
    expect(screen.getByText("Paper trading on this computer")).toBeDefined();
    expect(
      screen.getByRole("button", { name: /Start with a free paper strategy/i }),
    ).toBeDefined();
  });

  it("renders the Run pagehead from Workspace", () => {
    render(<App />);
    clickShellNav("Run");
    expect(screen.getByRole("heading", { name: "Run" })).toBeDefined();
  });

  it("renders the live-orders unavailable status", () => {
    render(<App />);
    expect(screen.getByText("Live orders unavailable")).toBeDefined();
  });
});

describe("App status strip", () => {
  it("exposes the Paper mode badge inside the status strip", () => {
    render(<App />);
    const strip = screen.getByRole("region", { name: /status/i });
    expect(strip.textContent).toMatch(/Paper/);
  });

  it("exposes the live-orders sentence inside the status strip", () => {
    render(<App />);
    const strip = screen.getByRole("region", { name: /status/i });
    expect(strip.textContent).toMatch(/Live orders unavailable/);
  });
});

describe("App navigation", () => {
  it("renders in-app controls for Workstation, Strategies, and Research", () => {
    render(<App />);
    const nav = screen.getByRole("navigation", { name: /workstation navigation/i });
    expect(nav.querySelector("a")).toBeNull();
    const buttons = nav.querySelectorAll("button");
    const labels = Array.from(buttons).map((b) => b.textContent?.trim());
    expect(labels).toEqual(
      expect.arrayContaining(["Run", "Strategies", "Packs", "More"]),
    );
    fireEvent.click(screen.getByTestId("kbot-nav-more-toggle"));
    const openLabels = Array.from(
      screen.getByRole("navigation", { name: /workstation navigation/i }).querySelectorAll("button"),
    ).map((b) => b.textContent?.trim());
    expect(openLabels).toEqual(
      expect.arrayContaining(["Research", "Strategy studio", "Operations", "Deploy"]),
    );
  });
});

describe("App inspector", () => {
  it("omits the idle inspector aside on Run until a deployment, position, or alert is selected", () => {
    render(<App />);
    clickShellNav("Run");
    expect(screen.queryByTestId("inspector-root")).toBeNull();
  });
});

describe("App jobs drawer", () => {
  it("opens a drawer labelled 'Jobs' with the 'No jobs' empty state", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ jobs: [] }),
      }),
    );
    render(<App />);
    expect(screen.queryByRole("dialog", { name: "Jobs" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /jobs/i }));
    const drawer = screen.getByRole("dialog", { name: "Jobs" });
    expect(await screen.findByText("No jobs")).toBeTruthy();
    expect(drawer.textContent).toMatch(/No jobs/);
    vi.unstubAllGlobals();
  });
});

describe("App command palette", () => {
  it("opens on Control+K, focuses its input, and does not submit a command", () => {
    render(<App />);
    expect(screen.queryByRole("dialog", { name: /command palette/i })).toBeNull();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const dialog = screen.getByRole("dialog", { name: /command palette/i });
    const input = dialog.querySelector("input");
    expect(input).not.toBeNull();
    expect(document.activeElement).toBe(input);
    expect((input as HTMLInputElement).value).toBe("");
  });

  it("opens on Meta+K and focuses its input", () => {
    render(<App />);
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    const dialog = screen.getByRole("dialog", { name: /command palette/i });
    const input = dialog.querySelector("input");
    expect(document.activeElement).toBe(input);
  });

  it("closes on Escape and returns focus to the previously focused element", () => {
    render(<App />);
    const trigger = screen.getByRole("button", { name: /jobs/i });
    trigger.focus();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = screen
      .getByRole("dialog", { name: /command palette/i })
      .querySelector("input");
    expect(document.activeElement).toBe(input);
    fireEvent.keyDown(input as HTMLInputElement, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: /command palette/i })).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });
});

describe("App view routing", () => {
  it("starts on Home and opens Workstation cleanly without an idle inspector", () => {
    render(<App />);
    expect(screen.getByTestId("app-home")).toBeDefined();
    clickShellNav("Run");
    expect(screen.getByRole("heading", { name: "Run" })).toBeDefined();
    expect(screen.queryByTestId("inspector-root")).toBeNull();
  });

  it("does not render the strategy editor before Strategies is selected", () => {
    render(<App />);
    expect(
      screen.queryByRole("region", { name: /strategy editor/i }),
    ).toBeNull();
  });

  it("choosing Strategies shows the strategy editor and hides the workstation heading", () => {
    render(<App />);
    clickShellNav("Strategies");
    const editor = screen.getByRole("region", { name: /strategy editor/i });
    expect(editor).toBeDefined();
    expect(editor.textContent).toMatch(/Label/);
    expect(editor.textContent).toMatch(/Raw JSON/);
    expect(screen.queryByRole("heading", { name: "Run" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Inspector" })).toBeNull();
  });

  it("choosing Workstation after Strategies shows the paper workstation again", () => {
    render(<App />);
    clickShellNav("Strategies");
    expect(
      screen.getByRole("region", { name: /strategy editor/i }),
    ).toBeDefined();
    clickShellNav("Run");
    expect(screen.getByRole("heading", { name: "Run" })).toBeDefined();
    expect(
      screen.queryByRole("region", { name: /strategy editor/i }),
    ).toBeNull();
  });

  it("choosing Research shows the research run form", () => {
    render(<App />);
    clickShellNav("Research");
    expect(screen.getByLabelText(/dataset path/i)).toBeDefined();
    expect(screen.getByLabelText(/fee basis points/i)).toBeDefined();
    expect(screen.getByLabelText(/^from$/i)).toBeDefined();
    expect(screen.getByLabelText(/^to$/i)).toBeDefined();
    expect(screen.getByTestId("research-run")).toBeDefined();
    expect(screen.queryByRole("button", { name: /synthetic fixture/i })).toBeNull();
  });

  it("choosing Research hides the workstation heading", () => {
    render(<App />);
    clickShellNav("Research");
    expect(screen.queryByRole("heading", { name: "Run" })).toBeNull();
  });

  it("choosing Workstation after Research shows the paper workstation again", () => {
    render(<App />);
    clickShellNav("Research");
    expect(screen.getByLabelText(/dataset path/i)).toBeDefined();
    clickShellNav("Run");
    expect(screen.getByRole("heading", { name: "Run" })).toBeDefined();
    expect(screen.queryByLabelText(/dataset path/i)).toBeNull();
  });
});

describe("App paper controls (NS10b)", () => {
  it("renders the Paper controls region on the workstation view with a no-armed-pack fallback", async () => {
    chooseAdvancedRunMode();
    const paperClient = makePaperClient();
    render(<WorkstationShell paperClient={paperClient} />);
    clickShellNav("Run");
    const panel = await screen.findByTestId("paper-status-panel");
    expect(panel.textContent).toMatch(/Paper status/);
    // Await the confirmed unarmed response; the initial pending state must
    // not claim anything about armed state.
    expect(await screen.findByTestId("paper-status-empty")).toBeDefined();
    expect(panel.textContent).toMatch(/Start a paper run with the strategy you picked/);
    // No controls while not armed.
    expect(screen.queryByRole("button", { name: /pause new buys/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /resume new buys/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^stop paper run$/i })).toBeNull();
  });

  it("shows pause / resume / stop paper run when status says armed", async () => {
    chooseAdvancedRunMode();
    const paperClient = makePaperClient({
      getStatus: vi.fn().mockResolvedValue({
        schema_version: "1",
        armed: true,
        venue: "kraken",
        pair: "SUIUSD",
        entries_paused: false,
        mode: "paper",
        pack_id: "trend-follow",
      }),
    });
    render(<WorkstationShell paperClient={paperClient} />);
    clickShellNav("Run");
    expect(
      await screen.findByRole("button", { name: /pause new buys/i }),
    ).toBeDefined();
    expect(
      await screen.findByRole("button", { name: /resume new buys/i }),
    ).toBeDefined();
    expect(
      await screen.findByRole("button", { name: /^stop paper run$/i }),
    ).toBeDefined();
    expect(screen.getByTestId("paper-status-entries").textContent).toMatch(
      /Entries active/,
    );
  });

  it("hides the controls on the Strategies and Research views", () => {
    const paperClient = makePaperClient();
    render(<WorkstationShell paperClient={paperClient} />);
    clickShellNav("Strategies");
    expect(screen.queryByTestId("paper-status-panel")).toBeNull();
    clickShellNav("Research");
    expect(screen.queryByTestId("paper-status-panel")).toBeNull();
  });

  it("does not expose any button whose name includes 'Live'", async () => {
    chooseAdvancedRunMode();
    const paperClient = makePaperClient({
      getStatus: vi.fn().mockResolvedValue({
        schema_version: "1",
        armed: true,
        venue: "kraken",
        pair: "SUIUSD",
        entries_paused: false,
        mode: "paper",
        pack_id: "trend-follow",
      }),
    });
    render(<WorkstationShell paperClient={paperClient} />);
    clickShellNav("Run");
    const panel = await screen.findByTestId("paper-status-panel");
    const buttons = panel.querySelectorAll("button");
    for (const btn of Array.from(buttons)) {
      expect(btn.textContent ?? "").not.toMatch(/Live/);
    }
    // And the status strip's "Live orders unavailable" sentence stays
    // in its existing region — no live-order control ever replaces it.
    const strip = screen.getByRole("region", { name: "Status" });
    expect(strip.textContent).toMatch(/Live orders unavailable/);
  });

  it("shows 'Entries paused' after a successful pause click", async () => {
    chooseAdvancedRunMode();
    const paperClient = makePaperClient({
      getStatus: vi
        .fn()
        .mockResolvedValueOnce({
          schema_version: "1",
          armed: true,
          venue: "kraken",
          pair: "SUIUSD",
          entries_paused: false,
          mode: "paper",
          pack_id: "trend-follow",
        })
        .mockResolvedValueOnce({
          schema_version: "1",
          armed: true,
          venue: "kraken",
          pair: "SUIUSD",
          entries_paused: true,
          mode: "paper",
          pack_id: "trend-follow",
        }),
      pauseEntries: vi.fn().mockResolvedValue({
        schema_version: "1",
        code: "entries_paused",
        ok: true,
      }),
    });
    render(<WorkstationShell paperClient={paperClient} />);
    clickShellNav("Run");
    const pause = await screen.findByRole("button", { name: /pause new buys/i });
    fireEvent.click(pause);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByTestId("paper-status-entries").textContent).toMatch(
      /Entries paused/,
    );
    expect(paperClient.pauseEntries).toHaveBeenCalledWith("kraken", "SUIUSD");
  });

  it("shows 'Entries active' after a successful resume click", async () => {
    chooseAdvancedRunMode();
    const paperClient = makePaperClient({
      getStatus: vi
        .fn()
        .mockResolvedValueOnce({
          schema_version: "1",
          armed: true,
          venue: "kraken",
          pair: "SUIUSD",
          entries_paused: true,
          mode: "paper",
          pack_id: "trend-follow",
        })
        .mockResolvedValueOnce({
          schema_version: "1",
          armed: true,
          venue: "kraken",
          pair: "SUIUSD",
          entries_paused: false,
          mode: "paper",
          pack_id: "trend-follow",
        }),
      resumeEntries: vi.fn().mockResolvedValue({
        schema_version: "1",
        code: "entries_resumed",
        ok: true,
      }),
    });
    render(<WorkstationShell paperClient={paperClient} />);
    clickShellNav("Run");
    const resume = await screen.findByRole("button", { name: /resume new buys/i });
    fireEvent.click(resume);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByTestId("paper-status-entries").textContent).toMatch(
      /Entries active/,
    );
    expect(paperClient.resumeEntries).toHaveBeenCalledWith("kraken", "SUIUSD");
  });
});

describe("App research navigation lifecycle (research mode)", () => {
  it("keeps research visible and preserves inputs after a page-cache restore", () => {
    render(
      <WorkstationShell
        paperClient={makePaperClient()}
        researchClient={makeResearchClient()}
        strategyClient={makeStrategyClient()}
      />,
    );
    clickShellNav("Research");
    fireEvent.change(screen.getByLabelText(/dataset path/i), {
      target: { value: "fixtures/cached.csv" },
    });

    fireEvent(window, new PageTransitionEvent("pagehide", { persisted: true }));
    fireEvent(window, new PageTransitionEvent("pageshow", { persisted: true }));

    expect(
      (screen.getByLabelText(/dataset path/i) as HTMLInputElement).value,
    ).toBe("fixtures/cached.csv");
  });

  it("mounts research lazily and removes inactive research controls from the document", () => {
    const research = makeResearchClient();
    render(
      <WorkstationShell
        paperClient={makePaperClient()}
        researchClient={research}
        strategyClient={makeStrategyClient()}
      />,
    );
    expect(research.submitRun).not.toHaveBeenCalled();
    expect(screen.queryByLabelText(/dataset path/i)).toBeNull();
    expect(screen.queryByLabelText(/fee basis points/i)).toBeNull();
    expect(screen.queryByLabelText(/holdout from/i)).toBeNull();
    expect(screen.queryByLabelText(/holdout to/i)).toBeNull();
    expect(screen.queryByLabelText(/pack path/i)).toBeNull();
    expect(screen.queryByLabelText(/^from$/i)).toBeNull();
    expect(screen.queryByLabelText(/^to$/i)).toBeNull();
    expect(screen.queryByTestId("research-run")).toBeNull();

    clickShellNav("Research");
    expect(screen.queryByLabelText(/dataset path/i)).not.toBeNull();

    clickShellNav("Strategy studio");
    expect(screen.queryByLabelText(/dataset path/i)).toBeNull();
    expect(screen.queryByLabelText(/fee basis points/i)).toBeNull();
    expect(screen.queryByLabelText(/holdout from/i)).toBeNull();
    expect(screen.queryByLabelText(/holdout to/i)).toBeNull();
    expect(screen.queryByLabelText(/pack path/i)).toBeNull();
    expect(screen.queryByLabelText(/^from$/i)).toBeNull();
    expect(screen.queryByLabelText(/^to$/i)).toBeNull();
    expect(screen.queryByTestId("research-run")).toBeNull();

    // Studio still works after leaving Research.
    expect(screen.queryByTestId("studio-connection-count")).not.toBeNull();

    // Strategies still works after leaving Research.
    clickShellNav("Strategies");
    expect(screen.getByLabelText(/raw json/i)).toBeDefined();
    expect(screen.getByLabelText(/label/i)).toBeDefined();
  });

  it("preserves research inputs result selection and refusal across navigation", async () => {
    const research = makeResearchClient();
    let completed = false;
    const jobId = "job-research-1";
    research.submitRun = vi.fn().mockImplementation(async () => {
      return { id: jobId, state: "queued" };
    });
    research.getJob = vi.fn().mockImplementation(async () => {
      if (!completed) {
        return { id: jobId, state: "running" };
      }
      return { id: jobId, state: "succeeded" };
    });
    research.getResult = vi.fn().mockImplementation(async () => {
      if (!completed) {
        return null;
      }
      return sampleStoredResult;
    });

    render(
      <WorkstationShell
        paperClient={makePaperClient()}
        researchClient={research}
        strategyClient={makeStrategyClient()}
      />,
    );
    await savePackViaStrategies();

    clickShellNav("Research");
    expect(screen.queryByTestId("research-revision")).not.toBeNull();

    fillResearchInputs();
    // Complete the first research request by flipping the polling
    // backend to succeeded once the job id has been issued.
    fireEvent.click(screen.getByTestId("research-run"));
    await screen.findByTestId("research-job-id");
    completed = true;
    await waitFor(() => {
      expect(screen.queryByTestId("research-result")).not.toBeNull();
    });
    fireEvent.change(screen.getByLabelText(/holdout from/i), {
      target: { value: "" },
    });
    fireEvent.change(screen.getByLabelText(/holdout to/i), {
      target: { value: "1200" },
    });
    fireEvent.click(screen.getByTestId("research-run"));
    const refusal = await screen.findByRole("alert");
    expect(refusal.textContent).toMatch(/holdout bounds must both be set/);
    expect(research.submitRun).toHaveBeenCalledTimes(1);

    // Restore holdouts and select a trace bar before navigating away.
    fireEvent.change(screen.getByLabelText(/holdout from/i), {
      target: { value: "1100" },
    });
    fireEvent.change(screen.getByLabelText(/holdout to/i), {
      target: { value: "1200" },
    });
    fireEvent.click(screen.getByTestId("research-result"));
    const traceButtons = await screen.findAllByRole("button", {
      name: /^[0-9]+$/,
    });
    // Select the second bar (ts=2000) to exercise non-default selection.
    fireEvent.click(traceButtons[1]);
    expect(traceButtons[1].getAttribute("aria-pressed")).toBe("true");

    // Navigate Research → Studio → Strategies → Research.
    clickShellNav("Strategy studio");
    clickShellNav("Strategies");
    clickShellNav("Research");

    expect(
      (screen.getByLabelText(/dataset path/i) as HTMLInputElement).value,
    ).toBe("fixtures/synthetic.csv");
    expect(
      (screen.getByLabelText(/pack path/i) as HTMLInputElement).value,
    ).toBe("fixtures/pack.json");
    expect(
      (screen.getByLabelText(/fee basis points/i) as HTMLInputElement).value,
    ).toBe("40");
    expect(
      (screen.getByLabelText(/^from$/i) as HTMLInputElement).value,
    ).toBe("0");
    expect(
      (screen.getByLabelText(/^to$/i) as HTMLInputElement).value,
    ).toBe("1000");
    expect(
      (screen.getByLabelText(/holdout from/i) as HTMLInputElement).value,
    ).toBe("1100");
    expect(
      (screen.getByLabelText(/holdout to/i) as HTMLInputElement).value,
    ).toBe("1200");
    expect(screen.getByTestId("research-job-id").textContent).toMatch(
      new RegExp(jobId),
    );
    expect(screen.queryByTestId("research-result")).not.toBeNull();
    const restoredTraceButtons = screen.getAllByRole("button", {
      name: /^[0-9]+$/,
    });
    const restoredBar = restoredTraceButtons.find(
      (b) => b.getAttribute("aria-pressed") === "true",
    );
    expect(restoredBar).toBeDefined();
    expect(restoredBar?.textContent).toBe("2000");
    expect(research.submitRun).toHaveBeenCalledTimes(1);
  });

  it("preserves a pending research request and its eventual result on return", async () => {
    const research = makeResearchClient();
    let pending = true;
    const jobId = "job-pending";
    research.submitRun = vi.fn().mockImplementation(async () => {
      return { id: jobId, state: "queued" };
    });
    research.getJob = vi.fn().mockImplementation(async () => {
      if (pending) {
        return { id: jobId, state: "running" };
      }
      return { id: jobId, state: "succeeded" };
    });
    research.getResult = vi.fn().mockImplementation(async () => {
      if (pending) {
        return null;
      }
      return sampleStoredResult;
    });

    render(
      <WorkstationShell
        paperClient={makePaperClient()}
        researchClient={research}
        strategyClient={makeStrategyClient()}
      />,
    );
    await savePackViaStrategies();

    clickShellNav("Research");
    fillResearchInputs();
    fireEvent.click(screen.getByTestId("research-run"));
    await screen.findByTestId("research-job-id");
    expect(research.submitRun).toHaveBeenCalledTimes(1);
    // While the request is still pending, no result is rendered.
    expect(screen.queryByTestId("research-result")).toBeNull();

    // Leave Research while the request is still pending.
    clickShellNav("Strategy studio");
    expect(screen.queryByTestId("research-job-id")).toBeNull();
    expect(screen.queryByTestId("research-result")).toBeNull();

    // The eventual result arrives while Research is detached.
    pending = false;
    await new Promise((resolve) => setTimeout(resolve, 0));

    clickShellNav("Research");
    await waitFor(() => {
      expect(screen.queryByTestId("research-result")).not.toBeNull();
    });
    expect(screen.getByTestId("research-job-id").textContent).toMatch(
      new RegExp(jobId),
    );
    expect(research.submitRun).toHaveBeenCalledTimes(1);
  });

  it("clears research job state when the saved revision changes", async () => {
    const research = makeResearchClient();
    research.submitRun = vi.fn().mockResolvedValue({
      id: "job-rev1",
      state: "queued",
    });
    research.getJob = vi.fn().mockResolvedValue({
      id: "job-rev1",
      state: "succeeded",
    });
    research.getResult = vi.fn().mockResolvedValue(sampleStoredResult);

    const strategy = makeStrategyClient();
    render(
      <WorkstationShell
        paperClient={makePaperClient()}
        researchClient={research}
        strategyClient={strategy}
      />,
    );
    await savePackViaStrategies();

    clickShellNav("Research");
    fillResearchInputs();
    await runResearchToCompletion();
    expect(
      screen.getByTestId("research-job-id").textContent,
    ).toMatch(/job-rev1/);
    expect(screen.queryByTestId("research-result")).not.toBeNull();
    const traceButtons = screen.getAllByRole("button", {
      name: /^[0-9]+$/,
    });
    fireEvent.click(traceButtons[0]);
    fireEvent.change(screen.getByLabelText(/holdout from/i), {
      target: { value: "" },
    });
    fireEvent.change(screen.getByLabelText(/holdout to/i), {
      target: { value: "1200" },
    });
    fireEvent.click(screen.getByTestId("research-run"));
    const refusal = await screen.findByRole("alert");
    expect(refusal.textContent).toMatch(/holdout bounds must both be set/);

    // Save a different revision through Strategies.
    clickShellNav("Strategies");
    fireEvent.change(screen.getByLabelText(/raw json/i), {
      target: {
        value: JSON.stringify({ ...makeSavedPack(), id: "trend-follow-v2" }),
      },
    });
    fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
    await screen.findByTestId("editor-save-outcome");

    // Return to Research: old state must be gone, new revision visible.
    clickShellNav("Research");
    expect(screen.queryByTestId("research-job-id")).toBeNull();
    expect(screen.queryByTestId("research-result")).toBeNull();
    expect(
      screen.getByTestId("research-revision").textContent,
    ).toMatch(/rev-research-2/);

    // The fields are reset, but Run still accepts valid input with no
    // nonempty packPath: only the revision is sent.
    fireEvent.change(screen.getByLabelText(/dataset path/i), {
      target: { value: "fixtures/synthetic.csv" },
    });
    fireEvent.change(screen.getByLabelText(/fee basis points/i), {
      target: { value: "10" },
    });
    fireEvent.change(screen.getByLabelText(/^from$/i), {
      target: { value: "0" },
    });
    fireEvent.change(screen.getByLabelText(/^to$/i), {
      target: { value: "9999999999999" },
    });
    fireEvent.click(screen.getByTestId("research-run"));
    await waitFor(() => {
      expect(research.submitRun).toHaveBeenCalledTimes(2);
    });
    const callArg = (research.submitRun as ReturnType<typeof vi.fn>).mock
      .calls[1][0] as Record<string, unknown>;
    expect(callArg.revisionId).toBe("rev-research-2");
    expect(callArg.packPath === undefined || callArg.packPath === "").toBe(
      true,
    );
  });
});
