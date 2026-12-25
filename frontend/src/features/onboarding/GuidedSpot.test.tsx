import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { formatPrice } from "../../components/format/decimalFormat";
import { AppHome } from "../../shell/AppHome";
import example from "./ethStopExample.json";
import { readExample } from "./GuidedSpot";

const TITLE = "What happens when ETH opens below a stop?";
const RULES = [
  ["static_v1", "Static v1 · keep the entry stop"],
  ["ratcheted_v1", "Ratcheted v1 · raise on continuing entries"],
] as const;

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.doUnmock("./GuidedSpot");
  vi.doUnmock("./ethStopExample.json");
  vi.resetModules();
});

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

it("shows the saved ETH stop answers at every distance before a session connects, then resets and closes", async () => {
  const navigate = vi.fn();
  render(<AppHome sessionPending onNavigate={navigate} />);
  const watched = isolate();
  const toggle = screen.getByRole("button", { name: "Try a stop example" });
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(toggle);
  // The label stays; aria-expanded says whether the example is open.
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  expect(toggle.textContent).toBe("Try a stop example");
  const trial = await screen.findByRole("region", { name: TITLE });
  expect(document.getElementById(toggle.getAttribute("aria-controls")!)?.contains(trial)).toBe(true);
  await waitFor(() => expect(document.activeElement).toBe(within(trial).getByRole("heading", { name: TITLE })));
  // A hairline groups it inside the hero: no shell panel (section[class^="kbot-"]) nests in it.
  expect(trial.matches('section[class^="kbot-"], section[class*=" kbot-"]')).toBe(false);
  expect(trial.querySelector('section[class^="kbot-"], section[class*=" kbot-"]')).toBeNull();
  const text = () => trial.textContent ?? "";
  expect(text()).toContain("24 made-up hourly candles for ETH-USD on Coinbase, not market data, a forecast or a result");
  expect(text()).toContain("Bars count from 0, as Why different? counts them.");
  expect(text()).toContain("Bar 9 closed at 3601.79 USD. Bar 10 opened at 3061.52 USD and fell to 3009.57 USD.");
  expect(text()).toContain("Each distance shows a simulation saved from the backtest engine. Choosing one recalculates nothing");
  expect(text()).toContain(example.fill_model);
  expect(text()).toContain("starts with 1,000.00 USD, pays a 1.20% fee and 0.05% slippage on each fill");
  const status = within(trial).getByRole("status");
  // The comparison's divergence at the original distance, as docs/paper-comparison.md tells it.
  expect(status.textContent).toBe("2 × ATR: the ratcheted stop sold on bar 10, the static stop on bar 11.");
  const card = (name: string) => within(trial).getByRole("heading", { name }).parentElement!.textContent ?? "";
  expect(card(RULES[1][1])).toContain("Stop at the open of bar 10: 3403.1130127 USD");
  expect(card(RULES[1][1])).toContain("Bar 10 opened below the stop, so the stop sold at that open, less slippage.");
  expect(card(RULES[1][1])).toContain("Stop sold on bar 10 at 3059.9892400 USD");
  expect(card(RULES[0][1])).toContain("Stop at the open of bar 10: 2963.885 USD");
  expect(card(RULES[0][1])).toContain(
    "Bar 11 opened at 2653.73 USD, below the stop, so the stop sold at that open, less slippage, instead of the queued exit.");
  // A stop rounds on screen; its exact saved value, as the docs print it, is on hover.
  expect(within(trial).getByText("3403.1130127 USD").title).toBe("3403.11301269531268 USD");
  expect(within(trial).getByText("3059.9892400 USD").title).toBe("");
  expect(card(RULES[0][1])).toContain("Stop sold on bar 11 at 2652.4031350 USD");

  // Each choice shows that distance's stored answers, nothing computed.
  const distance = within(trial).getByLabelText("Stop distance") as HTMLSelectElement;
  expect([...distance.options].map(option => option.textContent))
    .toEqual(["1 × ATR", "2 × ATR (original)", "4 × ATR", "7 × ATR"]);
  for (const stored of example.distances) {
    fireEvent.change(distance, { target: { value: String(stored.atr) } });
    for (const [id, name] of RULES) {
      const rule = stored[id];
      expect(card(name)).toContain(example.stop_models[id]);
      expect(card(name)).toContain(`Stop at the open of bar 10: ${formatPrice(rule.stop, "USD")}`);
      expect(card(name)).toContain(`Stop sold on bar ${rule.first_stop.index} at ${formatPrice(rule.first_stop.price, "USD")}`);
    }
  }
  expect(status.textContent).toBe("7 × ATR: both stops sold on bar 11.");
  expect(card(RULES[1][1])).toContain("The low of bar 10 stayed above the stop.");

  const reset = within(trial).getByRole("button", { name: "Reset stop distance" });
  fireEvent.click(reset);
  expect(distance.value).toBe("2");
  expect(document.activeElement).toBe(distance);
  expect((reset as HTMLButtonElement).disabled).toBe(true);
  expect(status.textContent).toBe("2 × ATR: the ratcheted stop sold on bar 10, the static stop on bar 11.");

  fireEvent.click(toggle);
  expect(screen.queryByRole("region", { name: TITLE })).toBeNull();
  expect(document.activeElement).toBe(toggle);
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  // Home is as it was: one primary action, no navigation, no request, nothing stored.
  expect(screen.getAllByTestId("app-home-cta-paper").map(cta => cta.textContent)).toEqual(["Start with a free paper strategy"]);
  for (const spy of [navigate, ...watched]) expect(spy).not.toHaveBeenCalled();
});

