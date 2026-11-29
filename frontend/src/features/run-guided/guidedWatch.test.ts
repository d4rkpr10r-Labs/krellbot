import { describe, expect, it } from "vitest";
import type { FleetArmedDeployment, PaperChart, PaperPosition } from "../paper/client";
import {
  entriesText,
  isPaperLabel,
  paperRunsGoing,
  pnlText,
  positionText,
  quoteAssetOf,
} from "./guidedWatch";

function row(over: Partial<FleetArmedDeployment> = {}): FleetArmedDeployment {
  return {
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    pack_id: "starter-dual-ma-crossover",
    entries_paused: false,
    last_tick_ts_ms: null,
    last_tick_result: "no tick yet",
    last_refusal_code: null,
    detail_href: "/?view=workstation&venue=kraken&pair=SUIUSD",
    ...over,
  };
}

function chart(over: Partial<PaperChart> = {}): PaperChart {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    pack_id: "starter-dual-ma-crossover",
    starting_cash: "1000",
    pnl: [],
    position: [],
    marks: [],
    ...over,
  };
}

function position(over: Partial<PaperPosition> = {}): PaperPosition {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    free_cash: "1000",
    holdings: [],
    as_of_run: null,
    ...over,
  };
}

describe("paper runs going, from the engine's fleet read", () => {
  it("keeps every paper record, one per market, and nothing else", () => {
    const runs = paperRunsGoing({
      schema_version: "1",
      armed: true,
      deployments: [row(), row({ venue: "coinbase", pair: "BTC-USD" }), row({ pair: "ETHUSD", mode: "live" })],
    });
    expect(runs.map((run) => `${run.venue} ${run.pair}`)).toEqual(["kraken SUIUSD", "coinbase BTC-USD"]);
  });

  it("is empty when nothing is armed", () => {
    expect(paperRunsGoing({ schema_version: "1", armed: false, deployments: [] })).toEqual([]);
  });
});

describe("the watch step's plain words", () => {
  it("names the quote asset the way the paper engine splits a pair", () => {
    expect(quoteAssetOf("SUIUSD")).toBe("USD");
    expect(quoteAssetOf("BTC-USDT")).toBe("USDT");
    expect(quoteAssetOf("ETHUSDC")).toBe("USDC");
    expect(quoteAssetOf("")).toBe("");
  });

  it("says whether new buys are on, and that selling keeps working while they are paused", () => {
    expect(entriesText(false)).toBe("On");
    expect(entriesText(true)).toBe("Paused. Selling and the stop keep working.");
  });

  it("quotes the held amount and the pretend cash exactly as the engine sends them", () => {
    expect(
      positionText(position({ holdings: [{ symbol: "SUI", qty: "8.29598" }], free_cash: "750.000160300" })),
    ).toBe("Holding 8.29598 SUI, with 750.000160300 USD of pretend cash left");
    expect(positionText(position())).toBe("No open position. 1000 USD of pretend cash.");
    expect(positionText(position({ free_cash: undefined }))).toBe("No open position.");
  });

  it("quotes the engine's P&L at the last simulated trade, and says when there is none yet", () => {
    const pnl = [
      { ts_ms: 1, value: "2.5" },
      { ts_ms: 2, value: "-0.9960153588" },
    ];
    expect(pnlText(chart({ pnl }), "SUIUSD")).toBe("-0.9960153588 USD at the last simulated trade");
    expect(pnlText(chart(), "SUIUSD")).toBe("No simulated trades yet, so there is no P&L.");
  });

  it("reads the paper label only from the engine's own mode field", () => {
    expect(isPaperLabel("paper")).toBe(true);
    expect(isPaperLabel("live")).toBe(false);
    expect(isPaperLabel(undefined)).toBe(false);
  });
});
