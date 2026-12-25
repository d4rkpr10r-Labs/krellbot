import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { formatMoney, formatQuantity } from "../../components/format/decimalFormat";
import type { StrategyClient } from "../strategies/client";
import { CONSUMER_STARTER_CARD_ORDER, CONSUMER_STARTER_CARDS } from "../strategies/consumerStarterCopy";
import { StarterPicker } from "../strategies/StarterPicker";
import type { StarterExample } from "../strategies/StarterPicker.client";
import { FirstRunWizard } from "./FirstRunWizard";
import {
  FIRST_RUN_WIZARD_STORAGE_KEY,
  readFirstRunWizardState,
  writeFirstRunWizardState,
} from "./firstRunWizardPersistence";
import StarterRunPanel, { readStarterRuns } from "./StarterRunPanel";
import saved from "./starterRuns.json";

const here = dirname(fileURLToPath(import.meta.url));
const heading = (id: string) => `${CONSUMER_STARTER_CARDS[id]!.title}: what buy size changes`;
const see = (id: string) => `See an example run of ${CONSUMER_STARTER_CARDS[id]!.title}`;
const close = (id: string) => `Close example run of ${CONSUMER_STARTER_CARDS[id]!.title}`;
const INTRO =
  "Synthetic example: 84 hourly candles for SUI/USD on Kraken, made up so that each starter makes one gain and one " +
  "loss. They are not market data, a forecast or a result, and the totals do not show which starter is better. The " +
  "example keeps the starter's own market, whatever market you choose for your run. Bars count from 0.";

/** A chooser card: its list row, holding the starter (its one Use), the example link and the example. */
async function chooserRow(id: string): Promise<HTMLElement> {
  return (await screen.findByTestId(`starter-picker-item-${id}`)).closest("li")!;
}

/** The shipped starter packs, read from the engine's package data, as the local catalogue serves them. */
function shippedCatalogue(): StarterExample[] {
  const root = join(here, "../../../../src/krellbot/packs/examples");
  const manifest = JSON.parse(readFileSync(join(root, "catalogue.json"), "utf8")) as {
    examples: { id: string; file: string; label: string; description: string }[];
  };
  return manifest.examples.map(({ id, file, label, description }) => ({
    id, label, description, pack: JSON.parse(readFileSync(join(root, file), "utf8")),
  }));
}

function isolate() {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  return [
    fetch,
    vi.spyOn(XMLHttpRequest.prototype, "open"),
    vi.spyOn(Storage.prototype, "setItem"),
    vi.spyOn(window.history, "pushState"),
  ];
}

beforeEach(() => { window.localStorage.clear(); });

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.doUnmock("./StarterRunPanel");
  vi.doUnmock("./starterRuns.json");
  vi.resetModules();
});

it("has a saved example the screen can read for every starter a card shows", () => {
  const runs = readStarterRuns(saved);
  expect(runs).not.toBeNull();
  for (const id of CONSUMER_STARTER_CARD_ORDER) expect(runs!.starters.map(s => s.id)).toContain(id);
});

