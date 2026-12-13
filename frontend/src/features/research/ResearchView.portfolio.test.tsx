import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import {
  createHttpClient,
  PortfolioRefused,
  readResearchPortfolio,
  type ResearchPortfolio,
} from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

/**
 * Shared-capital backtest (M30.8): saved revisions, each over its own
 * dataset, run as one research.portfolio job against one starting balance in
 * the order listed. Research shows the declared order, each pack's attempts,
 * every entry the shared cash could not fund (pack, bar time in local time,
 * wanted, cash free, the smallest entry's cost) and the return against total
 * starting capital, all labelled simulated backtest, never live P&L. Engine
 * codes stay under a closed Details.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in
 * for the loopback research API, and the client tests stub fetch. Every
 * figure below is a synthetic backtest fixture, never market data.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

const here = dirname(fileURLToPath(import.meta.url));
const T0 = 1_699_999_200_000;
const HOUR_MS = 3_600_000;
const at = (bar: number): number => T0 + bar * HOUR_MS;
const REV_A = "a".repeat(64);
const REV_B = "b".repeat(64);
const RUN_ID = "c".repeat(64);

type Wire = Record<string, unknown>;

function orderEntry(index: number, packId: string | null, pair: string | null, revision: string): Wire {
  return {
    index,
    revision_id: revision,
    dataset_id: null,
    pack_id: packId,
    pack_version: packId === null ? null : "1.0.0",
    pack_sha256: packId === null ? null : "d".repeat(64),
    venue: packId === null ? null : "kraken",
    pair,
    market: pair === null ? null : `${pair.slice(0, 3)}/USD`,
    timeframe: packId === null ? null : "1h",
    data_manifest_sha256: packId === null ? null : "e".repeat(64),
    bar_count: packId === null ? null : 6,
  };
}

/** Pack A funded at bar 3; pack B's entry at the same bar could not be funded (the M30.8 backend fixture). */
function resultWire(): Wire {
  return {
    kind: "portfolio_backtest",
    schema_version: 1,
    timeframe: "1h",
    starting_capital: "10010.0000015",
    fee_bps: 10,
    slippage_bps: 0,
    slippage_mult: "1.0",
    bar_count: 6,
    declared_order: [
      { index: 0, pack_id: "pack-a", pair: "AAAUSD" },
      { index: 1, pack_id: "pack-b", pair: "BBBUSD" },
    ],
    packs: [
      {
        index: 0,
        pack_id: "pack-a",
        pack_version: "1.0.0",
        pack_sha256: "d".repeat(64),
        pair: "AAAUSD",
        max_account_pct: 100,
        attempts: [
          { bar: 3, ts_ms: at(3), intent: "entry", outcome: "filled" },
          { bar: 4, ts_ms: at(4), intent: "stop", outcome: "filled" },
          { bar: 5, ts_ms: at(5), intent: "entry", outcome: "filled" },
        ],
        fills: [
          { bar: 3, ts_ms: at(3), side: "buy", price: "100.0", qty: "100.00000001", fee: "10.000000001", is_stop: false },
          { bar: 4, ts_ms: at(4), side: "sell", price: "50.0", qty: "100.00000001", fee: "5.0000000005", is_stop: true },
          { bar: 5, ts_ms: at(5), side: "buy", price: "100.0", qty: "49.0", fee: "4.9", is_stop: false },
        ],
        refusals: [],
        trade_count: 2,
        final_qty: "49.0",
      },
      {
        index: 1,
        pack_id: "pack-b",
        pack_version: "1.0.0",
        pack_sha256: "f".repeat(64),
        pair: "BBBUSD",
        max_account_pct: 100,
        attempts: [
          { bar: 3, ts_ms: at(3), intent: "entry", outcome: "insufficient_cash" },
          { bar: 5, ts_ms: at(5), intent: "exit", outcome: "filled" },
        ],
        fills: [],
        refusals: [
          {
            code: "insufficient_cash",
            pack_index: 1,
            pack_id: "pack-b",
            pair: "BBBUSD",
            bar: 3,
            ts_ms: at(3),
            fill_price: "100.0",
            // Pack B sizes at 50%: it wanted half the cash free, below one lot's cost.
            wanted_notional: "0.0000002495",
            available_cash: "0.000000499",
            cost_minimum: "0.000001001",
          },
        ],
        trade_count: 0,
        final_qty: "0",
      },
    ],
    equity_curve: [],
    final_cash: "0.000000499",
    final_equity: "11200.000001619",
    total_return_pct: "11.88811188751926395291919120",
  };
}

function portfolioWire(state: string, overrides: Wire = {}): Wire {
  const scored = state === "succeeded";
  return {
    schema_version: "1",
    job_id: "pf-1",
    state,
    label: state === "running" || state === "queued" ? null : "development",
    portfolio: {
      schema_version: "1",
      job_id: "pf-1",
      basis: "backtest",
      labels: ["simulated"],
      status: scored ? "scored" : "not_run",
      code: null,
      message: null,
      run_id: RUN_ID,
      run_inputs: {},
      starting_capital: "10010.0000015",
      from_ms: at(0),
      to_ms: at(5),
      fee_bps: 10,
      slippage_bps: 0,
      slippage_mult: 1.0,
      venue: "kraken",
      quote: "USD",
      timeframe: "1h",
      declared_order: [orderEntry(0, "pack-a", "AAAUSD", REV_A), orderEntry(1, "pack-b", "BBBUSD", REV_B)],
      series: null,
      result: scored ? resultWire() : null,
      refusal_count: scored ? 1 : null,
      pack_counts: scored
        ? [
            { index: 0, attempts: 3, entries_filled: 2, entries_not_funded: 0, exits: 0, stops: 1, fills: 3 },
            { index: 1, attempts: 2, entries_filled: 0, entries_not_funded: 1, exits: 1, stops: 0, fills: 0 },
          ]
        : null,
      list_cap: 500,
      equity_summary: scored
        ? {
            low: { bar: 0, ts_ms: at(0), equity: "10010.0000015" },
            high: { bar: 3, ts_ms: at(3), equity: "11200.000001619" },
          }
        : null,
      ...overrides,
    },
  };
}

function portfolioOf(wire: unknown): ResearchPortfolio {
  const portfolio = readResearchPortfolio(wire);
  if (portfolio === null) {
    throw new Error("fixture portfolio did not read");
  }
  return portfolio;
}

const FAILED_WORDS =
  "Bar 1 of pack 2 inside the window is at 1700002800000 ms and bar 1 of pack 1 is at 1699999200000 ms. Every pack runs over the same bars, and Krellbot never trims one pack's data to fit: pick a window every dataset covers, bar for bar.";

function makeClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
  const stored: StoredResult = { legacy_receipt: {}, trace: [] };
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-single", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "pf-1", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getPackMarkets: vi.fn().mockResolvedValue([{ venue: "kraken", pair: "AAAUSD" }]),
    submitPortfolio: vi.fn().mockResolvedValue({ id: "pf-1", state: "running" }),
    getPortfolio: vi.fn().mockResolvedValue(portfolioOf(portfolioWire("succeeded"))),
    ...overrides,
  };
}

function panel(): HTMLElement {
  return screen.getByTestId("research-portfolio");
}

