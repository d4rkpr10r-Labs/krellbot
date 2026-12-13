import { useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { OwnedStrategyForm } from "./OwnedStrategyForm";
import { buildOwnedStrategyPack, readOwnedStrategy, seedOwnedStrategyForm, VENUES } from "./ownedStrategy";
import { paperMarketAvailability, paperPairOptions } from "../paper/marketAvailability";

afterEach(cleanup);

it.each([
  ["hollaex", "BTC-USDT", /tier one.*BTC/i],
  ["hyperliquid", "UBTC-USDC", /bridged.*7 bps.*USDC/i],
] as const)("creates an explicit v2 draft for %s without losing its market on reload", (venue, pair, risk) => {
  const onApply = vi.fn();
  function Form() {
    const [state, change] = useState(seedOwnedStrategyForm());
    return <OwnedStrategyForm state={state} basePack={null} onApply={onApply} onStateChange={change}/>;
  }
  render(<Form/>);
  const select = screen.getByLabelText("Market venue") as HTMLSelectElement;
  expect(VENUES).toHaveLength(24);
  expect(select.options).toHaveLength(24);
  fireEvent.click(screen.getByRole("checkbox",{ name:/additional public paper markets/i }));
  expect(select.options).toHaveLength(26);
  fireEvent.change(select, {target:{value:venue}});
  screen.getByText(risk);
  const [doc, errors] = onApply.mock.calls.at(-1)!;
  expect(errors).toEqual([]);
  expect(doc).toMatchObject({venue_registry_version:2,markets:[{venue,pair}]});
  const restored=readOwnedStrategy(doc)!;
  expect(restored).toMatchObject({venue,pair});
  expect(buildOwnedStrategyPack(restored,doc)).toEqual(doc);
  expect(readOwnedStrategy({...doc,venue_registry_version:1})).toBeNull();
  expect(buildOwnedStrategyPack({...restored,pair:"BTCUSD"},doc)).toBeNull();
  expect(buildOwnedStrategyPack({...restored,secondPair:"BTC-USD"},doc)).toBeNull();
  expect(paperPairOptions(venue)).toEqual([]);
  expect(paperPairOptions(venue, 2)).toEqual([pair]);
  for(const tf of ["1h","4h","1d"]) expect(paperMarketAvailability(venue,pair,tf)).toMatch(/scheduled public prices/i);
  expect(paperMarketAvailability(venue,"BTCUSD","1h")).toMatch(/not been verified/i);
});

it("shows the qualified USD pairs in the Coinbase picker",()=>{
  expect(paperPairOptions("coinbase")).toEqual(["BTC-USD", "ETH-USD"]);
  expect(paperPairOptions("coinbase", 2)).toEqual(expect.arrayContaining(["SOL-USD","LINK-USD"]));
});
