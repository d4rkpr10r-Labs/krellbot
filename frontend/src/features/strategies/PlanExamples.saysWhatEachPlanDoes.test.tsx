/**
 * Each plan example says, in plain words tied to its own plan, what it does,
 * what it needs, what it may spend and where it can run today. The words
 * make no performance claim and give no advice. The section mounts nothing
 * below its summary until it is first opened, and opening an example only
 * hands its plan to the editor: no request is made.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PLAN_EXAMPLES, PlanExamples, whereItRuns, type PlanExample } from "./PlanExamples";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

type Plan = {
  risk: { max_account_pct: number; stop: { pct: number } };
  markets: { venue: string; pair: string }[];
  mode?: { threshold_pct: number; targets: { symbol: string; weight_pct: number }[] };
  execution: {
    entries: { limit_price?: string }[];
    budget_schedule?: { installment_quote: string; cap_quote: string };
    grid?: { model: string; sell_limits: string[] };
    basket?: unknown;
    margin?: { product: string; side: string; leverage: number };
  };
};

const VENUES: Record<string, string> = { kraken: "Kraken", binance: "Binance" };
const QUOTES = ["USDT", "USD"];

function plan(example: PlanExample): Plan {
  return example.pack as unknown as Plan;
}

/** "SUIUSD" as people read it: "SUI/USD". */
function readable(pair: string): string {
  const quote = QUOTES.find((candidate) => pair.endsWith(candidate))!;
  return `${pair.slice(0, -quote.length)}/${quote}`;
}

function word(value: string | number): RegExp {
  return new RegExp(`(^|[^\\d.])${String(value).replace(".", "\\.")}([^\\d]|$)`);
}

/** The native disclosure reports its toggle a moment after the click. */
async function unfold(section: HTMLElement): Promise<void> {
  fireEvent.click(within(section).getByText("Plan examples"));
  await within(section).findByRole("combobox", { name: "Example plan" });
}

async function open(onOpen = vi.fn()): Promise<HTMLElement> {
  render(<PlanExamples onOpen={onOpen} draft="" unsavedWork={false} />);
  const section = screen.getByTestId("plan-examples");
  await unfold(section);
  return section;
}