function setField(label: RegExp, value: string): void {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

async function renderSetup(client: ResearchClient, revisionId: string = REV_A): Promise<void> {
  render(<ResearchView client={client} revisionId={revisionId} />);
  await waitFor(() => expect(client.getPackMarkets).toHaveBeenCalled());
  setField(/dataset path/i, "fixtures/a.csv");
  setField(/^from$/i, String(at(0)));
  setField(/^to$/i, String(at(5)));
  setField(/fee basis points/i, "10");
}

function addPack(revision: string, dataset: string): void {
  fireEvent.change(within(panel()).getByLabelText("Saved revision"), { target: { value: revision } });
  fireEvent.change(within(panel()).getByLabelText("This pack's data (CSV path)"), { target: { value: dataset } });
  fireEvent.click(within(panel()).getByRole("button", { name: "Add this pack" }));
}

async function runPortfolio(client: ResearchClient): Promise<HTMLElement> {
  await renderSetup(client);
  addPack(REV_A, "fixtures/a.csv");
  addPack(REV_B, "fixtures/b.csv");
  fireEvent.click(within(panel()).getByTestId("research-portfolio-run"));
  return await screen.findByTestId("research-portfolio-result");
}

/** Text a reader sees: closed Details contents left out, as a browser draws them. */
function visibleText(element: HTMLElement): string {
  const copy = element.cloneNode(true) as HTMLElement;
  for (const details of Array.from(copy.querySelectorAll("details"))) {
    if (!(details as HTMLDetailsElement).open) {
      for (const child of Array.from(details.childNodes)) {
        if (!(child instanceof HTMLElement && child.tagName === "SUMMARY")) {
          child.remove();
        }
      }
    }
  }
  return copy.textContent ?? "";
}

describe("Research shared-capital backtest: the panel and its states", () => {
  it("is its own panel after the walk-forward, labelled simulated backtest, and starts empty", () => {
    const client = makeClient();
    render(<ResearchView client={client} revisionId={REV_A} />);
    const section = panel();
    expect(within(section).getByRole("heading", { name: "Shared-capital backtest" })).toBeTruthy();
    expect(within(section).getByTestId("research-portfolio-basis-note").textContent).toBe(
      "Backtest, simulated: not live P&L and never market performance.",
    );
    expect(within(section).getByTestId("research-portfolio-empty").textContent).toBe(
      "No packs yet. Enter a saved revision and the CSV path of its data, then add it.",
    );
    // The open revision fills the pack field; nothing ran yet.
    expect((within(section).getByLabelText("Saved revision") as HTMLInputElement).value).toBe(REV_A);
    expect(within(section).queryByTestId("research-portfolio-result")).toBeNull();
    // One panel, never nested in another.
    expect(section.parentElement?.closest(".kbot-research__panel")).toBeNull();
    expect(section.querySelectorAll(".kbot-research__panel")).toHaveLength(0);
  });

  it("appears only for a client that can run a portfolio", () => {
    const { submitPortfolio: _s, getPortfolio: _g, ...single } = makeClient();
    render(<ResearchView client={single} />);
    expect(screen.queryByTestId("research-portfolio")).toBeNull();
  });

  it("lists packs in declared order, moves one up, removes one, and posts them in that order", async () => {
    const client = makeClient();
    await renderSetup(client);
    addPack(REV_A, "fixtures/a.csv");
    addPack(REV_B, "fixtures/b.csv");
    const draft = within(panel()).getByTestId("research-portfolio-draft");
    expect(within(draft).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      `1. revision ${REV_A.slice(0, 12)}…fixtures/a.csvRemove`,
      `2. revision ${REV_B.slice(0, 12)}…fixtures/b.csvMove upRemove`,
    ]);
    expect(within(panel()).getByTestId("research-portfolio-draft-rule").textContent).toContain(
      "so an earlier pack's entry is funded first",
    );
    fireEvent.click(within(panel()).getByRole("button", { name: "Move pack 2 up" }));
    addPack("c".repeat(64), "fixtures/c.csv");
    fireEvent.click(within(panel()).getByRole("button", { name: "Remove pack 3" }));
    // Spaces around the capital are trimmed before it is sent; the server refuses any it is sent.
    fireEvent.change(within(panel()).getByLabelText("Total starting capital"), {
      target: { value: "  10010.0000015\t" },
    });
    fireEvent.click(within(panel()).getByTestId("research-portfolio-run"));
    await screen.findByTestId("research-portfolio-result");
    expect(client.submitPortfolio).toHaveBeenCalledWith({
      packs: [
        { revisionId: REV_B, datasetPath: "fixtures/b.csv" },
        { revisionId: REV_A, datasetPath: "fixtures/a.csv" },
      ],
      startingCapital: "10010.0000015",
      fromMs: at(0),
      toMs: at(5),
      feeBps: 10,
    });
  });

  it("refuses a malformed pack, capital or window before anything is sent", async () => {
    const client = makeClient();
    await renderSetup(client);
    addPack("not-a-revision", "fixtures/a.csv");
    expect(within(panel()).getByTestId("research-portfolio-error").textContent).toBe(
      "Enter a saved revision id: 64 characters, 0 to 9 and a to f.",
    );
    addPack(REV_A, "fixtures/a.csv");
    for (const capital of ["1e4", "010000", "-5"]) {
      fireEvent.change(within(panel()).getByLabelText("Total starting capital"), { target: { value: capital } });
      fireEvent.click(within(panel()).getByTestId("research-portfolio-run"));
      expect(within(panel()).getByTestId("research-portfolio-error").textContent).toBe(
        "Starting capital must be a plain number with no leading zero, such as 10000 or 2500.50.",
      );
    }
    fireEvent.change(within(panel()).getByLabelText("Total starting capital"), { target: { value: "10000" } });
    setField(/^to$/i, "");
    fireEvent.click(within(panel()).getByTestId("research-portfolio-run"));
    expect(within(panel()).getByTestId("research-portfolio-error").textContent).toBe(
      "Set From and To above: every pack runs over the same bars between them.",
    );
    expect(client.submitPortfolio).not.toHaveBeenCalled();
  });

  it("shows progress while running and offers Cancel", async () => {
    let release: (value: { id: string; state: string; progress: { done: number; total: number; unit: string } }) => void =
      () => undefined;
    const getJob = vi
      .fn()
      .mockResolvedValueOnce({ id: "pf-1", state: "running", progress: { done: 1, total: 4, unit: "step" } })
      .mockImplementation(() => new Promise((resolve) => (release = resolve)));
    const client = makeClient({ getJob });
    await renderSetup(client);
    addPack(REV_A, "fixtures/a.csv");
    fireEvent.click(within(panel()).getByTestId("research-portfolio-run"));
    const status = await within(panel()).findByText("Running the shared-capital backtest: 1 of 4 steps done…");
    expect(status.closest("[data-testid='research-portfolio-status']")).not.toBeNull();
    fireEvent.click(within(panel()).getByRole("button", { name: "Cancel shared-capital backtest" }));
    await waitFor(() => expect(client.cancelJob).toHaveBeenCalledWith("pf-1"));
    expect(within(panel()).queryByTestId("research-portfolio-result")).toBeNull();
    release({ id: "pf-1", state: "running", progress: { done: 2, total: 4, unit: "step" } });
  });
});

