import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { FirstRunWizard, writeFirstRunWizardState } from "../onboarding/FirstRunWizard";
import { StrategyExplanation } from "../strategies/StrategyExplanation";
import { EventContract, SpotContract } from "./PaperContract";
import coverage from "./paperCoverage.json";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

it("states verified sources and engine costs for every paper market and interval", () => {
  for (const [venue, row] of Object.entries(coverage.spot)) {
    for (const [pair, intervals] of Object.entries(row.instruments)) {
      for (const timeframe of intervals) {
        const view = render(<SpotContract venue={venue} pair={pair} timeframe={timeframe} />);
        const text = view.container.textContent ?? "";
        expect(text).toContain(row.source);
        expect(text).toContain(pair);
        expect(text).toContain(timeframe);
        expect(text).toContain(row.fee_bps + " bps per side");
        expect(text).toContain(row.slippage_bps + " bps slippage");
        expect(text).toContain(row.file_only ? "No automatic checks" : "hourly");
        view.unmount();
      }
    }
  }
});

it("never invents a cost or schedule for an unverified market", () => {
  const view = render(<SpotContract venue="kraken" pair="ETHUSD" timeframe="4h" />);
  expect(view.container.textContent).toContain("unverified");
  expect(view.container.textContent).not.toMatch(/bps|hourly/);
});

it("shows the contract in the wizard before Start", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  writeFirstRunWizardState({ status: "active", stepId: "start_paper", marketVenue: "coinbase",
    selectedStarterId: "starter-dual-ma-crossover", revisionId: "a".repeat(64) });
  render(<FirstRunWizard />);
  expect(await screen.findByText(/1.2% fee and 0.05% price adjustment/)).toBeDefined();
  expect(screen.getByRole("button", { name: "Start paper run" })).toBeDefined();
});

it("names the file-only path for a saved pack", () => {
  render(<StrategyExplanation revisionId="test" bytes={JSON.stringify({
    markets: [{ venue: "pionex", pair: "BTC-USDT" }], timeframe: "1d",
    entry: ["close", ">", 0], exit: ["close", "<", 0], indicators: {}, risk: {},
  })} />);
  expect(screen.getByText(/No automatic checks/).textContent).toContain("local CSV");
});

it.each(["kalshi", "polymarket"] as const)("warns when %s closes at or before the first possible check", async (provider) => {
  const next = Date.now() + 3600_000;
  const scheduler = { enabled: true, next_tick_ms: next, prediction_offline: false, max_prediction_runs: 2, tick_interval_ms: 3600000 };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ schema_version: "1", scheduler, coverage })));
  const result = render(<EventContract provider={provider} market="42" closeTime={new Date(next).toISOString()} />);
  expect(await screen.findByText(/closes before or at/)).toBeDefined();
  expect(result.container.textContent).toContain(coverage.events[provider].fee_basis);
  expect(result.container.textContent).toContain("later book");
  expect(result.container.textContent).toContain("Unknown fees block entry");
});

it("suppresses automatic check estimates for an offline event provider", async () => {
  const scheduler = { enabled: true, prediction_offline: true, next_tick_ms: Date.now() + 99999 };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ schema_version: "1", scheduler, coverage })));
  render(<EventContract provider="kalshi" market="KX" closeTime={new Date(Date.now() + 120000).toISOString()} />);
  expect(await screen.findByText(/Public checks are offline/)).toBeDefined();
  expect(screen.queryByText(/Earliest scheduled check/)).toBeNull();
});
