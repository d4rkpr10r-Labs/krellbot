/**
 * Under the chosen plan example, two example runs saved from the engine (planExampleRuns.json, kept true by
 * tests/test_plan_example_runs_match_the_engine.py) differ in one setting: the amount per buy, the account cap
 * or the basket's BTC weight. The person picks one and reads what that setting changed: the first fill, the
 * fills and fees, the ending cash and the open position. The runs load only when asked for, say their prices
 * are made up, recalculate nothing and change no draft: opening the example as a draft still opens the original.
 */
import type { JSX } from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { formatMoney, formatPrice, formatQuantity } from "../../components/format/decimalFormat";
import { PLAN_EXAMPLES, PlanExamples, type PlanExample } from "./PlanExamples";
import saved from "./planExampleRuns.json";

const loads = vi.hoisted(() => ({ count: 0 }));
vi.mock("./PlanExampleRunPanel", async (importOriginal) => {
  loads.count += 1;
  return importOriginal();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

type Run = (typeof saved.examples)["grid"]["runs"][number];
type Saved = { setting: string; quote: string; cash: string; runs: Run[] };

const stored = (example: PlanExample): Saved => (saved.examples as unknown as Record<string, Saved>)[example.key];

/** What the runs call their one setting, and how each value reads. */
function setting(example: PlanExample): { noun: string; label: (value: string | number) => string } {
  const { setting: kind, quote } = stored(example);
  const execution = example.pack.execution as { entries: unknown[] };
  if (kind === "installment") {
    const noun = execution.entries.length === 1 ? "amount per buy" : "amount per round of buys";
    return { noun, label: (value) => `${value} ${quote}` };
  }
  if (kind === "weight") {
    const coin = (example.pack.mode as { targets: { symbol: string }[] }).targets[0].symbol;
    return { noun: `${coin} weight`, label: (value) => `${value}%` };
  }
  return { noun: "account cap", label: (value) => `${value}%` };
}

const magnitude = (value: string) => value.replace(/^-/, "");

/** The figures a run shows, each as the screen formats it. */
function figures(example: PlanExample, run: Run): string[] {
  const { quote } = stored(example);
  const held = run.held.map((row) => formatQuantity(magnitude(row.qty), row.asset)!);
  return [
    `${run.first.side === "buy" ? "Bought" : "Sold"} ${formatQuantity(run.first.qty, run.first.asset)} at ${formatPrice(run.first.price, quote)}`,
    String(run.fills),
    formatMoney(run.fees, quote)!,
    formatMoney(run.cash, quote)!,
    ...(held.length ? held : ["None"]),
    ...(run.collateral === null ? [] : [formatMoney(run.collateral, quote)!]),
  ];
}

/*
 * What each example's runs say about where they come from and what they assume, written out here rather than
 * read from the saved file, so a changed label, source, side, fee or starting cash fails.
 */
const NOT_A_RESULT =
  "They are not market data, a forecast or a result to expect, and they do not show which setting is better.";
const SCHEDULED_NOTE =
  "Each run starts with 1,000.00 USD and pays a 0.40% fee on each fill, and its fill prices take 0.05% slippage " +
  "before rounding down. Ending cash leaves out the open position. Quantities, prices and fees round to made-up " +
  "order rules. Executable size is unknown.";
const GRID_NOTE =
  "Each run starts with 1,000.00 USD and pays a 0.20% fee on each fill. Ending cash leaves out the open position. " +
  "Executable size is unknown.";
const MARGIN_NOTE =
  "Each run starts with 1,000.00 USDT and pays a 0.05% fee on each fill. Ending cash leaves out the open position " +
  "and its collateral. A made-up 0.01% an hour of borrow interest or funding moves the collateral. Executable size " +
  "is unknown.";
const MARGIN_INTRO = "Two simulations saved from Margin replay, on the same 5 made-up hourly candles for BTC/USDT on Binance.";
const SCHEDULED_INTRO = (candles: number) =>
  `Two simulations saved from the paper engine that runs scheduled plans, on the same ${candles} made-up hourly ` +
  "candles for SUI/USD on Kraken.";
const SAYS: Record<string, { intro: string; differ: string; note: string }> = {
  recurring: { intro: SCHEDULED_INTRO(5), differ: "The runs differ only in the amount per buy.", note: SCHEDULED_NOTE },
  scaled: {
    intro: SCHEDULED_INTRO(5),
    differ: "The runs differ only in the amount per round of buys.",
    note: SCHEDULED_NOTE,
  },
  timed: { intro: SCHEDULED_INTRO(8), differ: "The runs differ only in the amount per buy.", note: SCHEDULED_NOTE },
  grid: {
    intro: "Two simulations saved from Grid replay, on the same 4 made-up hourly candles for SUI/USD on Kraken.",
    differ: "The runs differ only in the account cap.",
    note: GRID_NOTE,
  },
  book: {
    intro:
      "Two simulations saved from Grid replay, on the same 4 made-up hourly candles for SUI/USD on Kraken, with a " +
      "made-up order book at each close.",
    differ: "The runs differ only in the account cap.",
    note: GRID_NOTE,
  },
  basket: {
    intro:
      "Two simulations saved from Basket replay, on the same 4 made-up hourly candles for BTC/USD and ETH/USD on " +
      "Kraken.",
    differ: "The runs differ only in the BTC weight, and USD takes up the difference.",
    note:
      "Each run starts with 1,000.00 USD and pays a 0.40% fee on each fill. Ending cash leaves out the open " +
      "position. Executable size is unknown.",
  },
  borrowedShort: { intro: MARGIN_INTRO, differ: "The runs differ only in the account cap.", note: MARGIN_NOTE },
  longPerpetual: { intro: MARGIN_INTRO, differ: "The runs differ only in the account cap.", note: MARGIN_NOTE },
  shortPerpetual: { intro: MARGIN_INTRO, differ: "The runs differ only in the account cap.", note: MARGIN_NOTE },
};

const paragraphs = (runs: HTMLElement) => Array.from(runs.querySelectorAll("p"), (paragraph) => paragraph.textContent);

async function unfold(onOpen = vi.fn(), Shown: typeof PlanExamples = PlanExamples): Promise<HTMLElement> {
  render(<Shown onOpen={onOpen} draft="" unsavedWork={false} />);
  const section = screen.getByTestId("plan-examples");
  fireEvent.click(within(section).getByText("Plan examples"));
  await within(section).findByRole("combobox", { name: "Example plan" });
  return section;
}

function choose(section: HTMLElement, example: PlanExample): void {
  fireEvent.change(within(section).getByRole("combobox", { name: "Example plan" }), {
    target: { value: example.key },
  });
}

async function compare(section: HTMLElement, example: PlanExample): Promise<HTMLElement> {
  fireEvent.click(within(section).getByRole("button", { name: `Compare two example runs of ${example.title}` }));
  const heading = await within(section).findByRole("heading", {
    name: `${example.title}: what the ${setting(example).noun} changes`,
  });
  return heading.closest("section")!;
}

describe("Plan example runs", () => {
  it("loads the saved runs only when they are asked for", async () => {
    const section = await unfold();
    for (const example of PLAN_EXAMPLES) {
      choose(section, example);
      within(section).getByRole("button", { name: `Compare two example runs of ${example.title}` });
    }
    expect(within(section).queryByRole("heading")).toBeNull();
    expect(loads.count).toBe(0);
    await compare(section, PLAN_EXAMPLES[PLAN_EXAMPLES.length - 1]);
    expect(loads.count).toBe(1);
  });

  it.each(PLAN_EXAMPLES.map((example) => [example.title, example] as const))(
    "%s shows two runs that differ in one setting, and opening it as a draft opens the original",
    async (_title, example) => {
      const fetchSpy = vi.fn();
      vi.stubGlobal("fetch", fetchSpy);
      const onOpen = vi.fn();
      const section = await unfold(onOpen);
      choose(section, example);
      const runs = await compare(section, example);
      const heading = within(runs).getByRole("heading");
      await waitFor(() => expect(document.activeElement).toBe(heading));

      const { noun, label } = setting(example);
      const [original, other] = stored(example).runs;
      const picker = within(runs).getByLabelText(noun[0].toUpperCase() + noun.slice(1));
      expect(Array.from((picker as HTMLSelectElement).options, (option) => option.textContent)).toEqual([
        `${label(original.value)} (original)`,
        label(other.value),
      ]);
      const status = within(runs).getByRole("status");
      for (const figure of figures(example, original)) {
        expect(status.textContent).toContain(figure);
      }
      expect(within(runs).getByText(/^The runs differ only in/).textContent).toContain(
        `Open ${example.title} as a draft opens the original, with the ${noun} at ${label(original.value)}.`,
      );

      fireEvent.change(picker, { target: { value: "1" } });
      for (const figure of figures(example, other)) {
        expect(status.textContent).toContain(figure);
      }
      expect(onOpen).not.toHaveBeenCalled();

      fireEvent.click(within(section).getByRole("button", { name: `Open ${example.title} as a draft` }));
      expect(onOpen).toHaveBeenCalledTimes(1);
      expect(onOpen.mock.calls[0][0].pack).toEqual(example.pack);
      expect(fetchSpy).not.toHaveBeenCalled();
    },
  );

  it("shows the open position beside the ending cash, and a margin position's side and collateral", async () => {
    const section = await unfold();
    const short = PLAN_EXAMPLES.find((example) => example.key === "shortPerpetual")!;
    choose(section, short);
    const status = within(await compare(section, short)).getByRole("status");
    const terms = Array.from(status.querySelectorAll("dt"), (term) => term.textContent);
    expect(terms).toEqual(["First fill", "Fills", "Fees paid", "Ending cash", "Open position"]);
    const [original] = stored(short).runs;
    expect(status.querySelector("dt:last-of-type + dd")?.textContent).toBe(
      `${formatQuantity(magnitude(original.held[0].qty), "BTC")} short, with ` +
        `${formatMoney(original.collateral!, "USDT")} of collateral`,
    );
  });

  it("closes the runs when the example changes, leaving focus on the choice", async () => {
    const section = await unfold();
    const [first, second] = PLAN_EXAMPLES;
    choose(section, first);
    await compare(section, first);
    const choice = within(section).getByRole("combobox", { name: "Example plan" });
    choice.focus();
    choose(section, second);
    expect(within(section).queryByRole("heading")).toBeNull();
    expect(document.activeElement).toBe(choice);
    within(section).getByRole("button", { name: `Compare two example runs of ${second.title}` });
  });

  it("says the prices are made up and the runs simulated, and makes no performance claim or ranking", async () => {
    const section = await unfold();
    for (const example of PLAN_EXAMPLES) {
      choose(section, example);
      const runs = await compare(section, example);
      const words = runs.textContent ?? "";
      expect(words).toContain("made-up hourly candles");
      expect(words).toContain("They are not market data, a forecast or a result to expect");
      expect(words).toContain("they do not show which setting is better");
      expect(words).toContain("Choosing one recalculates nothing and changes no draft, strategy, paper run");
      expect(words).toContain("Ending cash leaves out the open position");
      for (const banned of [
        /profit/i,
        /\bgain/i,
        /performance/i,
        /outperform/i,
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
    }
  });

  it.each(PLAN_EXAMPLES.map((example) => [example.title, example] as const))(
    "%s says where its runs come from and what they start with, pay and leave out",
    async (_title, example) => {
      const section = await unfold();
      choose(section, example);
      const runs = await compare(section, example);
      const { intro, differ, note } = SAYS[example.key];
      const [first, second, third, ...rest] = paragraphs(runs);
      expect(first).toBe(`${intro} ${NOT_A_RESULT}`);
      const opening = `${differ} Choosing one recalculates nothing`;
      expect(second?.slice(0, opening.length)).toBe(opening);
      expect(third).toBe(note);
      expect(rest).toEqual([]);
    },
  );

  it("says a long margin position is long", async () => {
    const section = await unfold();
    const long = PLAN_EXAMPLES.find((example) => example.key === "longPerpetual")!;
    choose(section, long);
    const status = within(await compare(section, long)).getByRole("status");
    expect(status.querySelector("dt:last-of-type + dd")?.textContent).toBe("3.842 BTC long, with 230.44 USDT of collateral");
  });

  it("reads only a saved file it can describe, for an example it has", async () => {
    // Imported here, so that no test before it loads the panel's module early.
    const { readPlanExampleRuns } = await import("./PlanExampleRunPanel");
    expect(readPlanExampleRuns(saved, "recurring")).not.toBeNull();
    expect(readPlanExampleRuns(saved, "notAnExample")).toBeNull();
    const broken = structuredClone(saved);
    broken.examples.grid.runs[1].cash = "about 950";
    expect(readPlanExampleRuns(broken, "grid")).toBeNull();
    const single = structuredClone(saved);
    single.examples.grid.runs.pop();
    expect(readPlanExampleRuns(single, "grid")).toBeNull();
    expect(readPlanExampleRuns({ ...saved, schema: 2 }, "grid")).toBeNull();
    const carried = structuredClone(saved) as unknown as { examples: Record<string, { carry_bps: unknown }> };
    carried.examples.longPerpetual.carry_bps = "0.0001";
    expect(readPlanExampleRuns(carried, "longPerpetual")).toBeNull();
  });

  it("fails closed in plain words when the saved file is malformed", async () => {
    // The counting mock above keeps the panel it loaded first: drop it, so the panel loads again with this file.
    vi.doUnmock("./PlanExampleRunPanel");
    vi.resetModules();
    const grid = PLAN_EXAMPLES.find((example) => example.key === "grid")!;
    vi.doMock("./planExampleRuns.json", () => ({
      default: { ...saved, examples: { ...saved.examples, grid: { ...saved.examples.grid, cash: "about 1000" } } },
    }));
    const { default: Panel } = (await import("./PlanExampleRunPanel")) as {
      default: (props: { example: PlanExample }) => JSX.Element;
    };
    render(<Panel example={grid} />);
    const runs = screen.getByRole("region", { name: "Grid on candles: what one setting changes" });
    expect(within(runs).getByRole("alert").textContent).toBe(
      "Example runs unavailable. Their saved simulations could not be read.",
    );
    expect(within(runs).queryByRole("status")).toBeNull();
    expect(within(runs).queryByRole("combobox")).toBeNull();
    vi.doUnmock("./planExampleRuns.json");
  });

  it("says the runs could not load when their file cannot be fetched, and opening the draft still works", async () => {
    vi.resetModules();
    vi.doMock("./PlanExampleRunPanel", () => {
      throw new Error("offline");
    });
    const { PlanExamples: Fresh } = await import("./PlanExamples");
    const onOpen = vi.fn();
    const section = await unfold(onOpen, Fresh);
    const [example] = PLAN_EXAMPLES;
    choose(section, example);
    fireEvent.click(within(section).getByRole("button", { name: `Compare two example runs of ${example.title}` }));
    expect((await within(section).findByRole("alert")).textContent).toBe(
      "The example runs could not load. Reload the page to try again.",
    );
    fireEvent.click(within(section).getByRole("button", { name: `Open ${example.title} as a draft` }));
    expect(onOpen).toHaveBeenCalledTimes(1);
    vi.doUnmock("./PlanExampleRunPanel");
  });
});