describe("Research shared-capital backtest: the result", () => {
  it("shows the return against total starting capital under the simulated backtest labels", async () => {
    const result = await runPortfolio(makeClient());
    expect(within(result).getAllByTestId("research-portfolio-label").map((el) => el.textContent)).toEqual(["Simulated"]);
    expect(within(result).getByTestId("research-portfolio-basis").textContent).toBe("Backtest");
    expect(within(result).getByTestId("research-portfolio-run-label").textContent).toBe("Development");
    expect(within(result).getByTestId("research-portfolio-honesty").textContent).toBe(
      "Backtest / pinned fixture — not live market performance.",
    );
    expect(within(result).getByTestId("research-portfolio-summary").textContent).toBe(
      "Finished: 2 packs on one balance, 1 entry the shared cash could not fund.",
    );
    const figures = within(result).getByTestId("research-portfolio-return");
    expect(within(figures).getByText("Simulated return on total starting capital")).toBeTruthy();
    const pct = within(figures).getByTestId("research-portfolio-return-pct");
    expect(pct.textContent).toBe("11.89%");
    expect(pct.getAttribute("title")).toBe("11.88811188751926395291919120");
    const capital = within(figures).getByTestId("research-portfolio-capital");
    expect(capital.textContent).toBe("10,010.00 USD");
    expect(capital.getAttribute("title")).toBe("10010.0000015 USD");
    expect(within(figures).getByTestId("research-portfolio-final-equity").textContent).toBe("11,200.00 USD");
    // Every figure that names equity says it is simulated and not live P&L.
    for (const term of Array.from(figures.querySelectorAll("dt"))) {
      if (/equity|P&L/i.test(term.textContent ?? "")) {
        expect(term.textContent).toMatch(/simulated/i);
        expect(term.textContent).toMatch(/not live P&L/);
      }
    }
    expect(within(figures).getByTestId("research-portfolio-equity-low").textContent).toBe(
      `10,010.00 USD at ${plainTime(at(0)).text}`,
    );
    expect(within(result).getByTestId("research-portfolio-run-id").textContent).toContain(RUN_ID);
  });

  it("lists the declared order with each pack's market and revision", async () => {
    const result = await runPortfolio(makeClient());
    const order = within(result).getByTestId("research-portfolio-order");
    expect(within(order).getByTestId("research-portfolio-order-rule").textContent).toContain(
      "Packs act in this order, one after another on every bar, so an earlier pack's entry is funded first.",
    );
    expect(within(order).getByTestId("research-portfolio-order-rule").textContent).toContain(
      "even a stop that filled after the bar opened: a simplification",
    );
    const first = within(order).getByTestId("research-portfolio-order-0");
    expect(first.textContent).toBe(`1. pack-akraken AAAUSD · 1h · 6 barsrevision ${REV_A.slice(0, 12)}…`);
    expect(within(order).getByTestId("research-portfolio-order-1").textContent).toContain("2. pack-b");
  });

  it("counts each pack's attempts: entries, entries not funded, signal exits and stops", async () => {
    const result = await runPortfolio(makeClient());
    const cell = (pack: number, key: string): string =>
      within(result).getByTestId(`research-portfolio-pack-${pack}-${key}`).textContent ?? "";
    expect(["entries", "not-funded", "exits", "stops", "trades"].map((key) => cell(0, key))).toEqual([
      "2",
      "0",
      "0",
      "1",
      "2",
    ]);
    expect(["entries", "not-funded", "exits", "stops", "trades"].map((key) => cell(1, key))).toEqual([
      "0",
      "1",
      "1",
      "0",
      "0",
    ]);
    const attempts = within(result).getByTestId("research-portfolio-attempts-1") as HTMLDetailsElement;
    expect(attempts.open).toBe(false);
    expect(within(attempts).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      `Entry not funded: not enough free cash · ${plainTime(at(3)).text}`,
      `Signal exit · ${plainTime(at(5)).text}`,
    ]);
    // Each value names its column for the phone layout.
    const labels = Array.from(
      within(result).getByTestId("research-portfolio-pack-0").querySelectorAll("td"),
      (td) => td.getAttribute("data-label"),
    );
    expect(labels).toEqual(["Entries filled", "Entries not funded", "Signal exits", "Stops", "Trade count"]);
  });

  it("lists every entry the shared cash could not fund, with its time in local time and exact amounts", async () => {
    const result = await runPortfolio(makeClient());
    const refusals = within(result).getByTestId("research-portfolio-refusals");
    expect(within(refusals).getByRole("heading").textContent).toBe("Entries the shared cash could not fund (1)");
    const row = within(refusals).getByTestId("research-portfolio-refusal-0");
    expect(within(row).getByTestId("research-portfolio-refusal-0-pack").textContent).toBe("2. pack-bBBBUSD");
    const time = within(row).getByTestId("research-portfolio-refusal-0-time");
    expect(time.textContent).toBe(plainTime(at(3)).text);
    expect(time.querySelector("time")?.getAttribute("dateTime")).toBe(new Date(at(3)).toISOString());
    for (const [key, exact] of [
      ["wanted", "0.0000002495"],
      ["available", "0.000000499"],
      ["minimum", "0.000001001"],
    ] as const) {
      const amount = within(row).getByTestId(`research-portfolio-refusal-0-${key}`);
      // The exact Decimal text, so wanted, cash free and the smallest cost always read apart; also on hover.
      expect(amount.textContent).toBe(`${exact} USD`);
      expect(amount.getAttribute("title")).toBe(`${exact} USD`);
    }
    // Plain words on screen; the engine's code only under a closed Details.
    const details = within(refusals).getByTestId("research-portfolio-refusals-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("insufficient_cash");
    expect(visibleText(panel())).not.toContain("insufficient_cash");
    expect(panel().querySelectorAll("p details")).toHaveLength(0);
  });

  it("says every entry was funded when none was refused", async () => {
    const wire = portfolioWire("succeeded", { refusal_count: 0 });
    const result = (wire.portfolio as Wire).result as Wire;
    (result.packs as Wire[])[1].refusals = [];
    (result.packs as Wire[])[1].attempts = [];
    const client = makeClient({ getPortfolio: vi.fn().mockResolvedValue(portfolioOf(wire)) });
    const shown = await runPortfolio(client);
    expect(within(shown).getByTestId("research-portfolio-refusals-none").textContent).toBe("Every entry was funded.");
    expect(within(shown).getByTestId("research-portfolio-summary").textContent).toBe(
      "Finished: 2 packs on one balance, every entry was funded.",
    );
  });

  it("shows a failed job's fixed words, its code under Details, and no figures", async () => {
    const failed = portfolioWire("failed", { status: "refused", code: "series_misaligned", message: FAILED_WORDS });
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({
        id: "pf-1",
        state: "failed",
        error: { code: "series_misaligned", message: FAILED_WORDS },
      }),
      getPortfolio: vi.fn().mockResolvedValue(portfolioOf(failed)),
    });
    const result = await runPortfolio(client);
    expect(within(result).getByTestId("research-portfolio-summary").textContent).toBe(
      "Did not run. No result was kept.",
    );
    expect(within(result).getByTestId("research-portfolio-refused-words").textContent).toBe(FAILED_WORDS);
    const details = within(result).getByTestId("research-portfolio-refused-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("series_misaligned");
    expect(visibleText(panel())).not.toContain("series_misaligned");
    // The words show once: in the result, not again as a job error.
    expect(within(panel()).queryByTestId("research-portfolio-job-error")).toBeNull();
    expect(within(result).queryByTestId("research-portfolio-return")).toBeNull();
    expect(within(result).queryByTestId("research-portfolio-refusals")).toBeNull();
    expect(within(result).getByTestId("research-portfolio-order")).toBeTruthy();
  });

  it("shows a cancelled job as cancelled with no result kept", async () => {
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({ id: "pf-1", state: "cancelled" }),
      getPortfolio: vi.fn().mockResolvedValue(portfolioOf(portfolioWire("cancelled", { status: "cancelled" }))),
    });
    const result = await runPortfolio(client);
    expect(within(result).getByTestId("research-portfolio-summary").textContent).toBe(
      "Cancelled. No result was kept.",
    );
    expect(within(result).queryByTestId("research-portfolio-return")).toBeNull();
    expect(within(result).queryByTestId("research-portfolio-packs")).toBeNull();
  });

  it("never shows a result beside a state that is not succeeded", async () => {
    // A scored side-car read beside another state (a race the server also guards) shows no figures.
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({ id: "pf-1", state: "cancelled" }),
      getPortfolio: vi.fn().mockResolvedValue(
        portfolioOf({ ...portfolioWire("succeeded"), state: "cancelled" }),
      ),
    });
    const result = await runPortfolio(client);
    expect(within(result).queryByTestId("research-portfolio-return")).toBeNull();
    expect(within(result).queryByTestId("research-portfolio-refusals")).toBeNull();
  });

  it("shows a refused submit in the server's words with its code under Details", async () => {
    const words = "Pack 2 trades the same market as pack 1 (BTC/USD on kraken), however each spells it. Give each pack its own pair.";
    const client = makeClient({
      submitPortfolio: vi.fn().mockRejectedValue(new PortfolioRefused("duplicate_pair", words)),
    });
    await renderSetup(client);
    addPack(REV_A, "fixtures/a.csv");
    fireEvent.click(within(panel()).getByTestId("research-portfolio-run"));
    const error = await within(panel()).findByTestId("research-portfolio-job-error");
    expect(within(error).getByTestId("research-portfolio-job-error-words").textContent).toBe(words);
    expect((within(error).getByTestId("research-portfolio-job-error-details") as HTMLDetailsElement).open).toBe(false);
    expect(visibleText(panel())).not.toContain("duplicate_pair");
    expect(client.getPortfolio).not.toHaveBeenCalled();
  });
});

