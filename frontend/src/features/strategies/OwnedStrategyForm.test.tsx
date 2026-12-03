import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import { OwnedStrategyForm } from "./OwnedStrategyForm";
import {
  INDICATOR_NAME,
  readOwnedStrategy,
  seedOwnedStrategyForm,
  seedOwnedStrategyPack,
  validateOwnedStrategyField,
  type OwnedStrategyFormState,
} from "./ownedStrategy";
import type { Pack } from "./client";

afterEach(cleanup);

type HarnessProps = {
  initial: OwnedStrategyFormState;
  basePack: Pack;
  onApply(pack: Pack | null, problems: string[]): void;
};

// Mirrors how the Editor hosts the form: the parent owns the state.
function Harness({ initial, basePack, onApply }: HarnessProps): React.JSX.Element {
  const [state, setState] = useState(initial);
  return (
    <OwnedStrategyForm
      state={state}
      basePack={basePack}
      onStateChange={setState}
      onApply={onApply}
    />
  );
}

function setup(state: OwnedStrategyFormState = seedOwnedStrategyForm()) {
  const onApply = vi.fn();
  // The Editor always pairs a form state with the pack built from that same
  // state (see handleStartOwnedStrategy), so mirror that alignment here.
  const basePack = seedOwnedStrategyPack(state.name);
  const aligned = { ...state, id: basePack.id as string };
  render(
    <Harness initial={aligned} basePack={basePack} onApply={onApply} />,
  );
  return { onApply, basePack, state: aligned };
}

function lastCall(onApply: ReturnType<typeof vi.fn>): [
  Record<string, unknown>,
  string[],
] {
  const [pack, problems] = lastCallRaw(onApply);
  expect(pack).not.toBeNull();
  return [pack as Record<string, unknown>, problems];
}

function lastCallRaw(onApply: ReturnType<typeof vi.fn>): [
  Record<string, unknown> | null,
  string[],
] {
  const last = onApply.mock.calls.at(-1);
  expect(last).toBeDefined();
  return last as unknown as [Record<string, unknown> | null, string[]];
}

