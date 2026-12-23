import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, expect, it, vi } from "vitest";
import catalogue from "../../../../src/krellbot/packs/examples/catalogue.json";
import crossover from "../../../../src/krellbot/packs/examples/starter-dual-ma-crossover.json";
import reversion from "../../../../src/krellbot/packs/examples/starter-mean-reversion-band.json";
import breakout from "../../../../src/krellbot/packs/examples/starter-range-breakout.json";
import eventPack from "../../../../tests/fixtures/predictions/probability-edge-v2.json";
import { FirstRunWizard, writeFirstRunWizardState } from "../onboarding/FirstRunWizard";
import { ArmPredictionRun } from "../markets/PaperMarkets";
import { EventSummary, SavedRunSummary, SpotSummary, spotSummary } from "./RunSummary";
import type { OwnedRevisionBytes } from "../strategies/libraryClient";

const here = dirname(fileURLToPath(import.meta.url));

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

const starters = [crossover, reversion, breakout];

it("covers the complete shipped catalogue", () => {
  expect(starters.map(pack => pack.id)).toEqual(catalogue.examples.map(row => row.id));
});

it.each(starters)("summarizes $id from its shipped bytes", pack => {
  const result = spotSummary(JSON.stringify(pack), pack.markets[0]);
  expect(result.market).toMatch(/Kraken.*SUI\/USD/);
  expect(result.trigger).not.toMatch(/unknown|indicator/);
  expect(result.size).toContain(pack.risk.max_account_pct + "%");
  expect(result.loss).toContain("whole paper balance");
  expect(result.blocks).toContain("closed bars");
  expect(result).toMatchSnapshot();
});

it("reads the exact validated revision and selected BTC venue before the wizard starts", async () => {
  writeFirstRunWizardState({ status: "active", stepId: "choose", selectedStarterId: null });
  const arm = vi.fn();
  const validated = { ...crossover, markets: [{ venue: "coinbase", pair: "BTC-USD" }],
    risk: { ...crossover.risk, max_account_pct: 7 } };
  render(<FirstRunWizard strategyClient={{
    create: vi.fn().mockResolvedValue({ revision_id: "picked" }), edit: vi.fn(), arm: vi.fn(),
    validate: vi.fn().mockResolvedValue({ revision_id: "picked", state: "validated", pack: validated, errors: [] }),
  }} paperClient={{ arm } as never} loadStarters={async () => ({
    schema_version: "1", catalogue_version: "1",
    examples: [{ ...catalogue.examples[0], pack: crossover }],
  })} />);
  fireEvent.change(screen.getByTestId("first-run-wizard-market"), { target: { value: "coinbase" } });
  fireEvent.click(screen.getByTestId("first-run-wizard-use-starter-dual-ma-crossover"));
  const summary = await screen.findByTestId("paper-run-summary");
  expect(summary.textContent).toMatch(/Coinbase.*BTC\/USD/);
  expect(summary.textContent).toContain("7%");
  expect(summary.textContent).not.toMatch(/SUI|Kraken|25%/);
  expect(arm).not.toHaveBeenCalled();
});

it("never substitutes a different revision or an unmatched market", async () => {
  let resolve!: (value: OwnedRevisionBytes) => void;
  const read = vi.fn(() => new Promise<OwnedRevisionBytes>(done => { resolve = done; }));
  const ui = render(<SavedRunSummary read={read} revisionId="a" market={crossover.markets[0]} />);
  const first = resolve;
  ui.rerender(<SavedRunSummary read={read} revisionId="b" market={crossover.markets[0]} />);
  const old = { revision_id: "a", state: "validated" as const, bytes: JSON.stringify(crossover) };
  await act(async () => { first(old); resolve(old); });
  expect(screen.getByTestId("paper-run-summary").textContent).toMatch(/unknown/i);
  expect(screen.getByTestId("paper-run-summary").textContent).not.toContain("25%");
  const mismatch = spotSummary(old.bytes, { venue: "coinbase", pair: "BTC-USD" });
  expect(mismatch.blocks).toContain("does not name");
  expect(spotSummary("{").trigger).toMatch(/unknown/i);
});

it.each(["kalshi", "polymarket"] as const)("shows the tightest %s cap, edge and reasons for no fill", provider => {
  const terms = { per_order_contracts: "7.25", per_market_capital: "8.1", per_run_capital: "30", max_loss: "12" };
  render(<EventSummary provider={provider} market="KXTEST" probability="0.60" edge="0.03"
    risk={terms} canArm={false} />);
  const summary = screen.getByTestId("paper-run-summary");
  expect(summary.textContent).toMatch(/KXTEST.*0\.60.*0\.03.*7\.25.*8\.1/);
  expect(summary.textContent).toContain("Refresh");
  expect(summary.textContent).toMatch(/newer book/);
});

it("changes the manual contract preview as the inputs change", () => {
  render(<ArmPredictionRun provider="kalshi" market="KXTEST" onStarted={vi.fn()} canArm />);
  fireEvent.click(screen.getByRole("button", { name: "Paper trade this market" }));
  const input = screen.getByLabelText(/Paper capital/);
  fireEvent.change(input, { target: { value: "20.25" } });
  expect(screen.getByTestId("paper-run-summary").textContent).toContain("20.25");
  fireEvent.change(input, { target: { value: "" } });
  expect(screen.getByTestId("paper-run-summary").textContent).not.toContain("20.25");
});

it("does not display unusable order increments or an invented loss limit", () => {
  render(<EventSummary provider="polymarket" market="123" probability="0.7" edge="0.01"
    risk={{ per_order_contracts: "0.015", per_run_capital: "5", per_market_capital: "6", max_loss: "" }} canArm />);
  const summary = screen.getByTestId("paper-run-summary");
  expect(summary.textContent).toContain("Order sizeUnknown");
  expect(summary.textContent).toContain("Most you can loseUnknown");
});