const MISALIGNED_WORDS =
  "Bar 4 of pack 2 inside the window opens at another time than bar 4 of pack 1. Every pack runs over the same bars, and Krellbot never trims one pack's data to fit: pick a window every dataset covers, bar for bar.";
const MISALIGNED_SERIES = { pack: 2, bar: 4, ts_ms: at(3) + 1, expected_ts_ms: at(3), bars: 6, expected_bars: 6 };

describe("Research shared-capital backtest: long results and misaligned windows", () => {
  it("draws at most 200 attempts and refusals, and counts the rest", async () => {
    const wire = portfolioWire("succeeded");
    const result = (wire.portfolio as Wire).result as Wire;
    const b = (result.packs as Wire[])[1];
    const refusal = (b.refusals as Wire[])[0];
    b.attempts = Array.from({ length: 250 }, (_, n) => ({
      bar: n,
      ts_ms: at(n),
      intent: "entry",
      outcome: "insufficient_cash",
    }));
    b.refusals = Array.from({ length: 250 }, (_, n) => ({ ...refusal, bar: n, ts_ms: at(n) }));
    (wire.portfolio as Wire).refusal_count = 250;
    ((wire.portfolio as Wire).pack_counts as Wire[])[1].attempts = 250;
    const shown = await runPortfolio(makeClient({ getPortfolio: vi.fn().mockResolvedValue(portfolioOf(wire)) }));
    const attempts = within(shown).getByTestId("research-portfolio-attempts-1");
    expect(within(attempts).getAllByRole("listitem")).toHaveLength(200);
    expect(within(attempts).getByTestId("research-portfolio-attempts-1-more").textContent).toBe(
      "Showing the first 200 of 250 attempts. Every one is in the stored result.",
    );
    expect(within(attempts).getByText(/^Every attempt by 2\. pack-b \(250\)$/)).toBeTruthy();
    const table = within(shown).getByTestId("research-portfolio-refusals-table");
    expect(within(table).getAllByRole("row")).toHaveLength(201);
    expect(within(shown).getByTestId("research-portfolio-refusals-more").textContent).toBe(
      "Showing the first 200 of 250 entries not funded. Every one is in the stored result.",
    );
    expect(within(shown).getByTestId("research-portfolio-refusals").querySelector("h3")?.textContent).toBe(
      "Entries the shared cash could not fund (250)",
    );
    // A short list carries no note.
    expect(within(shown).queryByTestId("research-portfolio-attempts-0-more")).toBeNull();
  });

  it("counts every entry the server counted, though its route sent fewer", async () => {
    // The route cut pack B's lists at its cap; its counts name them all.
    const wire = portfolioWire("succeeded");
    const counts = (wire.portfolio as Wire).pack_counts as Wire[];
    counts[1] = { ...counts[1], attempts: 9_000, entries_not_funded: 8_000, exits: 1_000 };
    (wire.portfolio as Wire).refusal_count = 8_000;
    const shown = await runPortfolio(makeClient({ getPortfolio: vi.fn().mockResolvedValue(portfolioOf(wire)) }));
    const cell = (key: string): string => within(shown).getByTestId(`research-portfolio-pack-1-${key}`).textContent ?? "";
    expect([cell("not-funded"), cell("exits")]).toEqual(["8000", "1000"]);
    expect(within(shown).getByTestId("research-portfolio-attempts-1-more").textContent).toBe(
      "Showing the first 2 of 9000 attempts. Every one is in the stored result.",
    );
    expect(within(shown).getByTestId("research-portfolio-refusals").querySelector("h3")?.textContent).toBe(
      "Entries the shared cash could not fund (8000)",
    );
    expect(within(shown).getByTestId("research-portfolio-refusals-more").textContent).toBe(
      "Showing the first 1 of 8000 entries not funded. Every one is in the stored result.",
    );
  });

  it("shows a misaligned window refused at submit by its bar numbers only", async () => {
    const client = makeClient({
      submitPortfolio: vi.fn().mockRejectedValue(new PortfolioRefused("series_misaligned", MISALIGNED_WORDS)),
    });
    await renderSetup(client);
    addPack(REV_A, "fixtures/a.csv");
    fireEvent.click(within(panel()).getByTestId("research-portfolio-run"));
    const error = await within(panel()).findByTestId("research-portfolio-job-error");
    expect(within(error).getByTestId("research-portfolio-job-error-words").textContent).toBe(MISALIGNED_WORDS);
    // A refusal before any job carries no times: the words name the bars.
    expect(error.querySelector("time")).toBeNull();
    expect(visibleText(panel())).not.toContain("series_misaligned");
  });

  it("shows a misaligned window found at run time with both times in local time, raw times under Details", async () => {
    const failed = portfolioWire("failed", {
      status: "refused",
      code: "series_misaligned",
      message: MISALIGNED_WORDS,
      series: MISALIGNED_SERIES,
    });
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({
        id: "pf-1",
        state: "failed",
        error: { code: "series_misaligned", message: MISALIGNED_WORDS },
      }),
      getPortfolio: vi.fn().mockResolvedValue(portfolioOf(failed)),
    });
    const result = await runPortfolio(client);
    const series = within(result).getByTestId("research-portfolio-refused-series");
    expect(within(series).getByTestId("research-portfolio-refused-series-words").textContent).toBe(
      `Pack 2's bar 4 opens ${plainTime(at(3) + 1).text}; pack 1's bar 4 opens ${plainTime(at(3)).text}.`,
    );
    const raw = within(series).getByTestId("research-portfolio-refused-series-details") as HTMLDetailsElement;
    expect(raw.open).toBe(false);
    expect(raw.textContent).toContain(`${at(3) + 1} ms`);
    // Raw epoch times and the code are never in the visible words.
    expect(visibleText(panel())).not.toContain(String(at(3)));
    expect(visibleText(panel())).not.toContain("series_misaligned");
  });

  it("shows a misaligned window found at run time from the stored result, in local time", async () => {
    const failed = portfolioWire("failed", {
      status: "refused",
      code: "series_misaligned",
      message: MISALIGNED_WORDS,
      series: { ...MISALIGNED_SERIES, ts_ms: null, bar: 6, bars: 5, expected_ts_ms: at(5) },
    });
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({
        id: "pf-1",
        state: "failed",
        error: { code: "series_misaligned", message: MISALIGNED_WORDS },
      }),
      getPortfolio: vi.fn().mockResolvedValue(portfolioOf(failed)),
    });
    const result = await runPortfolio(client);
    expect(within(result).getByTestId("research-portfolio-refused-series-words").textContent).toBe(
      `Pack 1 has a bar at ${plainTime(at(5)).text} that pack 2 does not have.`,
    );
    expect(visibleText(panel())).not.toContain(String(at(5)));
  });
});

