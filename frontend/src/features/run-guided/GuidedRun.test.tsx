import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperArmDraftSummary } from "../paper/client";
import type { PackRow } from "../packs/client";
import type { PolicyRead, UserPolicy } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedRunProps } from "./GuidedRun";

function draft(over: Partial<PaperArmDraftSummary> = {}): PaperArmDraftSummary {
  return {
    revision_id: "rev-trend",
    strategy_id: "trend",
    state: "validated",
    runnable: true,
    label: "Trend follow",
    pair: "SUIUSD",
    markets: [{ venue: "kraken", pair: "SUIUSD" }],
    timeframe: "1h",
    ...over,
  };
}

const DRAFTS: PaperArmDraftSummary[] = [
  draft(),
  draft({
    revision_id: "rev-breakout",
    strategy_id: "breakout",
    label: "Range breakout",
    pair: "BTC-USD",
    markets: [
      { venue: "coinbase", pair: "BTC-USD" },
      { venue: "kraken", pair: "XXBTZUSD" },
    ],
    timeframe: "4h",
  }),
  draft({ revision_id: "rev-unchecked", strategy_id: "unchecked", label: "Not checked", runnable: false }),
];

function policy(over: Partial<UserPolicy["agents"]> = {}, allowPaperArm = true): PolicyRead {
  return {
    ok: true,
    invalid: null,
    digest: "d1",
    policy: {
      schema_version: "2",
      allow_paper_arm: allowPaperArm,
      allow_live: false,
      allow_key_export: false,
      agents: {
        allowed_venues: null,
        allowed_pairs: null,
        max_paper_balance: "5000",
        max_risk_cap_pct: "3",
        require_daily_loss_limit: true,
        max_agent_arms: 3,
        krell_allow_pause_resume: true,
        krell_allow_disarm: true,
        mcp_allow_pause_resume: false,
        mcp_allow_disarm: false,
        token_budget_per_conversation: 250000,
        token_budget_per_month: 2500000,
        ...over,
      },
    },
  };
}

function packBytes(pct: number): string {
  return JSON.stringify({ id: "p", risk: { max_account_pct: pct, stop: { kind: "pct", pct: 5 } } });
}

function props(over: Partial<GuidedRunProps> = {}): GuidedRunProps {
  return {
    paperClient: { listOwnedDrafts: vi.fn().mockResolvedValue(DRAFTS) },
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: {
      getJson: vi.fn(async (revisionId: string) => ({
        revision_id: revisionId,
        state: "validated" as const,
        bytes: packBytes(revisionId === "rev-breakout" ? 20 : 25),
      })),
    },
    loadPolicy: vi.fn().mockResolvedValue(policy()),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    ...over,
  };
}

function step(): string | null {
  return screen.getByTestId("run-guided").getAttribute("data-guided-step");
}

function next(): void {
  fireEvent.click(screen.getByTestId("run-guided-next"));
}

function back(): void {
  fireEvent.click(screen.getByTestId("run-guided-back"));
}