// The two packs the prediction journey imports, built from the same fixture file.
it.each([
  { id: "kalshi-no-edge", probabilityYes: "0.5000", perOrderContracts: "5.00", capital: "10" },
  { id: "kalshi-thin-book", probabilityYes: "0.9000", perOrderContracts: "12.00", capital: "20" },
])("leaves each of the $id pack review's own facts named once beside the summary", async fixture => {
  const market = "KXTEST-26DEC-T42";
  const pack = structuredClone(eventPack);
  Object.assign(pack, { id: fixture.id, market: { provider: "kalshi", market_id: market }, minimum_edge: "0.0100" });
  Object.assign(pack.forecast, { probability_yes: fixture.probabilityYes, source: "Journey fixture estimate" });
  Object.assign(pack.risk, { per_order_contracts: fixture.perOrderContracts, per_market_capital: fixture.capital,
    per_run_capital: fixture.capital, max_loss: fixture.capital });
  render(<ArmPredictionRun provider="kalshi" market={market} canArm onStarted={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Paper trade this market" }));
  fireEvent.change(screen.getByLabelText("Strategy setup"), { target: { value: "pack" } });
  const contents = JSON.stringify(pack);
  const file = Object.assign(new File([contents], fixture.id + ".json"), { text: async () => contents });
  fireEvent.change(screen.getByLabelText("Strategy pack JSON"), { target: { files: [file] } });
  const heading = await screen.findByRole("heading", { name: fixture.id });
  const review = [...document.querySelectorAll(".market-arm")].filter(card => card.contains(heading));
  expect(review).toHaveLength(1);
  expect(review[0]!.querySelector("[data-testid='paper-run-summary']")).not.toBeNull();
  for (const [term, value] of [
    ["YES probability", fixture.probabilityYes], ["Minimum edge", "0.0100"], ["Forecast source", "Journey fixture estimate"],
    ["Contracts per order", fixture.perOrderContracts], ["Capital per market", fixture.capital],
    ["Capital per run", fixture.capital], ["Maximum loss", fixture.capital],
  ]) {
    // Each term must name one fact, read from the definition that follows it.
    const terms = [...review[0]!.querySelectorAll("dt")].filter(dt => new RegExp(`^${term}$`).test(dt.textContent ?? ""));
    expect(terms.map(dt => dt.nextElementSibling?.textContent), term).toEqual([value]);
  }
});

it("is never a section the shell would paint as a panel inside another panel", () => {
  const shell = readFileSync(join(here, "../../styles/shell.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const panels = [...shell.matchAll(/([^{}]+)\{[^}]*\}/g)].map(rule => rule[1]!.split(",").map(s => s.trim()))
    .filter(selectors => selectors.includes('.kbot-shell__main section[class^="kbot-"]')).flat();
  expect(panels).toContain('.kbot-shell__main section[class*=" kbot-"]');
  render(<main className="kbot-shell__main"><section className="kbot-feature__strategy-explanation-root">
    <SpotSummary bytes={JSON.stringify(crossover)} />
    <EventSummary provider="kalshi" market="KXTEST" probability="0.6" edge="0.01" canArm
      risk={{ per_order_contracts: "1", per_market_capital: "5", per_run_capital: "5", max_loss: "5" }} />
  </section></main>);
  const summaries = screen.getAllByTestId("paper-run-summary");
  expect(summaries).toHaveLength(2);
  for (const summary of summaries) {
    expect(summary.closest("[aria-label]")?.getAttribute("aria-label")).toBe("Before this paper run");
    const painted = panels.flatMap(selector => [...document.querySelectorAll(selector)])
      .filter(element => summary.contains(element));
    expect(painted).toEqual([]);
  }
});

it("requires a review of the validated pack when resuming an unsaved starter", async () => {
  writeFirstRunWizardState({ status: "active", stepId: "start_paper", selectedStarterId: crossover.id, marketVenue: "kraken" });
  const arm = vi.fn();
  render(<FirstRunWizard strategyClient={{
    create: vi.fn().mockResolvedValue({ revision_id: "resumed" }), edit: vi.fn(), arm: vi.fn(),
    validate: vi.fn().mockResolvedValue({ revision_id: "resumed", state: "validated", errors: [],
      pack: { ...crossover, markets: [{ venue: "kraken", pair: "XXBTZUSD" }] } }),
  }} paperClient={{ arm } as never} loadStarters={async () => ({
    schema_version: "1", catalogue_version: "1", examples: [{ ...catalogue.examples[0], pack: crossover }],
  })} />);
  fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
  const summary = await screen.findByTestId("paper-run-summary");
  expect(summary.textContent).toContain("25%");
  expect(arm).not.toHaveBeenCalled();
});

it("restores a saved wizard summary only after the local session is ready", async () => {
  writeFirstRunWizardState({ status: "active", stepId: "start_paper", revisionId: "saved",
    selectedStarterId: breakout.id, marketVenue: "kraken" });
  const readRunSummary = vi.fn().mockResolvedValue({
    revision_id: "saved", state: "validated",
    bytes: JSON.stringify({ ...breakout, markets: [{ venue: "kraken", pair: "XXBTZUSD" }] }),
  });
  let ready!: (accepted: boolean) => void;
  render(<FirstRunWizard paperClient={{ readRunSummary } as never}
    sessionReady={new Promise<boolean>(done => { ready = done; })} />);
  expect(readRunSummary).not.toHaveBeenCalled();
  await act(async () => { ready(true); });
  expect(readRunSummary).toHaveBeenCalledWith("saved");
  expect(screen.getByTestId("paper-run-summary").textContent).toContain("2.5");
});