describe("Research shared-capital backtest at phone width (390 px)", () => {
  const css = readFileSync(join(here, "ResearchView.portfolio.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const narrow = css.slice(css.indexOf("@media (max-width: 640px)"));

  it("stacks its fields and figures in one column and keeps 44 px targets", () => {
    expect(css.indexOf("@media (max-width: 640px)")).toBeGreaterThan(0);
    expect(narrow).toMatch(
      /\.kbot-research__portfolio-fields,\s*\.kbot-research__portfolio-figures\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/,
    );
    expect(narrow).toMatch(/\.kbot-research__portfolio input\.kbot-research__input[^{]*\{[^}]*min-height:\s*44px/);
    expect(narrow).toMatch(/\.kbot-research__portfolio-attempts > summary[^{]*\{[^}]*min-height:\s*44px/);
    expect(narrow).toMatch(/\.kbot-research__portfolio-draft-actions\s*\{[^}]*flex-direction:\s*column/);
  });

  it("uses tokens only: no raw colours", () => {
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|rgb\(|hsl\(/i);
    for (const color of css.match(/color:\s*[^;]+;/g) ?? []) {
      expect(color).toMatch(/var\(--/);
    }
  });

  it("reuses the batch table's phone layout, so its tables never scroll sideways", async () => {
    const result = await runPortfolio(makeClient());
    for (const testId of ["research-portfolio-packs", "research-portfolio-refusals-table"]) {
      const table = within(result).getByTestId(testId);
      expect(table.classList.contains("kbot-research__batch-table")).toBe(true);
      expect(table.parentElement?.classList.contains("kbot-research__batch-scroll")).toBe(true);
    }
  });
});

describe("Research shared-capital client", () => {
  function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  }

  it("posts one research.portfolio with the packs in order, and reads the result back unchanged", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const responses = [jsonResponse({ id: "pf-1", state: "running" }), jsonResponse(portfolioWire("succeeded"))];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit) => {
        calls.push({ url, init });
        return responses.shift() as Response;
      }),
    );
    const client = createHttpClient();
    const summary = await client.submitPortfolio?.({
      packs: [
        { revisionId: REV_B, datasetPath: "fixtures/b.csv" },
        { revisionId: REV_A, datasetPath: "fixtures/a.csv" },
      ],
      startingCapital: "10010.0000015",
      fromMs: at(0),
      toMs: at(5),
      feeBps: 10,
      slippageBps: 0,
    });
    expect(summary).toEqual({ id: "pf-1", state: "running" });
    expect(calls[0].url).toBe("/api/v1/research/jobs");
    expect(JSON.parse(String(calls[0].init.body))).toEqual({
      kind: "research.portfolio",
      correlation_id: "research-ui",
      packs: [
        { revision_id: REV_B, dataset_csv: "fixtures/b.csv" },
        { revision_id: REV_A, dataset_csv: "fixtures/a.csv" },
      ],
      starting_capital: "10010.0000015",
      from_ms: at(0),
      to_ms: at(5),
      fee_bps: 10,
      slippage_bps: 0,
    });
    const portfolio = await client.getPortfolio?.("pf/1");
    expect(calls[1].url).toBe("/api/v1/jobs/pf%2F1/portfolio");
    expect(portfolio?.result?.packs[1].refusals[0].available_cash).toBe("0.000000499");
    expect(portfolio?.declared_order.map((entry) => entry.pack_id)).toEqual(["pack-a", "pack-b"]);
  });

  it("turns a 400 into a PortfolioRefused with the server's code and words", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({ schema_version: "1", code: "mixed_quotes", message: "Pack 2 is quoted in EUR." }, 400),
      ),
    );
    const client = createHttpClient();
    const refused = await client
      .submitPortfolio?.({ packs: [], startingCapital: "1", fromMs: 0, toMs: 0 })
      .catch((err: unknown) => err);
    expect(refused).toBeInstanceOf(PortfolioRefused);
    expect((refused as PortfolioRefused).code).toBe("mixed_quotes");
    expect((refused as PortfolioRefused).message).toBe("Pack 2 is quoted in EUR.");
  });

  it("reads a refused submit as its code and words alone, the research-job refusal shape", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ schema_version: "1", code: "series_misaligned", message: MISALIGNED_WORDS }, 400)),
    );
    const client = createHttpClient();
    const request = { packs: [], startingCapital: "1", fromMs: 0, toMs: 0 };
    const refused = (await client.submitPortfolio?.(request).catch((err: unknown) => err)) as PortfolioRefused;
    expect(refused).toBeInstanceOf(PortfolioRefused);
    expect({ code: refused.code, message: refused.message }).toEqual({
      code: "series_misaligned",
      message: MISALIGNED_WORDS,
    });
  });

  it("reads a malformed body as unavailable, never a guessed figure", () => {
    expect(readResearchPortfolio(portfolioWire("succeeded"))).not.toBeNull();
    const badMoney = portfolioWire("succeeded");
    ((badMoney.portfolio as Wire).result as Wire).final_equity = 11200.5;
    expect(readResearchPortfolio(badMoney)).toBeNull();
    const badRefusal = portfolioWire("succeeded");
    const packs = ((badRefusal.portfolio as Wire).result as Wire).packs as Wire[];
    (packs[1].refusals as Wire[])[0].available_cash = "NaN";
    expect(readResearchPortfolio(badRefusal)).toBeNull();
    const badStatus = portfolioWire("succeeded", { status: "won" });
    expect(readResearchPortfolio(badStatus)).toBeNull();
    const badOrder = portfolioWire("succeeded");
    ((badOrder.portfolio as Wire).declared_order as Wire[])[1].index = 5;
    expect(readResearchPortfolio(badOrder)).toBeNull();
    // A result that names another number of packs than the declared order.
    const shortResult = portfolioWire("succeeded");
    ((shortResult.portfolio as Wire).declared_order as Wire[]).pop();
    expect(readResearchPortfolio(shortResult)).toBeNull();
    // Counts for another number of packs, a negative count or a bad cap are malformed.
    const shortCounts = portfolioWire("succeeded");
    ((shortCounts.portfolio as Wire).pack_counts as Wire[]).pop();
    expect(readResearchPortfolio(shortCounts)).toBeNull();
    const negative = portfolioWire("succeeded");
    ((negative.portfolio as Wire).pack_counts as Wire[])[0].stops = -1;
    expect(readResearchPortfolio(negative)).toBeNull();
    expect(readResearchPortfolio(portfolioWire("succeeded", { list_cap: 0 }))).toBeNull();
    // A server from before counts and caps reads as neither.
    const older = portfolioWire("succeeded");
    delete (older.portfolio as Wire).pack_counts;
    delete (older.portfolio as Wire).list_cap;
    expect(readResearchPortfolio(older)?.pack_counts).toBeNull();
    expect(readResearchPortfolio(older)?.list_cap).toBeNull();
    // Exponent text is still exact decimal text.
    const exponent = portfolioWire("succeeded");
    ((exponent.portfolio as Wire).result as Wire).final_cash = "4.99E-7";
    expect(readResearchPortfolio(exponent)?.result?.final_cash).toBe("4.99E-7");
    expect(readResearchPortfolio(null)).toBeNull();
    expect(readResearchPortfolio({ state: "succeeded" })).toBeNull();
  });
});