describe("Plan examples", () => {
  it("mounts nothing below its summary until it is first opened", async () => {
    render(<PlanExamples onOpen={vi.fn()} draft="" unsavedWork={false} />);
    const section = screen.getByTestId("plan-examples");
    expect(within(section).queryByRole("combobox")).toBeNull();
    expect(within(section).queryByRole("status")).toBeNull();
    expect(within(section).queryByTestId("plan-examples-open")).toBeNull();
    await unfold(section);
    expect(within(section).getByRole("status").textContent).toBe("");
  });

  it.each(PLAN_EXAMPLES.map((example) => [example.title, example] as const))(
    "%s says what it does, needs, may spend and where it runs, from its own plan",
    async (_title, example) => {
      const section = await open();
      fireEvent.change(within(section).getByRole("combobox", { name: "Example plan" }), {
        target: { value: example.key },
      });
      const facts = within(section).getByTestId("plan-examples-facts");
      const shown = Array.from(facts.querySelectorAll("dt"), (term) => [
        term.textContent,
        term.nextElementSibling?.textContent,
      ]);
      expect(shown).toEqual([
        ["What it does", example.does],
        ["What it needs", example.needs],
        ["Spending cap", example.cap],
        ["Where it runs now", whereItRuns(example)],
      ]);
      const { risk, markets, mode, execution } = plan(example);
      const replay = execution.grid ? "Grid" : execution.basket ? "Basket" : execution.margin ? "Margin" : null;

      // Only a plan the paper engine runs on a schedule says Run; every other one names its replay.
      expect(example.runs).toBe(replay === null ? "scheduled" : "replay");
      expect(replay === null).toBe(execution.budget_schedule !== undefined);
      if (replay === null) {
        expect(whereItRuns(example)).toMatch(/^Scheduled paper, in Run\. /);
        expect(example.cap).toMatch(word(execution.budget_schedule!.cap_quote));
        expect(example.does).toMatch(word(execution.budget_schedule!.installment_quote));
      } else {
        expect(whereItRuns(example)).toMatch(/^Replay only, on a recording you supply\. /);
        expect(whereItRuns(example)).toContain(`use ${replay} replay under Run this strategy`);
        expect(example.needs).toContain("which you supply");
      }
      expect(example.cap).toContain(`${risk.max_account_pct}%`);

      // The venue, each market and whether an order book is needed.
      expect(example.needs).toContain(VENUES[markets[0].venue]);
      for (const market of markets) {
        expect(example.needs).toContain(readable(market.pair));
      }
      const book = execution.grid?.model === "depth_constrained";
      expect(example.needs.includes("No order book.")).toBe(!book);
      expect(example.needs.includes("order book at every bar close")).toBe(book);

      for (const entry of execution.entries) {
        if (entry.limit_price !== undefined) {
          expect(example.does).toMatch(word(entry.limit_price));
        }
      }
      for (const sale of execution.grid?.sell_limits ?? []) {
        expect(example.does).toMatch(word(sale));
      }
      if (mode) {
        expect(example.does).toContain(`${mode.threshold_pct} percentage points`);
        for (const target of mode.targets) {
          expect(example.does).toContain(`${target.weight_pct}% ${target.symbol}`);
        }
      }
      if (execution.margin) {
        expect(example.does).toContain(`${execution.margin.leverage}× leverage`);
        expect(example.does).toContain(execution.margin.side === "short" ? "short" : "buys");
        expect(example.does).toContain(execution.margin.product === "linear_perpetual" ? "perpetual" : "borrows");
      }
      // Where the stop sits, and whether it moves, as the engine and its replays place it.
      const stop = risk.stop.pct;
      if (replay === null) {
        // Raised to the rule at each close where the entry rule holds, which in these examples is every close.
        expect(example.does).toMatch(new RegExp(`${stop}% below each (later )?close where the entry rule holds`));
        expect(example.does).toContain("It never moves down.");
      } else if (replay === "Grid") {
        expect(example.does).toContain(`stop sits ${stop}% below its buy price and does not move`);
      } else if (replay === "Basket") {
        expect(example.does).toContain(`stop sits ${stop}% below the highest price it was bought at`);
      } else {
        const side = execution.margin!.side === "short" ? "above" : "below";
        expect(example.does).toContain(`a stop ${stop}% ${side} the entry price, which does not move`);
      }
    },
  );

  it("gives every example the rules its shared note describes", async () => {
    const section = await open();
    const note = within(section).getByText(/^In every example the entry rule/).textContent ?? "";
    expect(note).toContain("the average of the last two hourly closes is above zero");
    expect(note).toContain("a close at or below zero");
    for (const example of PLAN_EXAMPLES) {
      expect(example.pack.timeframe, example.title).toBe("1h");
      expect(example.pack.indicators, example.title).toEqual({ mean: { fn: "sma", src: "close", len: 2 } });
      expect(example.pack.entry, example.title).toEqual(["mean", ">", 0]);
      expect(example.pack.exit, example.title).toEqual(["close", "<=", 0]);
    }
  });

  it("makes no performance claim, gives no advice and never reads as a catalogue starter", async () => {
    const section = await open();
    const shared = within(section).getAllByText(/./, { selector: "p" }).map((node) => node.textContent ?? "");
    expect(shared.join(" ")).toContain("illustrative, not advice");
    for (const example of PLAN_EXAMPLES) {
      const words = [example.title, example.does, example.needs, example.cap, whereItRuns(example), ...shared].join(" ");
      for (const banned of [
        /forward paper/i,
        /profit/i,
        /performance/i,
        /recommend/i,
        /guarantee/i,
        /\bbest\b/i,
        /\bsafe\b/i,
        /\breturns?\b/i,
        /paper[- ]only/i,
        /this release/i,
        /live trading/i,
      ]) {
        expect(words, `${example.title}: ${banned}`).not.toMatch(banned);
      }
      expect(String(example.pack.origin)).not.toMatch(/^Shipped starter example\./);
    }
  });

  it("hands the chosen plan to the editor and makes no request", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const onOpen = vi.fn();
    const section = await open(onOpen);
    const example = PLAN_EXAMPLES[PLAN_EXAMPLES.length - 1];
    fireEvent.change(within(section).getByRole("combobox", { name: "Example plan" }), {
      target: { value: example.key },
    });
    fireEvent.click(within(section).getByRole("button", { name: `Open ${example.title} as a draft` }));
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpen.mock.calls[0][0]).toEqual({
      id: example.pack.id,
      label: example.title,
      description: example.does,
      pack: example.pack,
    });
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
