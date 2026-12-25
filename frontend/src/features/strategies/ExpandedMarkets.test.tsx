/**
 * Strategies' opt-in to the registry v2 public paper markets: the default
 * venue list and pair suggestions stay as they are until the person opts
 * in; then each additional market's only pair, the one-market rule and its
 * paper fee show before anything is chosen. In-memory form state only.
 */
import { useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { OwnedStrategyForm } from "./OwnedStrategyForm";
import { buildOwnedStrategyPack, readOwnedStrategy, seedOwnedStrategyForm, VENUES, type OwnedStrategyFormState } from "./ownedStrategy";
import type { Pack } from "./client";
import expanded from "../paper/expandedCoverage.json";
import { paperMarketAvailability, paperPairOptions } from "../paper/marketAvailability";

afterEach(cleanup);

function setup(initial: OwnedStrategyFormState = seedOwnedStrategyForm(), basePack: Pack = {}) {
  const onApply = vi.fn();
  function Form() {
    const [state, change] = useState(initial);
    return <OwnedStrategyForm state={state} basePack={basePack} onApply={onApply} onStateChange={change} />;
  }
  render(<Form />);
  return { onApply, venue: screen.getByLabelText("Market venue") as HTMLSelectElement };
}

function optIn(): HTMLInputElement {
  return screen.getByRole("checkbox", { name: /additional public paper markets/i }) as HTMLInputElement;
}

function suggestions(): string[] {
  const input = screen.getByLabelText(/^market pair/i) as HTMLInputElement;
  return Array.from(input.list!.options, (option) => option.value);
}

function lastPack(onApply: ReturnType<typeof vi.fn>): Pack {
  const [pack, problems] = onApply.mock.calls.at(-1)!;
  expect(problems).toEqual([]);
  return pack as Pack;
}

it("keeps the default venues and pair suggestions until the person opts in", () => {
  const { venue } = setup({ ...seedOwnedStrategyForm(), venue: "coinbase", pair: "BTC-USD" });
  expect(VENUES).toHaveLength(24);
  expect(Array.from(venue.options, (option) => option.value)).toEqual([...VENUES]);
  expect(suggestions()).toEqual(["BTC-USD", "ETH-USD"]);
  expect(optIn().checked).toBe(false);
  expect(screen.queryByTestId("owned-strategy-public-markets")).toBeNull();
});

it("shows each additional market's only pair, the one-market rule and its paper fee before choosing", () => {
  const { venue } = setup({ ...seedOwnedStrategyForm(), venue: "coinbase", pair: "BTC-USD" });
  fireEvent.click(optIn());

  const box = screen.getByTestId("owned-strategy-public-markets");
  const note = box.textContent ?? "";
  // No keys or account: said of the two public venues only, which have no
  // live path in any release, and true whichever release is installed.
  const access = screen.getByTestId("owned-strategy-public-access").textContent ?? "";
  expect(access).toMatch(/^Hyperliquid and HollaEx run in paper trading with public prices and simulated fills/);
  expect(access).toMatch(/no keys or account/i);
  expect(access).not.toMatch(/coinbase/i);
  expect(note).toMatch(/paper fees are estimates, not your account's terms/i);
  const coinbase = Array.from(box.querySelectorAll("li"), (item) => item.textContent ?? "").filter((line) => /coinbase/i.test(line));
  expect(coinbase).toHaveLength(1);
  expect(coinbase[0]).not.toMatch(/keys|account|live/i);
  // The screens' release words live in frontend/src/release/ only.
  expect(note).not.toMatch(/paper[- ]only|this release|live trading/i);
  for (const name of ["hyperliquid", "hollaex"] as const) {
    const row = expanded[name];
    for (const pair of Object.keys(row.instruments)) expect(note).toContain(`${pair} only`);
    expect(note).toContain(row.fee_basis);
    if (row.fee_bps !== null) expect(note).toContain(`${row.fee_bps} bps`);
  }
  expect(note).toMatch(/one market/i);
  expect(note).toMatch(/SOL-USD.*LINK-USD/);
  expect(note).toMatch(/bridged/i);
  expect(Array.from(venue.options, (option) => option.value)).toEqual([...VENUES, "hyperliquid", "hollaex"]);
  expect(suggestions()).toEqual(["BTC-USD", "ETH-USD", "SOL-USD", "LINK-USD"]);
});

it.each([
  ["hollaex", "BTC-USDT"],
  ["hyperliquid", "UBTC-USDC"],
] as const)("creates an explicit registry v2 draft for %s and reads it back", (name, pair) => {
  const { onApply, venue } = setup();
  fireEvent.click(optIn());
  fireEvent.change(venue, { target: { value: name } });

  const doc = lastPack(onApply);
  expect(doc).toMatchObject({ venue_registry_version: 2, markets: [{ venue: name, pair }] });
  expect(screen.getByTestId("owned-strategy-public-markets").textContent).toMatch(/registry v2/i);
  expect((screen.getByLabelText(/^market pair/i) as HTMLInputElement).value).toBe(pair);
  expect((screen.getByLabelText(/^market pair/i) as HTMLInputElement).readOnly).toBe(true);
  // The read-only pair says why it can't be typed, and how to type another.
  expect(screen.getByTestId("owned-strategy-pair-hint").textContent).toBe(
    "Set by this venue: its only paper pair. Choose an original venue to enter another pair.",
  );
  expect(optIn().disabled).toBe(true);
  const restored = readOwnedStrategy(doc)!;
  expect(restored).toMatchObject({ venue: name, pair });
  expect(buildOwnedStrategyPack(restored, doc)).toEqual(doc);
  expect(readOwnedStrategy({ ...doc, venue_registry_version: 1 })).toBeNull();
  expect(readOwnedStrategy({ ...doc, markets: [{ venue: name, pair }, { venue: "kraken", pair: "XXBTZUSD" }] })).toBeNull();
  expect(buildOwnedStrategyPack({ ...restored, pair: "BTCUSD" }, doc)).toBeNull();
  expect(buildOwnedStrategyPack({ ...restored, secondPair: "BTC-USD" }, doc)).toBeNull();
  expect(paperPairOptions(name)).toEqual([]);
  expect(paperPairOptions(name, 2)).toEqual([pair]);
  for (const timeframe of ["1h", "4h", "1d"]) {
    expect(paperMarketAvailability(name, pair, timeframe)).toMatch(/scheduled public prices/i);
  }
  expect(paperMarketAvailability(name, "BTCUSD", "1h")).toMatch(/not been verified/i);
});

it("keeps a saved registry v2 draft's market and marker without the opt-in", () => {
  const { onApply } = setup();
  fireEvent.click(optIn());
  fireEvent.change(screen.getByLabelText("Market venue"), { target: { value: "hyperliquid" } });
  const saved = lastPack(onApply);
  cleanup();

  // A fresh form, as when the draft is opened again: nothing was opted in.
  const reopened = setup(readOwnedStrategy(saved)!, saved);
  expect(reopened.venue.value).toBe("hyperliquid");
  expect(optIn().checked).toBe(true);
  fireEvent.change(screen.getByLabelText(/^strategy name/i), { target: { value: "Renamed public plan" } });
  expect(lastPack(reopened.onApply)).toMatchObject({
    label: "Renamed public plan",
    venue_registry_version: 2,
    markets: [{ venue: "hyperliquid", pair: "UBTC-USDC" }],
  });
});

it("returns to the default registry when an original venue is chosen", () => {
  const { onApply, venue } = setup();
  fireEvent.click(optIn());
  fireEvent.change(venue, { target: { value: "hollaex" } });
  fireEvent.change(venue, { target: { value: "coinbase" } });

  const doc = lastPack(onApply);
  expect(doc).not.toHaveProperty("venue_registry_version");
  expect(doc.markets).toEqual([{ venue: "coinbase", pair: "BTC-USD" }]);
  expect(optIn().disabled).toBe(false);
  expect((screen.getByLabelText(/^market pair/i) as HTMLInputElement).readOnly).toBe(false);
  expect(screen.getByTestId("owned-strategy-pair-hint").textContent).toBe("Use the exchange symbol, such as XXBTZUSD or BTC-USD.");
});

it.each(["SOL-USD", "LINK-USD"])("keeps the additional Coinbase pair %s in the default pack format", (pair) => {
  const { onApply, venue } = setup();
  fireEvent.click(optIn());
  fireEvent.change(venue, { target: { value: "coinbase" } });
  fireEvent.change(screen.getByLabelText(/^market pair/i), { target: { value: pair } });

  const doc = lastPack(onApply);
  expect(doc).not.toHaveProperty("venue_registry_version");
  expect(doc.markets).toEqual([{ venue: "coinbase", pair }]);
  expect(readOwnedStrategy(doc)).toMatchObject({ venue: "coinbase", pair });
});

it("keeps Hyperliquid and HollaEx out of a two-market strategy and says why", () => {
  const { venue } = setup({ ...seedOwnedStrategyForm(), secondVenue: "coinbase", secondPair: "BTC-USD" });
  fireEvent.click(optIn());
  expect(Array.from(venue.options, (option) => option.value)).toEqual([...VENUES]);
  expect(screen.getByTestId("owned-strategy-public-markets").textContent).toMatch(/clear the second pair/i);
});