it("opens each starter's saved run on the wizard's choose step whatever exchange is picked, and changes nothing", async () => {
  writeFirstRunWizardState({ status: "active", stepId: "choose", selectedStarterId: null });
  const loadStarters = vi.fn();
  const strategyClient = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
  render(<FirstRunWizard loadStarters={loadStarters} strategyClient={strategyClient as unknown as StrategyClient} />);
  fireEvent.change(screen.getByTestId("first-run-wizard-market"), { target: { value: "coinbase" } });
  const before = readFirstRunWizardState(FIRST_RUN_WIZARD_STORAGE_KEY);
  const watched = isolate();

  for (const id of CONSUMER_STARTER_CARD_ORDER) {
    const tile = screen.getByTestId(`first-run-wizard-tile-${id}`);
    const toggle = within(tile).getByRole("button", { name: see(id) });
    expect(toggle.textContent).toBe("See an example run");
    fireEvent.click(toggle);
    // The label says the state, once: no aria-expanded repeats it.
    expect(toggle.textContent).toBe("Close example run");
    expect(toggle.getAttribute("aria-label")).toBe(close(id));
    expect(toggle.hasAttribute("aria-expanded")).toBe(false);
    const trial = await screen.findByRole("region", { name: heading(id) });
    // It opens under the tiles, across the step, not inside a narrow tile.
    expect(tile.contains(trial)).toBe(false);
    expect(document.getElementById(toggle.getAttribute("aria-controls")!)?.contains(trial)).toBe(true);
    const title = within(trial).getByRole("heading", { level: 2, name: heading(id) });
    await waitFor(() => expect(document.activeElement).toBe(title));
    // A hairline groups it: no shell panel (section[class^="kbot-"]) nests in it.
    expect(trial.querySelector('section[class^="kbot-"], section[class*=" kbot-"]')).toBeNull();
    // It says the candles were made for one gain and one loss each, so the totals rank no starter, and it
    // keeps the starter's own market though Coinbase · BTC/USD is picked above.
    expect(within(trial).getAllByText((_, node) => node?.tagName === "P" && node.textContent === INTRO)).toHaveLength(1);
    expect(trial.textContent).toContain(saved.fill_model);
    expect(trial.textContent).toContain("starts with 1,000.00 USD, pays a 0.40% fee and 0.05% slippage on each fill.");
    expect(trial.textContent).toContain("A stop price is never a guaranteed fill.");
    expect(trial.textContent).toContain("executable size is unknown");

    const stored = saved.starters.find(s => s.id === id)!;
    const choice = within(trial).getByLabelText("Buy size") as HTMLSelectElement;
    expect(choice.value).toBe(String(stored.original_percent));
    expect([...choice.options].map(option => option.textContent)).toEqual(stored.sizes.map(size =>
      `${size.percent}% of the balance${size.percent === stored.original_percent ? " (original)" : ""}`));
    for (const size of stored.sizes) {
      fireEvent.change(choice, { target: { value: String(size.percent) } });
      // Each choice shows that size's stored amounts, nothing computed: the same bars, other amounts.
      const items = within(trial).getAllByRole("listitem");
      expect(items).toHaveLength(2);
      stored.trades.forEach((trade, i) => {
        expect(items[i].textContent).toContain(`Bar ${trade.buy.index}: bought `);
        expect(items[i].textContent).toContain(`Bar ${trade.sell.index}`);
        expect(items[i].textContent).toContain(`bought ${formatQuantity(size.qty[i], "SUI")} at `);
        expect(items[i].textContent).toContain(
          `After fees: ${size.net[i].startsWith("-") ? "lost" : "gained"} ${formatMoney(size.net[i].replace("-", ""), "USD")}`);
      });
    }
    const reset = within(trial).getByRole("button", { name: "Reset buy size" });
    expect((reset as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(choice, { target: { value: String(stored.sizes[0].percent) } });
    fireEvent.click(reset);
    expect(choice.value).toBe(String(stored.original_percent));
    expect(document.activeElement).toBe(choice);
    expect((reset as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(toggle);
    expect(screen.queryByRole("region", { name: heading(id) })).toBeNull();
    expect(document.activeElement).toBe(toggle);
    expect(toggle.textContent).toBe("See an example run");
  }
  // The wizard's choice, market and step are as they were: nothing saved, loaded, requested or stored.
  expect(readFirstRunWizardState(FIRST_RUN_WIZARD_STORAGE_KEY)).toEqual(before);
  expect(before.selectedStarterId).toBeNull();
  expect(before.marketVenue).toBe("coinbase");
  for (const spy of [loadStarters, ...Object.values(strategyClient), ...watched]) expect(spy).not.toHaveBeenCalled();
});

it("tells each run in plain words: the fills, how each sale happened and what it left after fees", async () => {
  writeFirstRunWizardState({ status: "active", stepId: "choose", selectedStarterId: null });
  render(<FirstRunWizard />);
  const open = async (id: string) => {
    fireEvent.click(screen.getByRole("button", { name: see(id) }));
    return screen.findByRole("region", { name: heading(id) });
  };
  let trial = await open("starter-dual-ma-crossover");
  const status = () => within(trial).getByRole("status").textContent;
  const items = () => within(trial).getAllByRole("listitem").map(item => item.textContent);
  expect(status()).toBe(
    "25%: the gain was 35.23 USD and the loss 37.39 USD, after fees. The run ends with 997.83 USD and no SUI.");
  expect(items()).toEqual([
    "Bar 33: bought 12.14046557 SUI at 20.5102500 USD.Bar 65: the exit rule sold at 23.5882000 USD." +
      "After fees: gained 35.23 USD",
    "Bar 81: bought 11.01053998 SUI at 23.4117000 USD.Bar 82 opened at 20.20 USD, below the stop at 22.2300 USD, " +
      "so the stop sold at that open, less slippage: 20.1899000 USD.After fees: lost 37.39 USD",
  ]);
  // An amount rounds on screen; its exact saved value is on hover.
  expect(within(trial).getByText("37.39 USD").title).toBe("-37.394066347531872 USD");
  fireEvent.change(within(trial).getByLabelText("Buy size"), { target: { value: "5" } });
  expect(status()).toBe(
    "5%: the gain was 7.05 USD and the loss 7.28 USD, after fees. The run ends with 999.77 USD and no SUI.");
  expect(items()[0]).toContain("bought 2.42809311 SUI at 20.5102500 USD.");

  // Opening another starter's example closes this one: one example at a time.
  trial = await open("starter-range-breakout");
  expect(screen.queryByRole("region", { name: heading("starter-dual-ma-crossover") })).toBeNull();
  expect(screen.getByRole("button", { name: see("starter-dual-ma-crossover") })).toBeTruthy();
  expect(status()).toBe(
    "20%: the gain was 30.47 USD and the loss 11.87 USD, after fees. The run ends with 1,018.60 USD and no SUI.");
  expect(items()[1]).toContain(
    "Bar 80: the stop at 24.72411699 USD sold at that price, less slippage: 24.71175493 USD.");
  expect(within(trial).getByText("24.72411699 USD").title).toBe("24.72411698893721075 USD");
});

it("closes the example when a starter is tried, so Back to strategies shows the tiles", async () => {
  writeFirstRunWizardState({ status: "active", stepId: "choose", selectedStarterId: null });
  const pending = new Promise<never>(() => {});
  const strategyClient = { create: vi.fn().mockReturnValue(pending), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
  render(<FirstRunWizard strategyClient={strategyClient as unknown as StrategyClient} loadStarters={async () => ({
    schema_version: "1", catalogue_version: "1", examples: shippedCatalogue() })} />);
  fireEvent.click(screen.getByRole("button", { name: see("starter-mean-reversion-band") }));
  await screen.findByRole("region", { name: heading("starter-mean-reversion-band") });
  fireEvent.click(screen.getByTestId("first-run-wizard-use-starter-mean-reversion-band"));
  expect(screen.queryByRole("region", { name: heading("starter-mean-reversion-band") })).toBeNull();
});

it("does not reopen an example opened while a starter saved when Back to strategies returns to the tiles", async () => {
  writeFirstRunWizardState({ status: "active", stepId: "choose", selectedStarterId: null });
  let save!: () => void;
  const saving = new Promise<void>(resolve => { save = resolve; });
  const revision = { revision_id: "rev-1", state: "validated", errors: [], pack: {} };
  const strategyClient = {
    create: vi.fn(async () => { await saving; return { revision_id: "rev-1" }; }),
    validate: vi.fn(async () => revision), edit: vi.fn(), arm: vi.fn(),
  };
  render(<FirstRunWizard strategyClient={strategyClient as unknown as StrategyClient} loadStarters={async () => ({
    schema_version: "1", catalogue_version: "1", examples: shippedCatalogue() })} />);
  const wizard = screen.getByTestId("first-run-wizard");
  fireEvent.click(screen.getByTestId("first-run-wizard-use-starter-dual-ma-crossover"));
  await waitFor(() => expect(strategyClient.create).toHaveBeenCalled());
  fireEvent.click(screen.getByRole("button", { name: see("starter-mean-reversion-band") }));
  await screen.findByRole("region", { name: heading("starter-mean-reversion-band") });
  save();
  await waitFor(() => expect(wizard.getAttribute("data-wizard-step")).toBe("start_paper"));
  fireEvent.click(screen.getByRole("button", { name: "Back to strategies" }));
  await waitFor(() => expect(wizard.getAttribute("data-wizard-step")).toBe("choose"));
  expect(screen.queryByRole("region", { name: heading("starter-mean-reversion-band") })).toBeNull();
  expect(screen.getByRole("button", { name: see("starter-mean-reversion-band") }).textContent)
    .toBe("See an example run");
});

it("does not reopen an example after Back to welcome and Next", async () => {
  writeFirstRunWizardState({ status: "active", stepId: "choose", selectedStarterId: null });
  render(<FirstRunWizard onBrowseMarkets={vi.fn()} />);
  const wizard = screen.getByTestId("first-run-wizard");
  fireEvent.click(screen.getByRole("button", { name: see("starter-range-breakout") }));
  await screen.findByRole("region", { name: heading("starter-range-breakout") });
  fireEvent.click(screen.getByRole("button", { name: "Back to welcome" }));
  expect(wizard.getAttribute("data-wizard-step")).toBe("welcome");
  fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
  expect(wizard.getAttribute("data-wizard-step")).toBe("choose");
  expect(screen.queryByRole("region", { name: heading("starter-range-breakout") })).toBeNull();
  expect(screen.getByRole("button", { name: see("starter-range-breakout") }).textContent).toBe("See an example run");
});

it("shows a shipped pack's saved run inside its chooser card, and Use still hands over the catalogue's pack", async () => {
  const examples = shippedCatalogue();
  const pick = vi.fn();
  const loadStarters = vi.fn(async () => ({ schema_version: "1", catalogue_version: "1", examples }));
  render(<StarterPicker variant="consumer" eager onPick={pick} loadStarters={loadStarters} />);
  for (const id of CONSUMER_STARTER_CARD_ORDER) {
    const card = await chooserRow(id);
    fireEvent.click(within(card).getByRole("button", { name: see(id) }));
    const trial = await within(card).findByRole("region", { name: heading(id) });
    within(trial).getByRole("heading", { level: 3 });
    // The starter itself keeps its one button, Use; its example link and example sit beside it in its row.
    const item = screen.getByTestId(`starter-picker-item-${id}`);
    expect(within(item).getAllByRole("button").map(button => button.getAttribute("aria-label")))
      .toEqual([`Use ${CONSUMER_STARTER_CARDS[id]!.title}`]);
    expect(item.contains(trial)).toBe(false);
    // One list, one row per starter.
    expect(card.parentElement!.tagName).toBe("UL");
    expect([...card.parentElement!.children].map(row => row.tagName)).toEqual(CONSUMER_STARTER_CARD_ORDER.map(() => "LI"));
    // The browser's digest of the served pack is the engine's pack_sha256 of the pack the run used.
    const choice = await within(trial).findByLabelText("Buy size");
    fireEvent.change(choice, { target: { value: "5" } });
    expect(within(trial).getByRole("status").textContent).toMatch(/^5%: the gain was /);
    expect(pick).not.toHaveBeenCalled();
    fireEvent.click(within(card).getByRole("button", { name: `Use ${CONSUMER_STARTER_CARDS[id]!.title}` }));
    expect(pick.mock.calls[0][0].pack).toEqual(examples.find(row => row.id === id)!.pack);
    pick.mockClear();
  }
  expect(loadStarters).toHaveBeenCalledTimes(1);
});

it("shows no numbers for a chooser pack that differs from the one its saved run used", async () => {
  const [first, ...rest] = shippedCatalogue();
  const changed = { ...first, pack: { ...first.pack, timeframe: "4h" } };
  render(<StarterPicker variant="consumer" eager onPick={vi.fn()} loadStarters={async () => ({
    schema_version: "1", catalogue_version: "1", examples: [changed, ...rest] })} />);
  const card = await chooserRow(first.id);
  fireEvent.click(within(card).getByRole("button", { name: see(first.id) }));
  const trial = await within(card).findByRole("region", { name: heading(first.id) });
  expect((await within(trial).findByRole("alert")).textContent)
    .toBe("Example unavailable. This starter could not be matched to the rules its saved run used.");
  expect(within(trial).queryByLabelText("Buy size")).toBeNull();
  expect(trial.textContent).not.toMatch(/USD|\d\.\d/);
});

it("shows no numbers for a changed chooser pack while it is still being checked", async () => {
  const subtle = crypto.subtle;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const digest = vi.fn(async (algorithm: AlgorithmIdentifier, data: BufferSource) => {
    await gate;
    return subtle.digest(algorithm, data);
  });
  vi.stubGlobal("crypto", { subtle: { digest } });
  const [first] = shippedCatalogue();
  render(<StarterRunPanel id={first.id} title="Dual moving average" pack={{ ...first.pack, timeframe: "4h" }} level={3} />);
  const trial = screen.getByRole("region", { name: "Dual moving average: what buy size changes" });
  await waitFor(() => expect(digest).toHaveBeenCalled());
  expect(within(trial).getByRole("status").textContent).toBe("Checking this starter against its saved run…");
  expect(within(trial).queryByLabelText("Buy size")).toBeNull();
  expect(trial.textContent).not.toMatch(/USD|\d/);
  release();
  expect((await within(trial).findByRole("alert")).textContent)
    .toBe("Example unavailable. This starter could not be matched to the rules its saved run used.");
  expect(trial.textContent).not.toMatch(/USD|\d/);
});

it("shows no numbers when the browser cannot compute the digest that matches a chooser pack", async () => {
  vi.stubGlobal("crypto", {});
  const [first] = shippedCatalogue();
  render(<StarterRunPanel id={first.id} title="Dual moving average" pack={first.pack} level={3} />);
  expect((await screen.findByRole("alert")).textContent)
    .toBe("Example unavailable. This starter could not be matched to the rules its saved run used.");
});

it("says a starter with no saved run has none, with no numbers", () => {
  render(<StarterRunPanel id="starter-added-later" title="Added later" />);
  const trial = screen.getByRole("region", { name: "Added later: what buy size changes" });
  expect(within(trial).getByRole("alert").textContent).toBe("Example unavailable. This starter has no saved run.");
  expect(trial.textContent).not.toMatch(/\d/);
});

it("refuses a saved file its sentences cannot describe", () => {
  type Copy = typeof saved;
  const dual = (copy: Copy) => copy.starters[0];
  const gap = (copy: Copy) => dual(copy).trades[1].sell;
  // Each row breaks one thing and keeps the rest of the file readable.
  const malformed: [string, (copy: Copy) => void][] = [
    ["a newer schema", copy => { copy.schema = 2; }],
    ["no market", copy => { copy.pair = ""; }],
    ["no asset to name a quantity", copy => { copy.base = ""; }],
    ["candles that are not hourly", copy => { copy.timeframe = "4h"; }],
    ["a fractional bar count", copy => { copy.bar_count = 83.5; }],
    ["a sale after the last bar", copy => { copy.bar_count = 82; }],
    ["grouped starting cash", copy => { copy.starting_cash = "1,000"; }],
    ["a fractional fee", copy => { copy.fee_bps = 40.5; }],
    ["no fill model text", copy => { copy.fill_model = ""; }],
    ["the same starter twice", copy => { copy.starters[1].id = copy.starters[0].id; }],
    ["a digest that is not SHA-256", copy => { dual(copy).pack_sha256 = "abc"; }],
    ["one trade", copy => { dual(copy).trades.pop(); }],
    ["an original size not offered", copy => { dual(copy).original_percent = 30; }],
    ["the same size twice", copy => { dual(copy).sizes[1].percent = 5; }],
    ["a size over the whole balance", copy => { dual(copy).sizes[2].percent = 125; dual(copy).original_percent = 125; }],
    ["a buy before the last sale", copy => { dual(copy).trades[1].buy.index = 60; }],
    ["a sale before its buy", copy => { dual(copy).trades[0].sell.index = 30; }],
    ["a price in exponent form", copy => { dual(copy).trades[0].buy.price = "2E+1"; }],
    ["a negative price", copy => { dual(copy).trades[0].buy.price = "-20.5102500"; }],
    ["a sale with no word on its stop", copy => { delete (dual(copy).trades[0].sell as { stop?: unknown }).stop; }],
    ["a stop given as a number", copy => { Object.assign(gap(copy), { stop: 22.23 }); }],
    ["a stop sale above the lower of its stop and open, less slippage", copy => { gap(copy).stop = "20.19"; }],
    ["a stop sale below the lower of its stop and open, less slippage", copy => { gap(copy).open = "20.21"; }],
    ["a stop sale with no open", copy => { gap(copy).open = null; }],
    ["an open given as a number", copy => { Object.assign(gap(copy), { open: 20.2 }); }],
    ["a rule exit that names an open", copy => { dual(copy).trades[0].sell.open = "23.60"; }],
    ["no quantity for a trade", copy => { dual(copy).sizes[0].qty.pop(); }],
    ["a quantity of nothing", copy => { dual(copy).sizes[0].qty[0] = "0"; }],
    ["two gains", copy => { dual(copy).sizes[0].net[1] = "7.275224531971248"; dual(copy).sizes[0].final = "1014.320473149469030"; }],
    ["a final cash the results do not leave", copy => { dual(copy).sizes[0].final = "1000"; }],
    ["a grouped result", copy => { dual(copy).sizes[0].net[0] = "7,045"; }],
  ];
  const accepted = malformed.filter(([, edit]) => {
    const copy = structuredClone(saved);
    edit(copy);
    return readStarterRuns(copy) !== null;
  });
  expect(readStarterRuns(null)).toBeNull();
  expect(accepted.map(([why]) => why)).toEqual([]);
});

it("fails closed in plain words when the saved file is malformed", async () => {
  vi.resetModules();
  vi.doMock("./starterRuns.json", () => ({ default: { ...saved, starters: [{ id: "starter-dual-ma-crossover" }] } }));
  const { default: Panel } = await import("./StarterRunPanel");
  render(<Panel id="starter-dual-ma-crossover" title="Dual moving average" />);
  const trial = screen.getByRole("region", { name: "Dual moving average: what buy size changes" });
  expect(within(trial).getByRole("alert").textContent).toBe("Example unavailable. Its saved simulations could not be read.");
  expect(within(trial).queryByLabelText("Buy size")).toBeNull();
});

it("says the example could not load when its file cannot be fetched, and Use keeps working", async () => {
  vi.resetModules();
  vi.doMock("./StarterRunPanel", () => { throw new Error("offline"); });
  const { StarterPicker: FreshPicker } = await import("../strategies/StarterPicker");
  const pick = vi.fn();
  render(<FreshPicker variant="consumer" eager onPick={pick} loadStarters={async () => ({
    schema_version: "1", catalogue_version: "1", examples: shippedCatalogue() })} />);
  const card = await chooserRow("starter-range-breakout");
  fireEvent.click(within(card).getByRole("button", { name: see("starter-range-breakout") }));
  expect((await within(card).findByRole("alert")).textContent)
    .toBe("The example run could not load. Reload the page to try again.");
  fireEvent.click(within(card).getByRole("button", { name: "Use Range breakout" }));
  expect(pick).toHaveBeenCalledTimes(1);
});
