import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForwardAccount } from "../strategies/ForwardAccount";
import { StrategyExplanation } from "../strategies/StrategyExplanation";
import examples from "../strategies/paperPlanExamples.json";
import { spotSummary } from "./RunSummary";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const saved = [
  ["grid", "grid", /Kraken.*SUI\/USD/, /low below.*high above/i, /20%.*starting.*10 → 12.*50%.*8 → 10.*50%/, /30% below/, /pending exit/i],
  ["depth", "grid", /Kraken.*SUI\/USD/, /recorded asks.*bids/i, /20%.*starting.*10 → 12/, /30% below/, /depth/i],
  ["basket", "basket", /BTC\/USD.*ETH\/USD/, /BTC\/USD.*0\.05 percentage points/i, /50% BTC.*30% ETH.*20% USD/, /20% below/, /aligned/i],
  ["short", "margin", /Binance.*BTC\/USDT/, /borrowed short/i, /20%.*2×/, /10% above.*liquidation/i, /borrow rates/i],
  ["perpetualLong", "margin", /Binance.*BTC\/USDT/, /long perpetual/i, /20%.*2×/, /10% below.*liquidation/i, /funding rates/i],
  ["perpetualShort", "margin", /Binance.*BTC\/USDT/, /short perpetual/i, /20%.*2×/, /10% above.*liquidation/i, /funding rates/i],
] as const;

it.each(saved)("reviews %s in Strategies and before account setup from the same saved fields",
  (key,kind,market,trigger,size,loss,blocks)=>{
    const pack=examples[key];
    const bytes=JSON.stringify(pack);
    const summary=spotSummary(bytes);
    expect(summary.market).toMatch(market);
    expect(summary.market).toContain("1h");
    expect(summary.trigger).toMatch(trigger);
    expect(summary.trigger).toMatch(/average of close over the last 2 bars/);
    expect(summary.trigger).toMatch(/close price is at most 0/);
    expect(summary.size).toMatch(size);
    expect(summary.loss).toMatch(loss);
    expect(summary.blocks).toMatch(blocks);
    expect(summary.blocks).toMatch(/submit/i);
    expect(summary.blocks).toMatch(/freeze/i);
    expect(summary.loss).toMatch(/whole paper balance/i);
    const fetch=vi.fn();
    vi.stubGlobal("fetch",fetch);
    const ui=render(<StrategyExplanation bytes={bytes} revisionId="saved"/>);
    const preview=screen.getByTestId("paper-run-summary");
    expect(preview.querySelectorAll("dt")).toHaveLength(5);
    expect(Array.from(preview.querySelectorAll("dd"),d=>d.textContent)).toEqual(Object.values(summary));
    expect(ui.container.textContent).not.toMatch(/cannot go short|signal bar's close|account per entry/);
    expect(screen.getByTestId("strategy-explanation-allocation").textContent).toBe(summary.size);
    expect(screen.getByTestId("strategy-explanation-stop").textContent).toBe(summary.loss);
    ui.rerender(<ForwardAccount pack={pack} revision={"a".repeat(64)} kind={kind} render={()=>null}/>);
    fireEvent.click(screen.getByText("Forward paper account"));
    const review=screen.getByTestId("paper-run-summary");
    expect(Array.from(review.querySelectorAll("dd"),d=>d.textContent)).toEqual(Object.values(summary));
    expect(review.compareDocumentPosition(screen.getByText("Read account")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(fetch).not.toHaveBeenCalled();
  });

it("reads changed terms and indicator periods instead of the catalogue title",()=>{
  const pack=structuredClone(examples.perpetualShort);
  pack.label="Borrowed short";
  pack.execution.margin.side="long";
  pack.execution.margin.leverage=4;
  pack.indicators.mean.len=9;
  pack.risk.max_account_pct=15;
  pack.risk.stop.pct=3;
  const review=spotSummary(JSON.stringify(pack));
  expect(review.trigger).toMatch(/long perpetual.*9 bars/i);
  expect(review.size).toMatch(/15%.*4×/);
  expect(review.loss).toMatch(/3% below/);
});

it("preserves fine grid prices without comparing them as floating point numbers",()=>{
  const pack=structuredClone(examples.grid);
  pack.execution.entries[0].limit_price="999999999999.000000000001";
  pack.execution.grid.sell_limits[0]="999999999999.000000000002";
  expect(spotSummary(JSON.stringify(pack)).size).toContain("999999999999.000000000001 → 999999999999.000000000002");
});

it.each([
  ["short",{execution:{...examples.short.execution,margin:{...examples.short.execution.margin,side:"long"}}}],
  ["perpetualLong",{execution:{...examples.perpetualLong.execution,grid:examples.grid.execution.grid}}],
  ["perpetualShort",{execution:{...examples.perpetualShort.execution,margin:{...examples.perpetualShort.execution.margin,leverage:101}}}],
  ["grid",{execution:{...examples.grid.execution,grid:{model:"grid_cross",sell_limits:["10","12"]}}}],
  ["depth",{execution:{...examples.depth.execution,entries:[examples.depth.execution.entries[0]]}}],
  ["depth",{entry:["unverified",">",0]}],
  ["basket",{mode:{...examples.basket.mode,threshold_pct:0}}],
  ["basket",{markets:[{venue:"kraken",pair:"BTCUSD"},{venue:"kraken",pair:"SOLUSD"}]}],
  ["basket",{risk:{...examples.basket.risk,max_account_pct:79}}],
  ["basket",{mode:{...examples.basket.mode,targets:[{symbol:"USD",weight_pct:100}]}}],
] as const)("does not invent a review for malformed %s evidence",(key,edit)=>{
  const saved={...examples[key],...edit};
  const review=spotSummary(JSON.stringify(saved));
  expect([review.trigger,review.size,review.loss]).toEqual(["Unknown","Unknown","Unknown"]);
});

it("shows alternatives for a grid but keeps all shared basket markets together",()=>{
  const other={venue:"binance",pair:"BTCUSDT"};
  const pack={...examples.grid,markets:[...examples.grid.markets,other]};
  expect(spotSummary(JSON.stringify(pack)).market).toMatch(/Choose one.*SUI\/USD.*BTC\/USDT/);
  expect(spotSummary(JSON.stringify(pack),other).market).not.toContain("SUI/USD");
  expect(spotSummary(JSON.stringify(examples.basket),examples.basket.markets[0]).market).toMatch(/BTC\/USD.*ETH\/USD/);
});

it("a mismatched kind cannot attach a verified grid review to a margin account",()=>{
  render(<ForwardAccount pack={examples.grid} revision={"a".repeat(64)} kind="margin" render={()=>null}/>);
  fireEvent.click(screen.getByText("Forward paper account"));
  expect(screen.getByTestId("paper-run-summary").textContent).toContain("Order sizeUnknown");
});

it("omits the scheduled pricing and hourly-check promises from forward plans",()=>{
  render(<StrategyExplanation bytes={JSON.stringify(examples.grid)} revisionId="saved"/>);
  expect(screen.queryByTestId("spot-contract")).toBeNull();
});
