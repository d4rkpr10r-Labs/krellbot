/**
 * No dead ends in Guided Run and the first win (M46.A8).
 *
 * - The first-win note takes no clicks of its own, so a click on it reaches
 *   the Run control under it; only "Got it" takes a click.
 * - Guided's market step, for a market with no scheduled prices, offers
 *   "Load price data" (one `data.fetch_history` job, faked here) and says
 *   what it stored or why nothing was. A load whose outcome isn't known
 *   yet offers Check again, which follows the same job and posts nothing.
 *   Leaving the market or the wizard stops following it. A market the fetch
 *   cannot serve offers Strategies instead. Scheduled and replay markets
 *   read as before.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperArmDraftSummary } from "../paper/client";
import type { PolicyRead } from "../settings/userPolicyClient";
import { FirstWinCelebrate } from "../onboarding/FirstWinCelebrate";
import { GuidedRun, type GuidedRunProps } from "./GuidedRun";
import { PRICE_DATA_BARS, type PriceDataOutcome } from "./guidedEngine";

function draft(over: Partial<PaperArmDraftSummary> = {}): PaperArmDraftSummary {
  return {
    revision_id: "rev-sol",
    strategy_id: "sol",
    state: "validated",
    runnable: true,
    label: "SOL trend",
    pair: "SOLUSD",
    markets: [{ venue: "kraken", pair: "SOLUSD" }],
    timeframe: "1h",
    ...over,
  };
}

const POLICY: PolicyRead = {
  ok: true,
  invalid: null,
  digest: "d1",
  policy: {
    schema_version: "2",
    allow_paper_arm: true,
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
    },
  },
};

function props(drafts: PaperArmDraftSummary[], over: Partial<GuidedRunProps> = {}): GuidedRunProps {
  return {
    paperClient: { listOwnedDrafts: vi.fn().mockResolvedValue(drafts) },
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: {
      getJson: vi.fn(async (revisionId: string) => ({
        revision_id: revisionId,
        state: "validated" as const,
        bytes: JSON.stringify({ id: "p", risk: { max_account_pct: 25, stop: { kind: "pct", pct: 5 } } }),
      })),
    },
    loadPolicy: vi.fn().mockResolvedValue(POLICY),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    onOpenRehearsal: vi.fn(),
    ...over,
  };
}

async function toMarketStep(revisionId: string): Promise<void> {
  const option = await screen.findByTestId(`run-guided-strategy-${revisionId}`);
  fireEvent.click(within(option).getByRole("radio"));
  fireEvent.click(screen.getByTestId("run-guided-next"));
  expect(screen.getByTestId("run-guided").getAttribute("data-guided-step")).toBe("market");
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("the first-win note never takes a click meant for Run", () => {
  it("passes clicks through to the control under it; only Got it takes one", () => {
    const onDismiss = vi.fn();
    render(<FirstWinCelebrate open onDismiss={onDismiss} autoDismissMs={0} />);

    const note = screen.getByTestId("first-win-celebrate");
    expect(note.style.pointerEvents).toBe("none");
    for (const part of note.querySelectorAll("p")) {
      expect(part.style.pointerEvents).not.toBe("auto");
    }
    const gotIt = screen.getByTestId("first-win-celebrate-dismiss");
    expect(gotIt.style.pointerEvents).toBe("auto");

    fireEvent.click(gotIt);
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});

describe("the market step offers price data instead of a dead end", () => {
  it("offers Load price data for a market with no scheduled prices, and says what it stored", async () => {
    const pending = deferred<PriceDataOutcome>();
    const loadPriceData = vi.fn(() => pending.promise);
    render(<GuidedRun {...props([draft()], { loadPriceData })} />);
    await toMarketStep("rev-sol");

    const note = screen.getByTestId("run-guided-market-availability");
    expect(note.textContent).not.toMatch(/has not been verified/);
    expect(note.getAttribute("data-price-data")).toBe("idle");
    expect(screen.getByTestId("run-guided-price-data-line").textContent).toBe(
      `Krellbot hasn't checked this market's prices yet. Load price data asks api.kraken.com for its last ${PRICE_DATA_BARS} closed price bars and saves them on this computer.`,
    );
    const load = screen.getByTestId("run-guided-load-price-data") as HTMLButtonElement;
    expect(load.textContent).toBe("Load price data");
    // Nothing is fetched until it is pressed.
    expect(loadPriceData).not.toHaveBeenCalled();

    fireEvent.click(load);
    expect(loadPriceData).toHaveBeenCalledWith({ venue: "kraken", pair: "SOLUSD" }, "1h", expect.any(AbortSignal));
    expect(note.getAttribute("data-price-data")).toBe("loading");
    expect(screen.getByTestId("run-guided-price-data-line").textContent).toBe(
      "Loading price data from api.kraken.com…",
    );
    expect((screen.getByTestId("run-guided-load-price-data") as HTMLButtonElement).disabled).toBe(true);

    pending.resolve({ status: "stored", rows: 100, host: "api.kraken.com" });
    await waitFor(() => expect(note.getAttribute("data-price-data")).toBe("stored"));
    expect(screen.getByTestId("run-guided-price-data-line").textContent).toBe(
      "Price data loaded: 100 closed price bars from api.kraken.com, saved on this computer. " +
        "The paper run asks the same place for this market's prices at each check.",
    );
    expect(screen.queryByTestId("run-guided-load-price-data")).toBeNull();
    // The step still moves on.
    expect((screen.getByTestId("run-guided-next") as HTMLButtonElement).disabled).toBe(false);
  });

  it("says why nothing loaded in the server's words, and offers Try again", async () => {
    const loadPriceData = vi
      .fn()
      .mockResolvedValueOnce({ status: "failed", message: "Kraken does not list that pair." })
      .mockResolvedValueOnce({ status: "stored", rows: null, host: "api.kraken.com" });
    render(<GuidedRun {...props([draft()], { loadPriceData })} />);
    await toMarketStep("rev-sol");

    fireEvent.click(screen.getByTestId("run-guided-load-price-data"));
    const note = screen.getByTestId("run-guided-market-availability");
    await waitFor(() => expect(note.getAttribute("data-price-data")).toBe("failed"));
    expect(screen.getByTestId("run-guided-price-data-line").textContent).toBe(
      "Kraken does not list that pair. Try again, or pick another market.",
    );
    const retry = screen.getByTestId("run-guided-load-price-data");
    expect(retry.textContent).toBe("Try again");

    fireEvent.click(retry);
    await waitFor(() => expect(note.getAttribute("data-price-data")).toBe("stored"));
    expect(screen.getByTestId("run-guided-price-data-line").textContent).toMatch(
      /^Price data loaded: Closed price bars from api\.kraken\.com/,
    );
    expect(loadPriceData).toHaveBeenCalledTimes(2);
  });

  it("a load that answers after the market changed is not shown on the new market", async () => {
    const pending = deferred<PriceDataOutcome>();
    const loadPriceData = vi.fn(() => pending.promise);
    const two = draft({
      revision_id: "rev-two",
      markets: [
        { venue: "kraken", pair: "SOLUSD" },
        { venue: "coinbase", pair: "SOL-USD" },
      ],
    });
    render(<GuidedRun {...props([two], { loadPriceData })} />);
    await toMarketStep("rev-two");

    fireEvent.click(screen.getByTestId("run-guided-load-price-data"));
    fireEvent.click(within(screen.getByTestId("run-guided-market-coinbase-SOL-USD")).getByRole("radio"));
    pending.resolve({ status: "stored", rows: 100, host: "api.kraken.com" });

    const note = screen.getByTestId("run-guided-market-availability");
    await waitFor(() => expect(note.getAttribute("data-price-data")).toBe("idle"));
    expect(screen.getByTestId("run-guided-price-data-line").textContent).toContain("api.coinbase.com");
    expect(screen.getByTestId("run-guided-price-data-line").textContent).not.toMatch(/Price data loaded/);
  });

  it.each([
    [
      "unreadable" as const,
      "Krellbot couldn't read what the load from api.kraken.com saved. Check again to read it once more; that doesn't start another load.",
    ],
    [
      "running" as const,
      "The load from api.kraken.com hasn't finished yet. Check again to see what it saved; that doesn't start another load.",
    ],
  ])("an unconfirmed (%s) load offers Check again, which follows the same job and posts nothing", async (reason, words) => {
    const loadPriceData = vi.fn().mockResolvedValue({
      status: "unconfirmed",
      reason,
      jobId: "job-1",
      host: "api.kraken.com",
    } satisfies PriceDataOutcome);
    const checking = deferred<PriceDataOutcome>();
    const checkPriceData = vi.fn(() => checking.promise);
    render(<GuidedRun {...props([draft()], { loadPriceData, checkPriceData })} />);
    await toMarketStep("rev-sol");

    fireEvent.click(screen.getByTestId("run-guided-load-price-data"));
    const note = screen.getByTestId("run-guided-market-availability");
    await waitFor(() => expect(note.getAttribute("data-price-data")).toBe("unconfirmed"));
    expect(screen.getByTestId("run-guided-price-data-line").textContent).toBe(words);
    expect(screen.getByTestId("run-guided-price-data-line").textContent).not.toMatch(/Price data loaded/);
    expect(screen.queryByTestId("run-guided-load-price-data")).toBeNull();
    const check = screen.getByTestId("run-guided-check-price-data");
    expect(check.textContent).toBe("Check again");

    fireEvent.click(check);
    expect(checkPriceData).toHaveBeenCalledWith("job-1", "api.kraken.com", expect.any(AbortSignal));
    expect(note.getAttribute("data-price-data")).toBe("loading");
    checking.resolve({ status: "stored", rows: 100, host: "api.kraken.com" });
    await waitFor(() => expect(note.getAttribute("data-price-data")).toBe("stored"));
    expect(loadPriceData).toHaveBeenCalledTimes(1);
    expect(checkPriceData).toHaveBeenCalledTimes(1);
  });

  it("leaving a market stops following its load, and coming back offers Check again", async () => {
    const signals: AbortSignal[] = [];
    const loadPriceData = vi.fn(
      (_market: unknown, _timeframe: string, signal?: AbortSignal) =>
        new Promise<PriceDataOutcome>((resolve) => {
          signals.push(signal as AbortSignal);
          signal?.addEventListener("abort", () =>
            resolve({ status: "unconfirmed", reason: "running", jobId: "job-1", host: "api.kraken.com" }),
          );
        }),
    );
    const two = draft({
      revision_id: "rev-two",
      markets: [
        { venue: "kraken", pair: "SOLUSD" },
        { venue: "coinbase", pair: "SOL-USD" },
      ],
    });
    render(<GuidedRun {...props([two], { loadPriceData })} />);
    await toMarketStep("rev-two");

    fireEvent.click(screen.getByTestId("run-guided-load-price-data"));
    expect(signals).toHaveLength(1);
    expect(signals[0].aborted).toBe(false);
    fireEvent.click(within(screen.getByTestId("run-guided-market-coinbase-SOL-USD")).getByRole("radio"));
    expect(signals[0].aborted).toBe(true);
    const note = screen.getByTestId("run-guided-market-availability");
    await waitFor(() => expect(note.getAttribute("data-price-data")).toBe("idle"));

    fireEvent.click(within(screen.getByTestId("run-guided-market-kraken-SOLUSD")).getByRole("radio"));
    await waitFor(() => expect(note.getAttribute("data-price-data")).toBe("unconfirmed"));
    expect(screen.getByTestId("run-guided-check-price-data").textContent).toBe("Check again");
    expect(loadPriceData).toHaveBeenCalledTimes(1);
  });

  it("closing Guided Run stops following the load", async () => {
    let seen: AbortSignal | undefined;
    const loadPriceData = vi.fn((_market: unknown, _timeframe: string, signal?: AbortSignal) => {
      seen = signal;
      return new Promise<PriceDataOutcome>(() => {});
    });
    const view = render(<GuidedRun {...props([draft()], { loadPriceData })} />);
    await toMarketStep("rev-sol");

    fireEvent.click(screen.getByTestId("run-guided-load-price-data"));
    expect(seen?.aborted).toBe(false);
    view.unmount();
    expect(seen?.aborted).toBe(true);
  });

  it("offers Strategies for a market the fetch can't serve, instead of a dead end", async () => {
    const onOpenStrategies = vi.fn();
    const loadPriceData = vi.fn();
    render(
      <GuidedRun
        {...props([draft({ revision_id: "rev-doge", markets: [{ venue: "bybit", pair: "DOGEUSDT" }] })], {
          loadPriceData,
          onOpenStrategies,
        })}
      />,
    );
    await toMarketStep("rev-doge");

    const note = screen.getByTestId("run-guided-market-availability");
    expect(note.getAttribute("data-price-data")).toBe("none");
    expect(note.textContent).not.toMatch(/has not been verified/);
    expect(screen.getByTestId("run-guided-price-data-line").textContent).toBe(
      "Krellbot can't load this market's prices from here. Pick another market, or change the strategy's market in Strategies.",
    );
    expect(screen.queryByTestId("run-guided-load-price-data")).toBeNull();
    fireEvent.click(screen.getByTestId("run-guided-open-strategies-for-market"));
    expect(onOpenStrategies).toHaveBeenCalledTimes(1);
    expect(loadPriceData).not.toHaveBeenCalled();
  });

  it("offers Strategies when the strategy's timeframe is one the fetch doesn't serve", async () => {
    render(<GuidedRun {...props([draft({ revision_id: "rev-15m", timeframe: "15m" })])} />);
    await toMarketStep("rev-15m");

    expect(screen.getByTestId("run-guided-market-availability").getAttribute("data-price-data")).toBe("none");
    expect(screen.queryByTestId("run-guided-load-price-data")).toBeNull();
  });

  it("keeps the scheduled and replay lines as they were, with no load offered", async () => {
    const loadPriceData = vi.fn();
    const { unmount } = render(
      <GuidedRun
        {...props([draft({ revision_id: "rev-sui", markets: [{ venue: "kraken", pair: "SUIUSD" }] })], {
          loadPriceData,
        })}
      />,
    );
    await toMarketStep("rev-sui");
    expect(screen.getByTestId("run-guided-market-availability").textContent).toBe(
      "Scheduled public prices are available for this market.",
    );
    expect(screen.queryByTestId("run-guided-load-price-data")).toBeNull();
    unmount();

    render(
      <GuidedRun
        {...props([draft({ revision_id: "rev-pionex", markets: [{ venue: "pionex", pair: "BTC-USDT" }] })], {
          loadPriceData,
        })}
      />,
    );
    await toMarketStep("rev-pionex");
    const replay = screen.getByTestId("run-guided-market-availability");
    expect(replay.textContent).toContain("needs an offline candle replay");
    expect(within(replay).getByRole("link", { name: "Offline replay instructions" })).toBeTruthy();
    expect(screen.queryByTestId("run-guided-load-price-data")).toBeNull();
    expect(loadPriceData).not.toHaveBeenCalled();
  });
});