describe("OwnedStrategyForm", () => {
  it("offers the verified spot pair spellings for each selected venue", () => {
    setup({ ...seedOwnedStrategyForm(), venue: "bybit", secondVenue: "okx" });
    const pairs = (label: RegExp) => {
      const input = screen.getByLabelText(label) as HTMLInputElement;
      return Array.from(input.list!.options, (option) => option.value);
    };
    expect(pairs(/^market pair/i)).toEqual(["BTCUSDT", "ETHUSDT", "SOLUSDT"]);
    expect(pairs(/optional second pair/i)).toEqual(["BTC-USDT", "ETH-USDT", "SOL-USDT"]);
  });

  it("renders every supported field", () => {
    setup();
    for (const label of [
      /recipe/i,
      /strategy name/i,
      /strategy id/i,
      /^market pair/i,
      /^market venue$/i,
      /optional second pair/i,
      /average length/i,
      /max account percent/i,
      /^protective stop$/i,
      /protective stop percent/i,
      /timeframe/i,
      /indicator type/i,
      /enter when/i,
      /exit when/i,
      /entry nesting/i,
      /exit nesting/i,
    ]) {
      expect(screen.getByLabelText(label)).toBeDefined();
    }
  });

  it("reports which pack fields each control owns", () => {
    setup();
    expect(screen.getByText(/close versus one indicator/i)).toBeDefined();
    expect(screen.getByText(/fast\/slow crossover/i)).toBeDefined();
    expect(screen.getByText(/paper-trading only/i)).toBeDefined();
    expect(screen.getByText(/validate before arm/i)).toBeDefined();
  });

  it("does not offer the fast length field on the single-average recipe", () => {
    const { onApply } = setup();
    expect(screen.queryByLabelText(/fast average length/i)).toBeNull();
    fireEvent.change(screen.getByLabelText(/^average length/i), {
      target: { value: "30" },
    });
    const [pack] = lastCall(onApply);
    expect(Object.keys(pack.indicators ?? {})).toEqual([INDICATOR_NAME]);
  });

  it("switching to the crossover recipe shows both periods and emits a two-indicator pack", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/^recipe/i), {
      target: { value: "ma_cross" },
    });
    const fastField = screen.getByLabelText(/^fast average length/i);
    expect(fastField).toBeDefined();
    fireEvent.change(fastField, { target: { value: "9" } });
    fireEvent.change(screen.getByLabelText(/^average length/i), {
      target: { value: "21" },
    });
    fireEvent.change(screen.getByLabelText(/indicator type/i), {
      target: { value: "ema" },
    });
    fireEvent.change(screen.getByLabelText(/enter when/i), {
      target: { value: "crosses_above" },
    });
    fireEvent.change(screen.getByLabelText(/exit when/i), {
      target: { value: "crosses_below" },
    });

    const [pack, problems] = lastCall(onApply);
    expect(problems).toEqual([]);
    // Two real generated indicator nodes, consumed by the entry and exit
    // comparisons as operands.
    expect(pack.indicators).toEqual({
      fast: { fn: "ema", src: "close", len: 9 },
      slow: { fn: "ema", src: "close", len: 21 },
    });
    expect(pack.entry).toEqual(["fast", "crosses_above", "slow"]);
    expect(pack.exit).toEqual(["fast", "crosses_below", "slow"]);
    expect(pack.risk).toEqual({
      max_account_pct: 25,
      stop: { type: "pct", pct: 5 },
    });
    expect(readOwnedStrategy(pack)).not.toBeNull();
    expect(readOwnedStrategy(pack)?.recipe).toBe("ma_cross");
  });

  it("refuses a crossover with a fast period at or above the slow period", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/recipe/i), {
      target: { value: "ma_cross" },
    });
    fireEvent.change(screen.getByLabelText(/fast average length/i), {
      target: { value: "20" },
    });
    const [pack, problems] = lastCallRaw(onApply);
    expect(pack).toBeNull();
    expect(problems.join(" ")).toMatch(/shorter than the slow/i);
    expect(
      screen.getByTestId("owned-strategy-form-problems").textContent,
    ).toMatch(/shorter than the slow/i);
  });

  it("refuses a non-numeric fast period instead of normalizing it", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/recipe/i), {
      target: { value: "ma_cross" },
    });
    fireEvent.change(screen.getByLabelText(/fast average length/i), {
      target: { value: "abc" },
    });
    const [pack, problems] = lastCallRaw(onApply);
    expect(pack).toBeNull();
    expect(problems.join(" ")).toMatch(/fast length/i);
  });

  it("edits length, entry and stop and emits a pack whose payload really changed", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/average length/i), {
      target: { value: "50" },
    });
    fireEvent.change(screen.getByLabelText(/enter when/i), {
      target: { value: "crosses_above" },
    });
    fireEvent.change(screen.getByLabelText(/exit when/i), {
      target: { value: "crosses_below" },
    });
    fireEvent.change(screen.getByLabelText(/protective stop percent/i), {
      target: { value: "2.5" },
    });

    const last = onApply.mock.calls.at(-1);
    expect(last).toBeDefined();
    const [pack, problems] = last as unknown as [
      Record<string, unknown>,
      string[],
    ];
    expect(problems).toEqual([]);
    expect(pack.indicators).toEqual({
      [INDICATOR_NAME]: { fn: "sma", src: "close", len: 50 },
    });
    expect(pack.entry).toEqual(["close", "crosses_above", INDICATOR_NAME]);
    expect(pack.exit).toEqual(["close", "crosses_below", INDICATOR_NAME]);
    expect(pack.risk).toEqual({
      max_account_pct: 25,
      stop: { type: "pct", pct: 2.5 },
    });
    expect(readOwnedStrategy(pack)).not.toBeNull();
  });

  it("switching to EMA changes the indicator fn", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/indicator type/i), {
      target: { value: "ema" },
    });
    const [pack] = onApply.mock.calls.at(-1) as unknown as [
      Record<string, unknown>,
      string[],
    ];
    expect(pack.indicators).toEqual({
      [INDICATOR_NAME]: { fn: "ema", src: "close", len: 20 },
    });
  });

  it("changing timeframe and pair changes the pack payload", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/timeframe/i), {
      target: { value: "1d" },
    });
    fireEvent.change(screen.getByLabelText(/^market pair/i), {
      target: { value: "XETHZUSD" },
    });
    const [pack] = onApply.mock.calls.at(-1) as unknown as [
      Record<string, unknown>,
      string[],
    ];
    expect(pack.timeframe).toBe("1d");
    expect(pack.markets).toEqual([{ venue: "kraken", pair: "XETHZUSD" }]);
  });

  it("emits an ATR stop when the protective stop kind is atr", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/^protective stop$/i), {
      target: { value: "atr" },
    });
    fireEvent.change(screen.getByLabelText(/atr stop length/i), {
      target: { value: "14" },
    });
    fireEvent.change(screen.getByLabelText(/atr stop multiplier/i), {
      target: { value: "2.5" },
    });
    const [pack, problems] = lastCall(onApply);
    expect(problems).toEqual([]);
    expect(pack.risk).toEqual({
      max_account_pct: 25,
      stop: { type: "atr", len: 14, mult: 2.5 },
    });
    expect(readOwnedStrategy(pack as Pack)?.stopKind).toBe("atr");
  });

  it("emits coinbase market and optional second market from the guided fields", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/^market venue$/i), {
      target: { value: "coinbase" },
    });
    fireEvent.change(screen.getByLabelText(/^market pair/i), {
      target: { value: "BTC-USD" },
    });
    fireEvent.change(screen.getByLabelText(/optional second pair/i), {
      target: { value: "XXBTZUSD" },
    });
    fireEvent.change(screen.getByLabelText(/second venue/i), {
      target: { value: "kraken" },
    });
    const [pack, problems] = lastCall(onApply);
    expect(problems).toEqual([]);
    expect(pack.markets).toEqual([
      { venue: "coinbase", pair: "BTC-USD" },
      { venue: "kraken", pair: "XXBTZUSD" },
    ]);
  });

  it("emits all/any confirm nesting around the primary entry leaf", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/entry nesting/i), {
      target: { value: "all" },
    });
    fireEvent.change(screen.getByLabelText(/entry confirm when/i), {
      target: { value: ">" },
    });
    fireEvent.change(screen.getByLabelText(/entry confirm threshold/i), {
      target: { value: "100" },
    });
    const [pack, problems] = lastCall(onApply);
    expect(problems).toEqual([]);
    expect(pack.entry).toEqual({
      all: [
        ["close", ">", INDICATOR_NAME],
        ["close", ">", 100],
      ],
    });
    expect(readOwnedStrategy(pack as Pack)?.entryNesting).toBe("all");
  });

  it("offers remaining guided indicator fns beyond sma and ema", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/indicator type/i), {
      target: { value: "wma" },
    });
    const [pack] = lastCall(onApply);
    expect(pack.indicators).toEqual({
      [INDICATOR_NAME]: { fn: "wma", src: "close", len: 20 },
    });
  });

  it("refuses to emit a pack for an invalid length and keeps reporting the problem", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/average length/i), {
      target: { value: "1" },
    });
    const [pack, problems] = onApply.mock.calls.at(-1) as unknown as [
      Record<string, unknown> | null,
      string[],
    ];
    expect(pack).toBeNull();
    expect(problems.join(" ")).toMatch(/between 2 and 599/);
    expect(
      screen.getByTestId("owned-strategy-form-problems").textContent,
    ).toMatch(/between 2 and 599/);

    // Recovering emits a valid pack again.
    fireEvent.change(screen.getByLabelText(/average length/i), {
      target: { value: "30" },
    });
    const [recovered, recoveredProblems] = onApply.mock.calls.at(-1) as unknown as [
      Record<string, unknown>,
      string[],
    ];
    expect(recoveredProblems).toEqual([]);
    expect(recovered.indicators).toEqual({
      [INDICATOR_NAME]: { fn: "sma", src: "close", len: 30 },
    });
  });

  it("refuses a non-numeric stop percent", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/protective stop percent/i), {
      target: { value: "abc" },
    });
    const [pack, problems] = onApply.mock.calls.at(-1) as unknown as [
      Record<string, unknown> | null,
      string[],
    ];
    expect(pack).toBeNull();
    expect(problems.join(" ")).toMatch(/stop percent/i);
  });

  it("reflects a rename in the emitted pack label", () => {
    const { onApply } = setup();
    fireEvent.change(screen.getByLabelText(/strategy name/i), {
      target: { value: "Renamed" },
    });
    const [pack, problems] = onApply.mock.calls.at(-1) as unknown as [
      Record<string, unknown>,
      string[],
    ];
    expect(problems).toEqual([]);
    expect(pack.label).toBe("Renamed");
  });

  it("keeps the base pack's id and author so Save edits the same strategy", () => {
    const { onApply, basePack } = setup();
    fireEvent.change(screen.getByLabelText(/max account percent/i), {
      target: { value: "60" },
    });
    const [pack] = onApply.mock.calls.at(-1) as unknown as [
      Record<string, unknown>,
      string[],
    ];
    expect(pack.id).toBe(basePack.id);
    expect(pack.author).toBe(basePack.author);
    expect(validateOwnedStrategyField("id", pack.id as string)).toBeUndefined();
  });
});