describe("Separate portfolio ledgers", () => {
  function grouped() {
    const first = portfolioWire("succeeded").portfolio as Wire;
    const order = (first.declared_order as Wire[]).map((row) => ({
      ...row,
      venue: "coinbase",
      market: String(row.market) + "C",
    }));
    const second = {
      ...first,
      venue: "coinbase",
      quote: "USDC",
      run_id: "7".repeat(64),
      declared_order: order,
    };
    const result = { pools: [first, second] };
    const wire = portfolioWire("succeeded", {
      profile: "pools_v1",
      pool_sizes: [2, 2],
      starting_capital: null,
      venue: null,
      quote: null,
      timeframe: null,
      refusal_count: null,
      pack_counts: null,
      equity_summary: null,
      run_id: "8".repeat(64),
      declared_order: [
        ...(first.declared_order as Wire[]),
        ...order.map((row, index) => ({ ...row, index: index + 2 })),
      ],
      result,
    });
    return { wire, result };
  }

  it("funds each pool separately and selects its own ledger", async () => {
    const client = makeClient({ getPortfolio: vi.fn(async () => portfolioOf(grouped().wire)) });
    await renderSetup(client);
    fireEvent.click(screen.getByLabelText("Separate capital pools"));
    addPack(REV_A, "a.csv");
    fireEvent.click(screen.getByRole("button", { name: "Save pool" }));
    addPack(REV_B, "b.csv");
    setField(/Pool starting capital/i, "200.20");
    fireEvent.click(within(panel()).getByTestId("research-portfolio-run"));
    const select = await screen.findByLabelText("Inspect pool");
    expect(client.submitPortfolio).toHaveBeenCalledWith(
      expect.objectContaining({
        pools: [
          { packs: [{ revisionId: REV_A, datasetPath: "a.csv" }], startingCapital: "10000" },
          { packs: [{ revisionId: REV_B, datasetPath: "b.csv" }], startingCapital: "200.20" },
        ],
      }),
    );
    expect(panel().textContent).toContain("No currency conversion");
    fireEvent.change(select, { target: { value: "1" } });
    expect(screen.getByTestId("research-portfolio-run-id").textContent).toContain("7".repeat(64));
  });

  it("refuses pooled results with incomplete or misplaced evidence", () => {
    const { wire, result } = grouped();
    expect(readResearchPortfolio(wire)).not.toBeNull();
    result.pools.reverse();
    expect(readResearchPortfolio(wire)).toBeNull();
    result.pools.pop();
    expect(readResearchPortfolio(wire)).toBeNull();
  });

  it("posts only the separate capital amounts, with one shared study window", async () => {
    let sent: Wire = {};
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit) => {
        sent = JSON.parse(String(init.body));
        return new Response(JSON.stringify({ id: "pf-1", state: "running" }));
      }),
    );
    await createHttpClient().submitPortfolio?.({
      packs: [],
      startingCapital: "",
      fromMs: 0,
      toMs: 10,
      pools: [{ packs: [{ revisionId: REV_B, datasetPath: "b.csv" }], startingCapital: "0.12" }],
    });
    expect(sent).toEqual({
      kind: "research.portfolio",
      correlation_id: "research-ui",
      profile: "pools_v1",
      from_ms: 0,
      to_ms: 10,
      pools: [{ packs: [{ revision_id: REV_B, dataset_csv: "b.csv" }], starting_capital: "0.12" }],
    });
  });
});