async function pickStrategy(revisionId: string): Promise<void> {
  const option = await screen.findByTestId(`run-guided-strategy-${revisionId}`);
  fireEvent.click(within(option).getByRole("radio"));
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("Guided run, one decision at a time", () => {
  it("shows one step with its indicator and a plain explanation", async () => {
    render(<GuidedRun {...props()} />);
    expect(step()).toBe("strategy");
    expect(screen.getByTestId("run-guided-progress").textContent).toBe("Step 1 of 4");
    expect(screen.getByTestId("run-guided-title").textContent).toBe("Pick a strategy");
    const sentences = (screen.getByTestId("run-guided-explain").textContent ?? "")
      .split(/(?<=\.)\s+/)
      .filter(Boolean);
    expect(sentences.length).toBeGreaterThanOrEqual(2);
    expect(sentences.length).toBeLessThanOrEqual(3);
    // Only this step's decision is on screen.
    expect(screen.queryByTestId("run-guided-balance")).toBeNull();
    expect(screen.queryByTestId("run-guided-market-list")).toBeNull();
    expect((screen.getByTestId("run-guided-back") as HTMLButtonElement).disabled).toBe(true);
  });

  it("lists runnable drafts with a one-line description, and waits for a pick", async () => {
    render(<GuidedRun {...props()} />);
    const trend = await screen.findByTestId("run-guided-strategy-rev-trend");
    expect(trend.textContent).toContain("Trend follow");
    expect(trend.textContent).toContain("kraken SUIUSD · 1h");
    const breakout = screen.getByTestId("run-guided-strategy-rev-breakout");
    expect(breakout.textContent).toContain("coinbase BTC-USD, kraken XXBTZUSD · 4h");
    expect(screen.queryByTestId("run-guided-strategy-rev-unchecked")).toBeNull();
    expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(true);
    await pickStrategy("rev-trend");
    expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(false);
  });

  it("walks strategy, market, limits and review with the choices made", async () => {
    render(<GuidedRun {...props()} />);
    await pickStrategy("rev-breakout");
    next();

    expect(step()).toBe("market");
    expect(screen.getByTestId("run-guided-progress").textContent).toBe("Step 2 of 4");
    expect(screen.queryByTestId("run-guided-strategy-rev-trend")).toBeNull();
    expect(screen.getByTestId("run-guided-timeframe").textContent).toContain("one price bar every 4 hours");
    const coinbase = screen.getByTestId("run-guided-market-coinbase-BTC-USD");
    expect((within(coinbase).getByRole("radio") as HTMLInputElement).checked).toBe(true);
    expect(screen.getByTestId("run-guided-market-availability").textContent).toBe(
      "Scheduled public prices are available for this market.",
    );
    fireEvent.click(within(screen.getByTestId("run-guided-market-kraken-XXBTZUSD")).getByRole("radio"));
    expect(screen.getByTestId("run-guided-explain").textContent).toMatch(/live public prices/);
    next();

    expect(step()).toBe("limits");
    const balance = screen.getByTestId("run-guided-balance") as HTMLInputElement;
    expect(balance.value).toBe("1000");
    expect(await screen.findByText(/at most 20% of the balance into each buy/)).toBeTruthy();
    fireEvent.change(balance, { target: { value: "2000" } });
    fireEvent.change(screen.getByTestId("run-guided-loss-limit"), { target: { value: "10" } });
    expect(screen.getByTestId("run-guided-loss-limit-explain").textContent).toContain(
      "10% of 2000 stops new buys for the day after a 200 loss",
    );
    next();

    expect(step()).toBe("review");
    expect(screen.getByTestId("run-guided-progress").textContent).toBe("Step 4 of 4");
    const review = screen.getByTestId("run-guided-review");
    expect(review.textContent).toContain("Range breakout");
    expect(review.textContent).toContain("kraken XXBTZUSD");
    expect(review.textContent).toContain("4h");
    expect(within(review).getByTestId("run-guided-review-balance").textContent).toContain("2000");
    expect(within(review).getByTestId("run-guided-review-risk").textContent).toContain("20%");
    expect(within(review).getByTestId("run-guided-review-loss-limit").textContent).toContain("10%");
    for (const id of ["balance", "risk", "loss-limit"]) {
      expect(within(review).getByTestId(`run-guided-review-${id}`).textContent).toMatch(/Paper · simulated/);
    }
    const arm = screen.getByTestId("run-guided-arm") as HTMLButtonElement;
    expect(arm.textContent).toBe("Arm on paper");
    expect(arm.disabled).toBe(true);
    expect(screen.getByTestId("run-guided-arm-note").textContent).toMatch(/Advanced/);
    expect(screen.queryByTestId("run-guided-next")).toBeNull();
  });

  it("keeps every choice when going Back", async () => {
    render(<GuidedRun {...props()} />);
    await pickStrategy("rev-breakout");
    next();
    fireEvent.click(within(screen.getByTestId("run-guided-market-kraken-XXBTZUSD")).getByRole("radio"));
    next();
    fireEvent.change(screen.getByTestId("run-guided-balance"), { target: { value: "300" } });
    fireEvent.change(screen.getByTestId("run-guided-loss-limit"), { target: { value: "5" } });
    next();
    expect(step()).toBe("review");

    back();
    expect((screen.getByTestId("run-guided-balance") as HTMLInputElement).value).toBe("300");
    expect((screen.getByTestId("run-guided-loss-limit") as HTMLInputElement).value).toBe("5");
    back();
    expect(
      (within(screen.getByTestId("run-guided-market-kraken-XXBTZUSD")).getByRole("radio") as HTMLInputElement)
        .checked,
    ).toBe(true);
    back();
    expect(
      (within(screen.getByTestId("run-guided-strategy-rev-breakout")).getByRole("radio") as HTMLInputElement)
        .checked,
    ).toBe(true);
    next();
    next();
    next();
    expect(screen.getByTestId("run-guided-review-balance").textContent).toContain("300");
  });

  it("picks the first market again when a different strategy is chosen", async () => {
    render(<GuidedRun {...props()} />);
    await pickStrategy("rev-breakout");
    next();
    fireEvent.click(within(screen.getByTestId("run-guided-market-kraken-XXBTZUSD")).getByRole("radio"));
    back();
    await pickStrategy("rev-trend");
    next();
    expect(
      (within(screen.getByTestId("run-guided-market-kraken-SUIUSD")).getByRole("radio") as HTMLInputElement).checked,
    ).toBe(true);
  });

  it("will not continue with a balance the engine would refuse or a bad loss limit", async () => {
    render(<GuidedRun {...props()} />);
    await pickStrategy("rev-trend");
    next();
    next();
    const balance = screen.getByTestId("run-guided-balance");
    fireEvent.change(balance, { target: { value: "0" } });
    expect(screen.getByTestId("run-guided-balance-error")).toBeTruthy();
    expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(balance, { target: { value: "500" } });
    expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(false);
    fireEvent.change(screen.getByTestId("run-guided-loss-limit"), { target: { value: "150" } });
    expect(screen.getByTestId("run-guided-loss-limit-error")).toBeTruthy();
    expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByTestId("run-guided-loss-limit"), { target: { value: "" } });
    expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(false);
    next();
    expect(screen.getByTestId("run-guided-review-loss-limit").textContent).toContain("Off");
  });

  it("will not continue when the strategy has no market a paper run can use", async () => {
    const paperClient = {
      listOwnedDrafts: vi.fn().mockResolvedValue([
        draft({ revision_id: "rev-x", markets: [{ venue: "nowhere", pair: "X" }] }),
      ]),
    };
    render(<GuidedRun {...props({ paperClient })} />);
    await pickStrategy("rev-x");
    next();
    expect(screen.getByTestId("run-guided-no-market")).toBeTruthy();
    expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("the limits step names where each bound comes from", () => {
  it("shows the bounds from Settings → Agents & limits and opens it", async () => {
    const onOpenAgentLimits = vi.fn();
    render(<GuidedRun {...props({ onOpenAgentLimits })} />);
    await pickStrategy("rev-trend");
    next();
    next();
    const note = await screen.findByTestId("run-guided-policy");
    await waitFor(() => {
      expect(note.textContent).toContain("5000");
    });
    expect(note.textContent).toContain("3%");
    expect(note.textContent).toMatch(/daily loss limit/);
    expect(note.textContent).toContain("Settings → Agents & limits");
    expect(note.textContent).not.toMatch(/operator/i);
    fireEvent.click(within(note).getByRole("button", { name: "Settings → Agents & limits" }));
    expect(onOpenAgentLimits).toHaveBeenCalledTimes(1);
  });

  it("says when paper runs are turned off in Settings → Agents & limits", async () => {
    render(<GuidedRun {...props({ loadPolicy: vi.fn().mockResolvedValue(policy({}, false)) })} />);
    await pickStrategy("rev-trend");
    next();
    next();
    expect((await screen.findByTestId("run-guided-paper-off")).textContent).toContain(
      "Settings → Agents & limits",
    );
    next();
    expect(screen.getByTestId("run-guided-paper-off")).toBeTruthy();
  });

  it("says so when the limits cannot be read, and never invents them", async () => {
    const loadPolicy = vi
      .fn()
      .mockResolvedValue({ ok: false, code: "network_error", message: "Krellbot could not reach the local engine." });
    render(<GuidedRun {...props({ loadPolicy })} />);
    await pickStrategy("rev-trend");
    next();
    next();
    const note = await screen.findByTestId("run-guided-policy");
    await waitFor(() => {
      expect(note.textContent).toMatch(/couldn.t be read/);
    });
    expect(note.textContent).not.toContain("10000");
  });
});

describe("when there is nothing to pick yet", () => {
  it("points to Strategies and to Krell", async () => {
    const onOpenStrategies = vi.fn();
    const onAskKrell = vi.fn();
    const paperClient = { listOwnedDrafts: vi.fn().mockResolvedValue([draft({ runnable: false })]) };
    render(<GuidedRun {...props({ paperClient, onOpenStrategies, onAskKrell })} />);
    const empty = await screen.findByTestId("run-guided-strategies-empty");
    fireEvent.click(within(empty).getByRole("button", { name: "Open Strategies" }));
    fireEvent.click(within(empty).getByRole("button", { name: "Ask Krell to draft one" }));
    expect(onOpenStrategies).toHaveBeenCalledTimes(1);
    expect(onAskKrell).toHaveBeenCalledTimes(1);
    expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(true);
  });

  it("lists installed packs and says they need a check in Strategies first", async () => {
    const installed: PackRow[] = [
      { bucket: "installed", pack_id: "launch-dca", version: "1.2.0", permissions: [], rollback_ref: null },
    ];
    render(<GuidedRun {...props({ packsClient: { listInstalled: vi.fn().mockResolvedValue(installed) } })} />);
    const section = await screen.findByTestId("run-guided-installed");
    expect(section.textContent).toContain("launch-dca");
    expect(section.textContent).toContain("1.2.0");
    expect(section.textContent).toMatch(/Strategies/);
    expect(within(section).queryByRole("radio")).toBeNull();
  });

  it("says so when the strategies cannot be listed, and retries on request", async () => {
    const listOwnedDrafts = vi
      .fn()
      .mockRejectedValueOnce(new Error("drafts list failed: 503"))
      .mockResolvedValueOnce(DRAFTS);
    render(<GuidedRun {...props({ paperClient: { listOwnedDrafts } })} />);
    const failed = await screen.findByTestId("run-guided-strategies-failed");
    expect(failed.textContent).toContain("drafts list failed: 503");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("run-guided-strategy-rev-trend")).toBeTruthy();
  });
});

describe("a paper run that is already going", () => {
  it("offers to watch it in Advanced", () => {
    const onWatchInAdvanced = vi.fn();
    render(<GuidedRun {...props({ armedRunCount: 1, onWatchInAdvanced })} />);
    const note = screen.getByTestId("run-guided-running");
    fireEvent.click(within(note).getByRole("button", { name: "Watch it in Advanced" }));
    expect(onWatchInAdvanced).toHaveBeenCalledTimes(1);
  });
});