it("refuses a saved example its sentences cannot describe", () => {
  expect(readExample(example)).not.toBeNull();
  type Copy = typeof example;
  // At 2 × ATR the ratcheted stop (3403.11…) sells at bar 10's open and the static stop (2963.885) at bar 11's.
  const atOpen = (copy: Copy) => copy.distances[1].ratcheted_v1;
  const held = (copy: Copy) => copy.distances[1].static_v1;
  const stopAt = (rule: { stop: string; first_stop: { trigger: string } }, price: string) => {
    rule.stop = price;
    rule.first_stop.trigger = price;
  };
  // One edit per check, each leaving every other check satisfied.
  const malformed: [string, (copy: Copy) => void][] = [
    ["a newer schema", copy => { copy.schema = 2; }],
    ["no distances", copy => { copy.distances = []; }],
    ["an original distance not offered", copy => { copy.original_atr = 3; }],
    ["a grouped price", copy => { copy.candles["10"].open = "3,061.52"; }],
    ["bar 10's low above its open", copy => { copy.candles["10"].low = "3100"; }],
    ["a price in exponent form", copy => { held(copy).first_stop.price = "1E+3"; }],
    ["a trigger other than the stop", copy => { held(copy).first_stop.trigger = "2900"; }],
    ["a sale at the open with the position still long", copy => { atOpen(copy).position = "long"; }],
    ["a sale at the open with an exit still queued", copy => { atOpen(copy).queued = "exit"; }],
    ["a sale at the open on another bar", copy => { atOpen(copy).first_stop.index = 11; }],
    ["a sale at the open of a bar that opened above the stop", copy => { stopAt(atOpen(copy), "3000"); }],
    ["a sale at the open for more than the open less slippage", copy => { atOpen(copy).first_stop.price = "3061.52"; }],
    ["a sale at the open for less than the open less slippage", copy => { atOpen(copy).first_stop.price = "1"; }],
    ["a held stop with the position flat", copy => { held(copy).position = "flat"; }],
    ["a held stop with the exit queued under another name", copy => { held(copy).queued = "sell"; }],
    ["a held stop sold on bar 10", copy => { held(copy).first_stop.index = 10; }],
    ["a held stop above bar 10's low", copy => { stopAt(held(copy), "3020"); }],
    ["a held stop below bar 11's open", copy => { stopAt(held(copy), "2600"); }],
    ["a held stop sold below bar 11's open less slippage", copy => { held(copy).first_stop.price = "0.01"; }],
    ["a held stop sold at bar 11's open without slippage", copy => { held(copy).first_stop.price = "2653.73"; }],
  ];
  const accepted = malformed.filter(([, edit]) => {
    const copy = structuredClone(example);
    edit(copy);
    return readExample(copy) !== null;
  });
  expect(readExample(null)).toBeNull();
  expect(accepted.map(([why]) => why)).toEqual([]);
});

it("fails closed in plain words when the saved example is malformed", async () => {
  vi.resetModules();
  vi.doMock("./ethStopExample.json", () => ({ default: { ...example, distances: [{ atr: 2 }] } }));
  const { default: GuidedSpot } = await import("./GuidedSpot");
  render(<GuidedSpot />);
  const trial = screen.getByRole("region", { name: TITLE });
  expect(within(trial).getByRole("alert").textContent).toBe("Example unavailable. Its saved simulations could not be read.");
  expect(within(trial).queryByLabelText("Stop distance")).toBeNull();
  expect(trial.textContent).not.toMatch(/\d{4}\./);
});

it("says the example could not load when its file cannot be fetched, and Home keeps working", async () => {
  vi.resetModules();
  vi.doMock("./GuidedSpot", () => { throw new Error("offline"); });
  const { AppHome: FreshHome } = await import("../../shell/AppHome");
  const navigate = vi.fn();
  render(<FreshHome sessionFailed onNavigate={navigate} />);
  fireEvent.click(screen.getByRole("button", { name: "Try a stop example" }));
  expect((await screen.findByText(/could not load/)).textContent)
    .toBe("The stop example could not load. Reload the page to try again.");
  fireEvent.click(screen.getByTestId("app-home-cta-packs"));
  expect(navigate).toHaveBeenCalledWith("packs");
});

it("closes when the starter chooser replaces Home's links, so going back does not reopen it", async () => {
  render(<AppHome onNavigate={vi.fn()} loadStarters={() => new Promise(() => {})} />);
  fireEvent.click(screen.getByRole("button", { name: "Try a stop example" }));
  await screen.findByRole("region", { name: TITLE });
  fireEvent.click(screen.getByTestId("app-home-cta-paper"));
  fireEvent.click(screen.getByTestId("paper-starter-chooser-dismiss"));
  expect(screen.getByRole("button", { name: "Try a stop example" }).getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByRole("region", { name: TITLE })).toBeNull();
});