describe("Separately funded pools: reading the whole study and showing each pool apart", () => {
  const MODEL = {
    id: "next_open",
    version: 1,
    resolution: "bar",
    timeframe: "1h",
    size: "unknown",
    assumptions: "Simulate the next opening price.",
  };

  /** Two pools: kraken in USD on 1h bars, coinbase in USDC on 4h bars. A synthetic fixture, never market data. */
  function study(): { wire: Wire; study: Wire; pools: Wire[] } {
    const usd = portfolioWire("succeeded").portfolio as Wire;
    const usdcResult = { ...resultWire(), timeframe: "4h", starting_capital: "200.20", final_equity: "224" };
    const usdcOrder = (usd.declared_order as Wire[]).map((row) => ({
      ...row,
      venue: "coinbase",
      market: `${String(row.pair).slice(0, 3)}/USDC`,
      timeframe: "4h",
    }));
    const usdc: Wire = {
      ...usd,
      run_id: "7".repeat(64),
      starting_capital: "200.20",
      venue: "coinbase",
      quote: "USDC",
      timeframe: "4h",
      declared_order: usdcOrder,
      result: usdcResult,
    };
    const pools = [usd, usdc];
    const wire = portfolioWire("succeeded", {
      profile: "pools_v1",
      pool_sizes: [2, 2],
      starting_capital: null,
      venue: null,
      quote: null,
      timeframe: null,
      refusal_count: null,
      pack_counts: null,
      equity_summary: null,
      run_id: "8".repeat(64),
      declared_order: [...(usd.declared_order as Wire[]), ...usdcOrder.map((row, index) => ({ ...row, index: index + 2 }))],
      result: { pools },
    });
    return { wire, study: wire.portfolio as Wire, pools };
  }

  it("reads a whole study and refuses a missing, nested, duplicate, reordered or contradictory pool", () => {
    expect(readResearchPortfolio(study().wire)?.pools?.map((pool) => pool.quote)).toEqual(["USD", "USDC"]);
    const broken: Array<[string, (s: ReturnType<typeof study>) => void]> = [
      ["no pools", (s) => (s.study.result = {})],
      ["one pool short", (s) => (s.study.result = { pools: [s.pools[0]] })],
      ["a pool too many", (s) => (s.study.pool_sizes = [2, 1, 1])],
      ["sizes that miss a pack", (s) => (s.study.pool_sizes = [2, 1])],
      ["a group inside a pool", (s) => (s.pools[1].pool_sizes = [2])],
      ["a profile inside a pool", (s) => (s.pools[1].profile = "pools_v1")],
      ["pools inside a pool", (s) => (s.pools[1].result = { ...(s.pools[1].result as Wire), pools: [] })],
      ["the same pool twice", (s) => (s.study.result = { pools: [s.pools[0], s.pools[0]] })],
      [
        "two pools on one venue, quote and interval",
        (s) => {
          const order = (s.pools[0].declared_order as Wire[]).map((row) => ({
            ...row,
            pair: `C${String(row.pair)}`,
            market: `C${String(row.market)}`,
          }));
          Object.assign(s.pools[1], {
            venue: "kraken",
            quote: "USD",
            timeframe: "1h",
            declared_order: order,
            result: { ...(s.pools[1].result as Wire), timeframe: "1h" },
          });
          s.study.declared_order = [
            ...(s.pools[0].declared_order as Wire[]),
            ...order.map((row, index) => ({ ...row, index: index + 2 })),
          ];
        },
      ],
      ["pools out of order", (s) => (s.pools as Wire[]).reverse()],
      [
        "packs out of order inside a pool",
        (s) => (s.pools[1].declared_order = [...(s.pools[1].declared_order as Wire[])].reverse()),
      ],
      ["a pool from another job", (s) => (s.pools[1].job_id = "pf-2")],
      ["a pool under the study's id", (s) => (s.pools[1].run_id = s.study.run_id)],
      ["two pools under one id", (s) => (s.pools[1].run_id = s.pools[0].run_id)],
      ["a pool over another window", (s) => (s.pools[1].to_ms = at(9))],
      ["a pool whose market is in another currency", (s) => (s.pools[1].quote = "EUR")],
      ["a pool whose capital is not its ledger's", (s) => (s.pools[1].starting_capital = "10010.0000015")],
      ["a pool that did not score", (s) => (s.pools[1].status = "refused")],
      ["a combined return", (s) => (s.study.result = { pools: s.pools, total_return_pct: "1" })],
      ["a study capital", (s) => (s.study.starting_capital = "10210.2000015")],
      ["a study currency", (s) => (s.study.quote = "USD")],
      ["a study refusal count", (s) => (s.study.refusal_count = 1)],
      ["a study equity line", (s) => (s.study.equity_summary = (s.pools[0] as Wire).equity_summary)],
      ["an unknown profile", (s) => (s.study.profile = "pools_v2")],
      ["a study that never finished", (s) => ((s.wire as Wire).state = "running")],
    ];
    for (const [name, mutate] of broken) {
      const s = study();
      mutate(s);
      expect([name, readResearchPortfolio(s.wire)]).toEqual([name, null]);
    }
    const single = portfolioWire("succeeded");
    (single.portfolio as Wire).pool_sizes = [2];
    expect(readResearchPortfolio(single)).toBeNull();
  });

  it("names each pool by venue, quote and interval, keeps every amount in its own currency and never sums them", async () => {
    const client = makeClient({ getPortfolio: vi.fn(async () => portfolioOf(study().wire)) });
    await renderSetup(client);
    const toggle = within(panel()).getByLabelText("Separate capital pools");
    expect(toggle.getAttribute("aria-describedby")).toBe("kbot-research-portfolio-pools-hint");
    fireEvent.click(toggle);
    addPack(REV_A, "a.csv");
    fireEvent.click(within(panel()).getByRole("button", { name: "Save pool" }));
    const saved = within(panel()).getByRole("list", { name: "Saved pools" });
    expect(within(saved).getAllByRole("listitem")[0].textContent).toContain(
      "Starting capital 10000, in this pool's quote currency",
    );
    expect(within(panel()).getByRole("button", { name: "Remove pool 1" })).toBeTruthy();
    addPack(REV_B, "b.csv");
    fireEvent.click(within(panel()).getByRole("button", { name: "Run separately funded pools (2 of 16 packs)" }));
    const select = (await screen.findByLabelText("Inspect pool")) as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.textContent)).toEqual([
      "Pool 1 · kraken · USD · 1h · 10,010.00 USD to 11,200.00 USD",
      "Pool 2 · coinbase · USDC · 4h · 200.20 USDC to 224.00 USDC",
    ]);
    const result = screen.getByTestId("research-portfolio-study");
    expect(within(result).getByTestId("research-portfolio-study-id").textContent).toContain("8".repeat(64));
    expect(within(result).getByTestId("research-portfolio-pools-note").textContent).toContain("no combined return");
    expect(within(result).getByTestId("research-portfolio-capital").textContent).toBe("10,010.00 USD");
    expect(within(result).getByText("Simulated return on this pool's starting capital")).toBeTruthy();
    fireEvent.change(select, { target: { value: "1" } });
    expect(within(result).getByTestId("research-portfolio-capital").textContent).toBe("200.20 USDC");
    expect(within(result).getByTestId("research-portfolio-final-equity").textContent).toBe("224.00 USDC");
    // No figure adds one pool's currency to another's.
    expect(result.textContent).not.toMatch(/10,210|11,424|Total starting capital/);
    expect(result.textContent).not.toContain("USD to 224");
  });

  it("puts each fill model on the pool whose run id it names", async () => {
    const { wire, pools } = study();
    const rows = [
      { run_id: pools[0].run_id, receipt_canonical_sha256: null, model: MODEL },
      { run_id: pools[1].run_id, receipt_canonical_sha256: null, model: { ...MODEL, timeframe: "4h" } },
    ];
    const serve = (fillModels: unknown[]) =>
      vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ ...wire, fill_models: fillModels }) });
    vi.stubGlobal("fetch", serve(rows));
    const read = await createHttpClient().getPortfolio!("pf-1");
    expect(read?.pools?.map((pool) => (pool.fill_models?.[0] as { timeframe?: string })?.timeframe)).toEqual([
      "1h",
      "4h",
    ]);
    vi.stubGlobal("fetch", serve([rows[1], rows[0]]));
    const swapped = await createHttpClient().getPortfolio!("pf-1");
    expect(swapped?.pools?.map((pool) => pool.fill_models)).toEqual([undefined, undefined]);
    vi.unstubAllGlobals();
    await runPortfolio(makeClient({ getPortfolio: vi.fn(async () => read) }));
    expect(screen.getByTestId("spot-fill-model").textContent).toContain("1h bars");
    fireEvent.change(screen.getByLabelText("Inspect pool"), { target: { value: "1" } });
    expect(screen.getByTestId("spot-fill-model").textContent).toContain("4h bars");
  });

  it.each(["missing", "wrong interval", "wrong run"] as const)(
    "keeps a scored study readable without model declarations when a row is %s",
    async (problem) => {
      const { wire, pools } = study();
      const first = { run_id: pools[0].run_id, receipt_canonical_sha256: null, model: MODEL };
      const second = {
        run_id: problem === "wrong run" ? pools[0].run_id : pools[1].run_id,
        receipt_canonical_sha256: null,
        model: { ...MODEL, timeframe: problem === "wrong interval" ? "1h" : "4h" },
      };
      const fill_models = problem === "missing" ? [first] : [first, second];
      vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ...wire, fill_models })));
      const read = await createHttpClient().getPortfolio!("pf-1");
      expect(read?.pools?.map((pool) => pool.run_id)).toEqual(pools.map((pool) => pool.run_id));
      expect(read?.pools?.map((pool) => pool.fill_models)).toEqual([undefined, undefined]);
    },
  );

  it("shows a refused study's packs pool by pool, numbered within each, and names the pool that refused", async () => {
    const { study: s } = study();
    const refused = portfolioWire("failed", {
      ...s,
      status: "refused",
      code: "series_misaligned",
      message: "Pool 2. Bar 1 of pack 2 inside the window differs.",
      result: null,
      series: { pool: 2, pack: 2, bar: 1, ts_ms: at(4), expected_ts_ms: at(0), bars: 2, expected_bars: 2 },
    });
    const portfolio = portfolioOf(refused);
    expect(portfolio.pool_sizes).toEqual([2, 2]);
    expect(portfolio.series?.pool).toBe(2);
    const client = makeClient({
      getJob: vi.fn().mockResolvedValue({ id: "pf-1", state: "failed" }),
      getPortfolio: vi.fn(async () => portfolio),
    });
    const result = await runPortfolio(client);
    expect(within(result).getByTestId("research-portfolio-order-rule").textContent).toContain(
      "Each pool funds only its own packs",
    );
    const second = within(result).getByTestId("research-portfolio-pool-order-1");
    expect(within(second).getAllByRole("listitem").map((item) => item.textContent?.slice(0, 9))).toEqual([
      "1. pack-a",
      "2. pack-b",
    ]);
    expect(within(result).getByRole("heading", { name: "Pool 2" })).toBeTruthy();
    expect(within(result).getByTestId("research-portfolio-refused-series-words").textContent).toMatch(/^In pool 2: /);
    expect(within(result).getByTestId("research-portfolio-study-id").textContent).toContain("8".repeat(64));
    expect(within(result).queryByTestId("research-portfolio-run-id")).toBeNull();
  });
});

