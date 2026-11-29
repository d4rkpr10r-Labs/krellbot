import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperArmDraftSummary, PaperClient } from "../paper/client";
import { StatusPanel } from "../paper/StatusPanel";
import {
  GUIDED_STEPS,
  GUIDED_VENUES,
  armableMarkets,
  initialGuidedBalance,
  isUsableBalance,
  percentOf,
  riskCapFromPack,
  runnableStrategies,
  timeframeWords,
} from "./guidedSteps";

function draft(over: Partial<PaperArmDraftSummary> = {}): PaperArmDraftSummary {
  return {
    revision_id: "rev-1",
    strategy_id: "strat-1",
    state: "validated",
    runnable: true,
    label: "Trend follow",
    pair: "SUIUSD",
    markets: [{ venue: "kraken", pair: "SUIUSD" }],
    timeframe: "1h",
    ...over,
  };
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("guided steps", () => {
  it("runs strategy, market, limits, then review", () => {
    expect(GUIDED_STEPS).toEqual(["strategy", "market", "limits", "review"]);
  });
});

describe("strategies a guided run can use", () => {
  it("keeps only runnable drafts, one per strategy, newest first as the engine lists them", () => {
    const rows = [
      draft({ revision_id: "rev-3", strategy_id: "a" }),
      draft({ revision_id: "rev-2", strategy_id: "a" }),
      draft({ revision_id: "rev-9", strategy_id: "b", runnable: false }),
      draft({ revision_id: "rev-8", strategy_id: "c", label: "Breakout" }),
    ];
    expect(runnableStrategies(rows).map((row) => row.revision_id)).toEqual(["rev-3", "rev-8"]);
  });

  it("does not merge drafts that carry no strategy id", () => {
    const rows = [
      draft({ revision_id: "rev-1", strategy_id: "" }),
      draft({ revision_id: "rev-2", strategy_id: "" }),
    ];
    expect(runnableStrategies(rows)).toHaveLength(2);
  });
});

describe("markets a guided run can use", () => {
  it("offers the strategy's markets on venues the paper arm accepts", () => {
    const row = draft({
      markets: [
        { venue: "coinbase", pair: "BTC-USD" },
        { venue: "nowhere", pair: "BTCUSD" },
        { venue: "kraken", pair: "XXBTZUSD" },
      ],
    });
    expect(armableMarkets(row)).toEqual([
      { venue: "coinbase", pair: "BTC-USD" },
      { venue: "kraken", pair: "XXBTZUSD" },
    ]);
    expect(armableMarkets(draft({ markets: undefined }))).toEqual([]);
  });

  it("offers only the first market on a venue, the one the paper arm uses", () => {
    const row = draft({
      markets: [
        { venue: "kraken", pair: "XXBTZUSD" },
        { venue: "kraken", pair: "ETHUSD" },
        { venue: "coinbase", pair: "BTC-USD" },
      ],
    });
    expect(armableMarkets(row)).toEqual([
      { venue: "kraken", pair: "XXBTZUSD" },
      { venue: "coinbase", pair: "BTC-USD" },
    ]);
  });

  it("uses the same venues as the Advanced arm form", async () => {
    const client: PaperClient = {
      getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
      pauseEntries: vi.fn(),
      resumeEntries: vi.fn(),
      disarm: vi.fn(),
      listOwnedDrafts: vi.fn().mockResolvedValue([draft()]),
      arm: vi.fn(),
    };
    render(<StatusPanel client={client} />);
    const select = (await screen.findByTestId("paper-arm-venue")) as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.value)).toEqual([...GUIDED_VENUES]);
  });
});

describe("the starting paper balance", () => {
  it("starts where the Advanced arm form starts: the last armed balance, else 1000", async () => {
    expect(initialGuidedBalance()).toBe("1000");
    window.localStorage.setItem("krellbot.paper.lastArmedBalance", "250.50");
    expect(initialGuidedBalance()).toBe("250.50");
    window.localStorage.setItem("krellbot.paper.lastArmedBalance", "0");
    expect(initialGuidedBalance()).toBe("1000");

    window.localStorage.setItem("krellbot.paper.lastArmedBalance", "750");
    const client: PaperClient = {
      getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
      pauseEntries: vi.fn(),
      resumeEntries: vi.fn(),
      disarm: vi.fn(),
      listOwnedDrafts: vi.fn().mockResolvedValue([draft()]),
      arm: vi.fn(),
    };
    render(<StatusPanel client={client} />);
    const balance = (await screen.findByTestId("paper-arm-balance")) as HTMLInputElement;
    expect(initialGuidedBalance()).toBe(balance.value);
  });

  it("accepts a plain decimal above zero, as the engine does", () => {
    expect(isUsableBalance("1000")).toBe(true);
    expect(isUsableBalance("250.50")).toBe(true);
    expect(isUsableBalance("0")).toBe(false);
    expect(isUsableBalance("0.00")).toBe(false);
    expect(isUsableBalance("1e3")).toBe(false);
    expect(isUsableBalance("-5")).toBe(false);
    expect(isUsableBalance("")).toBe(false);
  });
});

describe("plain-words helpers", () => {
  it("works out a share of the balance exactly", () => {
    expect(percentOf("1000", "10")).toBe("100");
    expect(percentOf("1000", "25")).toBe("250");
    expect(percentOf("250.50", "10")).toBe("25.05");
    expect(percentOf("0.1", "2.5")).toBe("0.0025");
    expect(percentOf("1000", "abc")).toBeNull();
  });

  it("reads the strategy's risk per buy from its pack", () => {
    expect(riskCapFromPack(JSON.stringify({ risk: { max_account_pct: 25 } }))).toBe(25);
    expect(riskCapFromPack(JSON.stringify({ risk: { max_account_pct: 250 } }))).toBeNull();
    expect(riskCapFromPack(JSON.stringify({ risk: {} }))).toBeNull();
    expect(riskCapFromPack("not json")).toBeNull();
  });

  it("says a timeframe in words", () => {
    expect(timeframeWords("1h")).toBe("one price bar every hour");
    expect(timeframeWords("4h")).toBe("one price bar every 4 hours");
    expect(timeframeWords("1d")).toBe("one price bar every day");
    expect(timeframeWords("15m")).toBe("one price bar every 15 minutes");
    expect(timeframeWords("weird")).toBe("weird");
  });
});