describe("Separately funded pools: one difference apart, focus, and what the form says", () => {
  /** A real route answer: four pools, each later one differing from the first by interval, quote or venue alone. */
  const ANSWER = readFileSync(join(here, "ResearchView.portfolio.pools.answer.json"), "utf8");
  const captured = (): Wire => JSON.parse(ANSWER) as Wire;
  const studyOf = (wire: Wire): Wire => wire.portfolio as Wire;
  const poolOf = (wire: Wire, index: number): Wire => ((studyOf(wire).result as Wire).pools as Wire[])[index];

  function savePool(revision: string, dataset: string): void {
    addPack(revision, dataset);
    fireEvent.click(within(panel()).getByRole("button", { name: "Save pool" }));
  }

  it("reads pools that differ by interval, quote or venue alone, and refuses any two made to match", () => {
    expect(
      readResearchPortfolio(captured())?.pools?.map((pool) => [
        pool.declared_order[0].venue,
        pool.quote,
        pool.result?.timeframe,
      ]),
    ).toEqual([
      ["kraken", "USD", "1h"],
      ["kraken", "USD", "4h"],
      ["kraken", "USDT", "1h"],
      ["coinbase", "USD", "1h"],
    ]);
    // Each rewrite is consistent everywhere the reader looks, so only the pool identity can refuse it.
    const matchFirst: Array<[string, number, (pool: Wire, entry: Wire) => void]> = [
      [
        "interval",
        1,
        (pool, entry) => {
          pool.timeframe = "1h";
          (pool.result as Wire).timeframe = "1h";
          entry.timeframe = "1h";
        },
      ],
      [
        "quote",
        2,
        (pool, entry) => {
          pool.quote = "USD";
          entry.market = "CCC/USD";
        },
      ],
      [
        "venue",
        3,
        (pool, entry) => {
          pool.venue = "kraken";
          entry.venue = "kraken";
        },
      ],
    ];
    for (const [name, index, mutate] of matchFirst) {
      const wire = captured();
      const pool = poolOf(wire, index);
      for (const entry of [(pool.declared_order as Wire[])[0], (studyOf(wire).declared_order as Wire[])[index]]) {
        mutate(pool, entry);
      }
      expect([name, readResearchPortfolio(wire)]).toEqual([name, null]);
    }
  });

  it("names every captured pool in its own currency, and shows an amount that rounds to nothing exactly", async () => {
    const wire = captured();
    (poolOf(wire, 3).result as Wire).final_equity = "0.000000499";
    await runPortfolio(makeClient({ getPortfolio: vi.fn(async () => portfolioOf(wire)) }));
    const select = screen.getByLabelText("Inspect pool") as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.textContent)).toEqual([
      "Pool 1 · kraken · USD · 1h · 10,010.00 USD to 11,200.00 USD",
      "Pool 2 · kraken · USD · 4h · 500.00 USD to 559.44 USD",
      "Pool 3 · kraken · USDT · 1h · 300.00 USDT to 335.66 USDT",
      "Pool 4 · coinbase · USD · 1h · 200.20 USD to 0.000000499 USD",
    ]);
  });

  it("moves focus to the revision field and announces a saved pool; Save pool waits for unsaved packs", async () => {
    await renderSetup(makeClient());
    fireEvent.click(within(panel()).getByLabelText("Separate capital pools"));
    const save = within(panel()).getByRole("button", { name: "Save pool" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    addPack(REV_A, "a.csv");
    addPack(REV_B, "b.csv");
    expect(save.disabled).toBe(false);
    save.focus();
    fireEvent.click(save);
    expect(save.disabled).toBe(true);
    expect(document.activeElement).toBe(within(panel()).getByLabelText("Saved revision"));
    const news = within(panel()).getByTestId("research-portfolio-pools-status");
    expect([news.getAttribute("role"), news.getAttribute("aria-live")]).toEqual(["status", "polite"]);
    expect(news.textContent).toBe(
      "Pool 1 saved: 2 packs, starting capital 10000 in its quote currency. Add the next pool's packs, or run the study.",
    );
  });

  it("moves focus to the next Remove, then the one before, then the revision field, and announces each removal", async () => {
    await renderSetup(makeClient());
    fireEvent.click(within(panel()).getByLabelText("Separate capital pools"));
    savePool(REV_A, "a.csv");
    savePool(REV_B, "b.csv");
    savePool("c".repeat(64), "c.csv");
    const news = (): string | null => within(panel()).getByTestId("research-portfolio-pools-status").textContent;
    const remove = (n: number): HTMLElement => within(panel()).getByRole("button", { name: `Remove pool ${n}` });
    remove(2).focus();
    fireEvent.click(remove(2));
    expect(document.activeElement).toBe(remove(2));
    expect(news()).toBe("Pool 2 removed. 2 pools are saved, numbered from 1.");
    fireEvent.click(remove(2));
    expect(document.activeElement).toBe(remove(1));
    expect(news()).toBe("Pool 2 removed. 1 pool is saved, numbered from 1.");
    fireEvent.click(remove(1));
    expect(document.activeElement).toBe(within(panel()).getByLabelText("Saved revision"));
    expect(news()).toBe("Pool 1 removed. No pools are saved.");
  });

  it("locks the toggle while pools are saved and says why on screen", async () => {
    await renderSetup(makeClient());
    const toggle = within(panel()).getByLabelText("Separate capital pools") as HTMLInputElement;
    const hint = within(panel()).getByTestId("research-portfolio-pools-hint");
    fireEvent.click(toggle);
    expect([toggle.disabled, hint.textContent?.includes("Remove every saved pool")]).toEqual([false, false]);
    savePool(REV_A, "a.csv");
    expect(toggle.disabled).toBe(true);
    expect(hint.textContent).toContain("Remove every saved pool to turn this off.");
    fireEvent.click(within(panel()).getByRole("button", { name: "Remove pool 1" }));
    expect([toggle.disabled, hint.textContent?.includes("Remove every saved pool")]).toEqual([false, false]);
  });

  it("drops the eight-pack limit's words once separate pools are ticked", async () => {
    await renderSetup(makeClient());
    for (let index = 0; index < 9; index += 1) {
      addPack(String(index).repeat(64), `${index}.csv`);
    }
    expect(within(panel()).getByTestId("research-portfolio-error").textContent).toBe(
      "A shared-capital backtest holds at most 8 packs.",
    );
    fireEvent.click(within(panel()).getByLabelText("Separate capital pools"));
    expect(within(panel()).queryByTestId("research-portfolio-error")).toBeNull();
    addPack("9".repeat(64), "9.csv");
    expect(within(panel()).getByRole("button", { name: "Run separately funded pools (9 of 16 packs)" })).toBeTruthy();
  });
});
