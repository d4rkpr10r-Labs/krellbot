/**
 * The paper P&L ledger beside the Owned position sentence (M30.1,
 * KRELL-SIGNAL-20261010).
 *
 * It quotes ``GET /api/v1/paper/pnl-ledger`` through the panel's client:
 * the run's rows (realized and unrealized P&L, fees, starting cash, what the
 * run owns and what else of that coin the wallet holds), 'derived' when the
 * fees were worked out rather than recorded, and the wallet check. A
 * mismatch is shown with both amounts and the difference; an empty run says
 * so. Words are plain, raw codes stay under a closed Details, and the
 * layout holds at 390px.
 *
 * jsdom has no layout engine, so the 390px proofs read the shipped
 * declarations in PaperPnlLedger.signal.css, as the other Signal slices'
 * tests do. Every client here is an in-memory fake; the amounts are test
 * fixtures, not market performance.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PaperPnlLedger as PnlLedger, PaperPnlLedgerRun, PaperPnlLedgerWalletRow } from "./client";
import { plainTime } from "../../components/format/timeFormat";
import { adaptPnlLedger } from "./client";
import { PaperPnlLedger, hasPnlLedger } from "./PaperPnlLedger";

const here = dirname(fileURLToPath(import.meta.url));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function run(extra: Partial<PaperPnlLedgerRun> = {}): PaperPnlLedgerRun {
  return {
    pack_id: "eth-breakout",
    pair: "ETH-USD",
    armed: true,
    base: "ETH",
    quote: "USD",
    starting_cash: "1000",
    funded_wallet: true,
    fills: 5,
    stop_fills: 1,
    owned_qty: "0.16369",
    average_cost: "1928.18",
    cost_basis: "315.6237842",
    realized_pnl: "-16.652328",
    fees: "19.16",
    fees_on_buys: "11.57",
    fees_on_sells: "7.59",
    fee_source: "recorded",
    mark: { source: "last_paper_fill", price: "1931.25", ts_ms: 1_772_485_200_000, side: "buy", own_fill: false },
    unrealized_pnl: "0.5025283",
    net_pnl: "-35.3097997",
    wallet_qty: "0.16369",
    external_qty: "0",
    quantity_check: { status: "matches", journal_qty: "0.16369", fills_qty: "0.16369", difference: "0" },
    wallet_check: { status: "matches", owned_qty: "0.16369", wallet_qty: "0.16369", shortfall: "0" },
    figures: { status: "complete", reasons: [] },
    ...extra,
  };
}

function walletRow(extra: Partial<PaperPnlLedgerWalletRow> = {}): PaperPnlLedgerWalletRow {
  return {
    asset: "USD",
    kind: "cash",
    expected: "648.5638878",
    actual: "648.5638878",
    difference: "0",
    status: "matches",
    reason: null,
    starting_cash: "1000",
    shortfall: null,
    ...extra,
  };
}

function ledger(extra: Partial<PnlLedger> = {}, rows?: PaperPnlLedgerWalletRow[]): PnlLedger {
  return {
    schema_version: "1",
    mode: "paper",
    disclaimer: "Paper ledger from simulated fills, not live P&L",
    venue: "coinbase",
    pair: "ETH-USD",
    mark_source: "last_paper_fill",
    status: "matches",
    runs: [run()],
    wallet: {
      exists: true,
      starting_cash: "1000",
      starting_cash_quote: "USD",
      starting_cash_reason: null,
      funded_by: { pack_id: "eth-breakout", pair: "ETH-USD" },
      fills: 5,
      unlinked_fills: 0,
      rows: rows ?? [
        walletRow(),
        walletRow({ asset: "ETH", kind: "coin", expected: "0.16369", actual: "0.16369", starting_cash: null }),
      ],
    },
    skipped_fills: 0,
    notes: [],
    ...extra,
  };
}

async function show(body: PnlLedger, props: { packId?: string } = {}): Promise<HTMLElement> {
  const client = { getPnlLedger: vi.fn().mockResolvedValue(body) };
  render(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" {...props} />);
  const root = screen.getByTestId("paper-pnl-ledger");
  await waitFor(() => {
    expect(within(root).queryByTestId("paper-pnl-ledger-loading")).toBeNull();
  });
  return root;
}

/** The ledger's text outside its closed Details: what a person reads without opening it. */
function shownText(root: HTMLElement): string {
  const copy = root.cloneNode(true) as HTMLElement;
  copy.querySelector("details")?.remove();
  return copy.textContent ?? "";
}

describe("PaperPnlLedger rows", () => {
  it("shows the run's realized and unrealized P&L, fees, starting cash, owned and other coin, rounded with exact titles", async () => {
    const root = await show(ledger());

    const realized = within(root).getByTestId("paper-pnl-ledger-realized");
    expect(realized.textContent).toBe("Realized-16.65 USD");
    expect(within(realized).getByText("-16.65 USD").getAttribute("title")).toBe("-16.652328 USD");
    expect(within(root).getByTestId("paper-pnl-ledger-unrealized").textContent).toBe("Unrealized0.50 USD");
    expect(within(root).getByTestId("paper-pnl-ledger-fees").textContent).toBe("Fees19.16 USD");
    expect(within(root).getByTestId("paper-pnl-ledger-starting-cash").textContent).toBe("Starting cash1,000.00 USD");
    expect(within(root).getByTestId("paper-pnl-ledger-owned").textContent).toBe("Owned by this run0.16369 ETH");
    expect(within(root).getByTestId("paper-pnl-ledger-external").textContent).toBe("Other ETH in the wallet0 ETH");
    // A definition list: each label is a term, each amount its definition.
    expect(within(root).getAllByRole("term").map((node) => node.textContent)).toEqual([
      "Realized",
      "Unrealized",
      "Fees",
      "Starting cash",
      "Owned by this run",
      "Other ETH in the wallet",
    ]);
  });

  it("is labelled paper and simulated, never live P&L, in its heading", async () => {
    const root = await show(ledger());

    const heading = within(root).getByRole("heading", { name: "Paper P&L ledger: simulated fills, not live P&L" });
    expect(within(heading).getByTestId("paper-pnl-ledger-label").textContent).toBe("simulated fills, not live P&L");
    expect(root.getAttribute("aria-labelledby")).toBe(within(root).getByRole("heading").id);
  });

  it("is a labelled group, never a section the shell would paint as a nested panel", async () => {
    const root = await show(ledger());

    // The shell styles every `kbot-` section inside it as a panel box (shell.css).
    expect(root.tagName).toBe("DIV");
    expect(root.getAttribute("role")).toBe("group");
    expect(root.querySelector("section")).toBeNull();
    const shell = readFileSync(join(here, "../../styles/shell.css"), "utf8");
    expect(shell).toMatch(/\.kbot-shell__main section\[class\^="kbot-"\]/);
  });

  it("says 'derived' when the fees were worked out rather than recorded by the wallet", async () => {
    for (const [source, derived] of [
      ["derived", true],
      ["mixed", true],
      ["recorded", false],
      ["none", false],
    ] as const) {
      const root = await show(ledger({ runs: [run({ fee_source: source })] }));
      const tag = within(root).queryByTestId("paper-pnl-ledger-fees-derived");
      expect(tag?.textContent ?? null, source).toBe(derived ? "derived" : null);
      cleanup();
    }
  });

  it("puts the status's own run first and names each run when a market has several", async () => {
    const stopped = run({ pack_id: "old-run", armed: false, starting_cash: null, funded_wallet: false });
    const root = await show(ledger({ runs: [stopped, run()] }), { packId: "eth-breakout" });

    const titles = within(root).getAllByRole("heading", { level: 4 }).map((node) => node.textContent);
    expect(titles).toEqual(["eth-breakout", "old-run (stopped)"]);
    const [, second] = within(root).getAllByTestId("paper-pnl-ledger-run");
    expect(within(second).getByTestId("paper-pnl-ledger-starting-cash").textContent).toBe(
      "Starting cashnot kept after the run stopped",
    );
  });
});

describe("PaperPnlLedger wallet check", () => {
  it("says the paper wallet matches, with what it holds", async () => {
    const root = await show(ledger());

    const lines = within(root).getAllByTestId("paper-pnl-ledger-check").map((node) => node.textContent);
    expect(lines).toEqual([
      "Matches the paper wallet: it holds 648.56 USD, as the fills say.",
      "Matches the paper wallet: it holds 0.16369 ETH, as the fills say.",
    ]);
    expect(within(root).queryByTestId("paper-pnl-ledger-mismatch")).toBeNull();
  });

  it("shows a mismatch with what the fills say, what the wallet holds and the difference, as a caution", async () => {
    const root = await show(
      ledger({ status: "mismatch" }, [
        walletRow({ actual: "648.5738878", difference: "0.01", status: "mismatch" }),
        walletRow({ asset: "ETH", kind: "coin", expected: "0.16369", actual: "0.16369", starting_cash: null }),
        // Another asset the market doesn't trade: a mismatch there still shows.
        walletRow({ asset: "DOGE", kind: "other", expected: "0", actual: "7", difference: "7", status: "mismatch" }),
      ]),
    );

    const [usd, doge] = within(root).getAllByTestId("paper-pnl-ledger-mismatch");
    expect(usd.textContent).toBe(
      "Mismatch in USD cash: the fills say the paper wallet should hold 648.56 USD, but it holds 648.57 USD. Difference: 0.01 USD.",
    );
    expect(usd.className).toContain("kbot-paper-pnl-ledger__caution");
    expect(usd.tagName).toBe("P");
    expect(doge.textContent).toBe(
      "Mismatch in DOGE: the fills say the paper wallet should hold 0 DOGE, but it holds 7 DOGE. Difference: 7 DOGE.",
    );
    // The mismatch is on screen, not behind the Details.
    expect(shownText(root)).toContain("Mismatch in USD cash");
  });

  it("shows a run whose fills hold other than its journal records", async () => {
    const root = await show(
      ledger({
        runs: [
          run({
            owned_qty: "100",
            quantity_check: { status: "mismatch", journal_qty: "150", fills_qty: "100", difference: "-50" },
          }),
        ],
      }),
    );

    expect(within(root).getByTestId("paper-pnl-ledger-quantity-mismatch").textContent).toBe(
      "Mismatch: this run's fills hold 100 ETH, but its journal records 150 ETH.",
    );
  });

  it("says in plain words why the starting cash is unknown, for each reason, and keeps the codes under Details", async () => {
    const words: Record<string, string> = {
      no_paper_arm:
        "no paper run is armed on this venue now, and the paper wallet doesn't record the cash it was funded with",
      arm_details_missing: "the first armed run's starting cash or arm time isn't recorded",
      funded_before_arm:
        "the paper wallet was funded before this venue's first armed run was armed, and the cash it was funded with isn't recorded",
      funder_stopped:
        "a run that may have funded the paper wallet has stopped, and the cash it was funded with isn't recorded",
    };
    for (const [code, said] of Object.entries(words)) {
      const body = ledger({ status: "unchecked", notes: ["starting_cash_unknown"] }, [
        walletRow({ expected: null, difference: null, status: "unchecked", reason: "starting_cash_unknown" }),
      ]);
      body.wallet = { ...body.wallet, starting_cash: null, starting_cash_reason: code, funded_by: null };
      const root = await show(body);
      expect(within(root).getByTestId("paper-pnl-ledger-unchecked").textContent, code).toBe(
        `Can't check USD cash against the paper wallet: ${said}.`,
      );
      expect(shownText(root)).not.toContain(code);
      expect(within(root).getByTestId("paper-pnl-ledger-how").textContent).toContain(code);
      cleanup();
    }
  });

  it("says a cash check a fee without a price step leaves open can't be made, never a mismatch", async () => {
    const root = await show(
      ledger({ status: "unchecked", notes: ["fee_step_unknown"] }, [
        walletRow({ actual: "933.7029", expected: "933.702868", difference: "0.000032", status: "unchecked", reason: "fee_step_unknown" }),
      ]),
    );

    expect(within(root).getByTestId("paper-pnl-ledger-unchecked").textContent).toBe(
      "Can't check USD cash against the paper wallet: a fee was worked out without the pair's price step, and the difference is within that fee estimate's rounding.",
    );
    expect(within(root).queryByTestId("paper-pnl-ledger-mismatch")).toBeNull();
  });

  it("says when fill records couldn't be read and were left out", async () => {
    const root = await show(ledger({ skipped_fills: 2, notes: ["fills_skipped"] }));

    expect(within(root).getByTestId("paper-pnl-ledger-skipped").textContent).toBe(
      "2 fill records in the paper wallet can't be read and were left out.",
    );
  });
});

describe("PaperPnlLedger empty, loading and failed states", () => {
  it("says a run with no fills has none yet, with no rows and no zero profit", async () => {
    const empty = run({
      fills: 0,
      stop_fills: 0,
      owned_qty: "0",
      cost_basis: "0",
      realized_pnl: "0",
      fees: "0",
      fee_source: "none",
      mark: null,
      unrealized_pnl: "0",
      net_pnl: "0",
      wallet_qty: null,
      external_qty: null,
      quantity_check: { status: "unchecked", journal_qty: "0", fills_qty: "0", difference: "0" },
    });
    const root = await show(
      ledger({ status: "unchecked", runs: [empty], wallet: { ...ledger().wallet, exists: false, rows: [] } }),
    );

    expect(within(root).getByTestId("paper-pnl-ledger-empty").textContent).toBe("No paper fills for this run yet.");
    expect(within(root).queryByTestId("paper-pnl-ledger-rows")).toBeNull();
    expect(within(root).queryByTestId("paper-pnl-ledger-check")).toBeNull();
    expect(shownText(root)).not.toMatch(/0\.00 USD/);
  });

  it("says it is reading, then says 'unavailable' with the reason when the read fails, never a number", async () => {
    let reject: (reason: unknown) => void = () => undefined;
    const client = { getPnlLedger: vi.fn(() => new Promise<PnlLedger>((_resolve, fail) => (reject = fail))) };
    render(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" />);

    expect(screen.getByTestId("paper-pnl-ledger-loading").textContent).toBe("Reading the paper ledger…");
    await act(async () => {
      reject(new Error("No paper run on this venue and pair."));
    });
    expect(screen.getByTestId("paper-pnl-ledger-unavailable").textContent).toBe(
      "Paper ledger unavailable: No paper run on this venue and pair.",
    );
    expect(screen.queryByTestId("paper-pnl-ledger-rows")).toBeNull();
    expect(client.getPnlLedger).toHaveBeenCalledWith({ venue: "coinbase", pair: "ETH-USD" });
  });

  it("reads again when told to, and never shows an answer that arrives after a newer read", async () => {
    const answers: Array<(body: PnlLedger) => void> = [];
    const client = { getPnlLedger: vi.fn(() => new Promise<PnlLedger>((resolve) => answers.push(resolve))) };
    const { rerender } = render(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" refreshKey={0} />);
    rerender(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" refreshKey={1} />);
    expect(client.getPnlLedger).toHaveBeenCalledTimes(2);

    await act(async () => {
      answers[1](ledger({ runs: [run({ realized_pnl: "2" })] }));
    });
    await act(async () => {
      answers[0](ledger({ runs: [run({ realized_pnl: "1" })] }));
    });

    expect(screen.getByTestId("paper-pnl-ledger-realized").textContent).toBe("Realized2.00 USD");
  });

  it("is shown only for a client that can read it", () => {
    expect(hasPnlLedger({ getPnlLedger: vi.fn() })).toBe(true);
    expect(hasPnlLedger({ getStatus: vi.fn() })).toBe(false);
  });
});

describe("PaperPnlLedger never shows a figure it can't stand behind", () => {
  it("says a run's starting cash was not deposited when another run funded the shared wallet, and names that run", async () => {
    const btc = run({ pack_id: "btc-breakout", pair: "BTC-USD", base: "BTC", starting_cash: "500", funded_wallet: false });
    const root = await show(ledger({ runs: [btc] }));

    expect(within(root).getByTestId("paper-pnl-ledger-starting-cash").textContent).toBe(
      "Starting cash500.00 USD set at arm, not deposited",
    );
    expect(within(root).getByTestId("paper-pnl-ledger-shared-wallet").textContent).toBe(
      "This venue's paper wallet is shared: it was funded once, with 1,000.00 USD, by eth-breakout.",
    );
  });

  it("says the shared wallet was funded by an earlier run when who funded it isn't known", async () => {
    const btc = run({ pack_id: "btc-breakout", starting_cash: "500", funded_wallet: false });
    const body = ledger({ runs: [btc] });
    body.wallet = { ...body.wallet, starting_cash: null, starting_cash_reason: "funder_stopped", funded_by: null };
    const root = await show(body);

    expect(within(root).getByTestId("paper-pnl-ledger-shared-wallet").textContent).toBe(
      "This venue's paper wallet is shared: it was funded once, by an earlier run.",
    );
    expect(shownText(root)).not.toMatch(/500\.00 USD(?! set at arm, not deposited)/);
  });

  it("never says a run's cash wasn't deposited when whether it funded the shared wallet isn't known", async () => {
    const first = run({ funded_wallet: null });
    const body = ledger({ runs: [first] });
    body.wallet = { ...body.wallet, starting_cash: null, starting_cash_reason: "funder_stopped", funded_by: null };
    const root = await show(body);

    expect(within(root).getByTestId("paper-pnl-ledger-starting-cash").textContent).toBe(
      "Starting cash1,000.00 USD set at arm; whether it funded this shared wallet isn't known",
    );
    expect(within(root).queryByTestId("paper-pnl-ledger-shared-wallet")).toBeNull();
    expect(shownText(root)).not.toContain("not deposited");
    expect(shownText(root)).not.toContain("by an earlier run");
  });

  it("says a check can't run while the order records can't be read", async () => {
    const root = await show(
      ledger({ status: "unchecked", notes: ["order_records_unreadable"] }, [
        walletRow({ asset: "ETH", kind: "coin", status: "unchecked", reason: "order_records_unreadable", shortfall: "0.16856" }),
      ]),
    );

    expect(within(root).getByTestId("paper-pnl-ledger-unchecked").textContent).toBe(
      "Can't check ETH against the paper wallet: the paper order records can't be read, so sales can't be linked to runs.",
    );
    expect(within(root).queryByTestId("paper-pnl-ledger-mismatch")).toBeNull();
  });

  it("shows the funder's own starting cash plainly, with no shared-wallet line", async () => {
    const root = await show(ledger());

    expect(within(root).getByTestId("paper-pnl-ledger-starting-cash").textContent).toBe("Starting cash1,000.00 USD");
    expect(within(root).queryByTestId("paper-pnl-ledger-shared-wallet")).toBeNull();
  });

  it("says where and when Unrealized is valued, and when that is the run's own buy", async () => {
    const at = new Date(1_772_485_200_000);
    const own = run({ mark: { source: "last_paper_fill", price: "1928.18", ts_ms: at.getTime(), side: "buy", own_fill: true } });
    const root = await show(ledger({ runs: [own] }));

    const line = within(root).getByTestId("paper-pnl-ledger-mark");
    expect(line.textContent).toMatch(
      /^Unrealized is valued at the last paper fill on ETH-USD, this run's own buy: 1928\.18 USD at .+\.$/,
    );
    expect(line.querySelector("time")?.getAttribute("dateTime")).toBe(at.toISOString());
    cleanup();

    const other = await show(ledger());
    expect(within(other).getByTestId("paper-pnl-ledger-mark").textContent).toMatch(
      /^Unrealized is valued at the last paper fill on ETH-USD: 1931\.25 USD at .+\.$/,
    );
    cleanup();

    // Holding nothing: nothing to value, so no line.
    const flat = await show(ledger({ runs: [run({ owned_qty: "0", unrealized_pnl: "0" })] }));
    expect(within(flat).queryByTestId("paper-pnl-ledger-mark")).toBeNull();
  });

  it("shows a run owning more than the wallet holds as a mismatch, with its share of the coin not known", async () => {
    const short = run({
      pack_id: "sui-run",
      pair: "SUIUSD",
      base: "SUI",
      owned_qty: "100",
      wallet_qty: "0",
      external_qty: null,
      wallet_check: { status: "mismatch", owned_qty: "100", wallet_qty: "0", shortfall: "100" },
      figures: { status: "partial", reasons: ["unlinked_sale"] },
    });
    const root = await show(
      ledger({ status: "mismatch", runs: [short] }, [
        walletRow({ asset: "SUI", kind: "coin", expected: "0", actual: "0", difference: "0", status: "mismatch", reason: "owned_exceeds_wallet", shortfall: "100" }),
      ]),
    );

    expect(within(root).getByTestId("paper-pnl-ledger-wallet-shortfall").textContent).toBe(
      "Mismatch: this run's fills say it owns 100 SUI, but the paper wallet holds 0 SUI.",
    );
    expect(within(root).getByTestId("paper-pnl-ledger-partial").textContent).toBe(
      "These figures may leave out a sale: a sale on SUIUSD in the paper wallet isn't linked to any run.",
    );
    expect(within(root).getByTestId("paper-pnl-ledger-mismatch").textContent).toBe(
      "Mismatch in SUI: the paper wallet holds 0 SUI, 100 SUI less than the runs' own fills say they own.",
    );
    expect(within(root).getByTestId("paper-pnl-ledger-external").textContent).toBe("Other SUI in the walletnot known");
    expect(within(root).queryByTestId("paper-pnl-ledger-check")).toBeNull();
  });

  it("says when the order records can't be read, so a sale isn't linked", async () => {
    const root = await show(
      ledger({ runs: [run({ figures: { status: "partial", reasons: ["order_records_unreadable"] } })], notes: ["order_records_unreadable"] }),
    );

    expect(within(root).getByTestId("paper-pnl-ledger-partial").textContent).toBe(
      "These figures may leave out a sale: the paper order records can't be read, so a sale on ETH-USD isn't linked to this run.",
    );
  });

  it("keeps the last answer on screen while it reads again", async () => {
    const answers: Array<(body: PnlLedger) => void> = [];
    const client = { getPnlLedger: vi.fn(() => new Promise<PnlLedger>((resolve) => answers.push(resolve))) };
    const { rerender } = render(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" refreshKey={0} />);
    await act(async () => {
      answers[0](ledger());
    });
    rerender(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" refreshKey={1} />);

    // Re-reading: the last ledger stays, with the time it was read; no blank "reading" state.
    expect(screen.queryByTestId("paper-pnl-ledger-loading")).toBeNull();
    expect(screen.getByTestId("paper-pnl-ledger-realized").textContent).toBe("Realized-16.65 USD");
    await act(async () => {
      answers[1](ledger({ runs: [run({ realized_pnl: "3" })] }));
    });
    expect(screen.getByTestId("paper-pnl-ledger-realized").textContent).toBe("Realized3.00 USD");
  });
});

describe("PaperPnlLedger shows a clock time only when its figures are stale", () => {
  // Two reads a minute apart, 9:18 and 9:19 local time: what J10.2 sees across an engine restart.
  const NINE_EIGHTEEN = new Date(2026, 11, 2, 9, 18, 59).getTime();
  const NINE_NINETEEN = new Date(2026, 11, 2, 9, 19, 1).getTime();

  it("shows no clock time on a fresh read, so the same figures read the same in any minute", async () => {
    const texts: string[] = [];
    for (const at of [NINE_EIGHTEEN, NINE_NINETEEN]) {
      const client = { getPnlLedger: vi.fn().mockResolvedValue(ledger()) };
      render(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" now={() => at} />);
      const root = screen.getByTestId("paper-pnl-ledger");
      await waitFor(() => {
        expect(within(root).getByTestId("paper-pnl-ledger-realized")).toBeTruthy();
      });
      expect(within(root).queryByTestId("paper-pnl-ledger-stale")).toBeNull();
      expect(root.textContent).not.toMatch(/9:1[89]/);
      texts.push(root.textContent ?? "");
      cleanup();
    }
    expect(texts[0]).toBe(texts[1]);
  });

  it("keeps the last figures when a re-read fails, and says when they were read; a later read clears it", async () => {
    const answers: Array<{ resolve: (body: PnlLedger) => void; reject: (reason: unknown) => void }> = [];
    const client = {
      getPnlLedger: vi.fn(() => new Promise<PnlLedger>((resolve, reject) => answers.push({ resolve, reject }))),
    };
    let clock = NINE_EIGHTEEN;
    const now = () => clock;
    const { rerender } = render(
      <PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" refreshKey={0} now={now} />,
    );
    await act(async () => {
      answers[0].resolve(ledger());
    });
    expect(screen.queryByTestId("paper-pnl-ledger-stale")).toBeNull();

    // The re-read a minute later fails: the 9:18 figures stay, marked with when they were read.
    clock = NINE_NINETEEN;
    rerender(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" refreshKey={1} now={now} />);
    await act(async () => {
      answers[1].reject(new Error("paper ledger read failed: 503"));
    });
    const read = plainTime(NINE_EIGHTEEN);
    const stale = screen.getByTestId("paper-pnl-ledger-stale");
    expect(stale.textContent).toBe(
      `These figures were read at ${read.text}; reading the paper ledger again failed: paper ledger read failed: 503`,
    );
    expect(stale.querySelector("time")?.getAttribute("dateTime")).toBe(read.iso);
    expect(screen.getByTestId("paper-pnl-ledger-realized").textContent).toBe("Realized-16.65 USD");
    expect(screen.queryByTestId("paper-pnl-ledger-unavailable")).toBeNull();
    expect(unlabeledPnl(screen.getByTestId("paper-pnl-ledger"))).toEqual([]);

    // The next read works: fresh figures, and the clock time is gone again.
    rerender(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" refreshKey={2} now={now} />);
    await act(async () => {
      answers[2].resolve(ledger({ runs: [run({ realized_pnl: "3" })] }));
    });
    expect(screen.queryByTestId("paper-pnl-ledger-stale")).toBeNull();
    expect(screen.getByTestId("paper-pnl-ledger-realized").textContent).toBe("Realized3.00 USD");
    expect(screen.getByTestId("paper-pnl-ledger").textContent).not.toMatch(/9:1[89]/);
  });

  it("keeps the mark's own time, which is the fill's, not the clock's", async () => {
    const texts: string[] = [];
    for (const at of [NINE_EIGHTEEN, NINE_NINETEEN]) {
      const client = { getPnlLedger: vi.fn().mockResolvedValue(ledger()) };
      render(<PaperPnlLedger client={client} venue="coinbase" pair="ETH-USD" now={() => at} />);
      texts.push((await screen.findByTestId("paper-pnl-ledger-mark")).textContent ?? "");
      cleanup();
    }
    expect(texts[0]).toContain(`at ${plainTime(1_772_485_200_000).text}.`);
    expect(texts[0]).toBe(texts[1]);
  });
});

/**
 * J10's honesty check, made stricter: every element whose text says P&L or equity (the smallest
 * one the journey finds, and every one around it) also says "not live P&L".
 */
function unlabeledPnl(root: HTMLElement): string[] {
  const says = /P&L|equity/i;
  return [root, ...Array.from(root.querySelectorAll("*"))]
    .map((el) => (el.textContent ?? "").trim())
    .filter((text) => says.test(text) && !/not live P&L/.test(text));
}

describe("PaperPnlLedger never shows P&L without saying it is not live", () => {
  it("holds in every state: rows, derived fees, mismatches, unchecked rows, empty, skipped, several runs", async () => {
    const empty = run({ pack_id: "empty-run", fills: 0, mark: null, fee_source: "none" });
    const odd = run({
      pack_id: "old-run",
      armed: false,
      starting_cash: null,
      fee_source: "mixed",
      quantity_check: { status: "mismatch", journal_qty: "1", fills_qty: "0", difference: "-1" },
    });
    const ambiguous = run({
      pack_id: "older-run",
      quantity_check: { status: "ambiguous", journal_qty: "0", fills_qty: "0", difference: "0" },
    });
    const shared = ledger({
      runs: [
        run({
          pack_id: "short-run",
          starting_cash: "500",
          funded_wallet: false,
          external_qty: null,
          wallet_check: { status: "mismatch", owned_qty: "100", wallet_qty: "0", shortfall: "100" },
          figures: { status: "partial", reasons: ["order_records_unreadable"] },
          mark: { source: "last_paper_fill", price: "2", ts_ms: 1_772_485_200_000, side: "buy", own_fill: true },
        }),
      ],
    }, [
      walletRow({ status: "unchecked", reason: "fee_step_unknown" }),
      walletRow({ asset: "ETH", kind: "coin", status: "mismatch", reason: "owned_exceeds_wallet", shortfall: "100" }),
      walletRow({ asset: "BTC", kind: "coin", status: "unchecked", reason: "starting_cash_unknown" }),
    ]);
    shared.wallet = { ...shared.wallet, starting_cash_reason: "funder_stopped", funded_by: null };
    const bodies = [
      shared,
      ledger(),
      ledger({ runs: [empty], wallet: { ...ledger().wallet, exists: false, rows: [] } }),
      ledger({ runs: [run({ fee_source: "derived" }), odd, ambiguous, empty], skipped_fills: 1, notes: ["fills_skipped"] }, [
        walletRow({ actual: "1", difference: "-647.5638878", status: "mismatch" }),
        walletRow({ asset: "ETH", kind: "coin", status: "unchecked", reason: "fee_unknown", expected: null }),
        walletRow({ asset: "DOGE", kind: "other", expected: "0", actual: "7", difference: "7", status: "mismatch" }),
        walletRow({ asset: "USDT", status: "unchecked", reason: "starting_cash_unknown", expected: null }),
      ]),
    ];
    for (const body of bodies) {
      const root = await show(body);
      expect(unlabeledPnl(root)).toEqual([]);
      cleanup();
    }
  });

  it("holds while reading and when the read fails, whatever the client says", async () => {
    const reading = { getPnlLedger: vi.fn(() => new Promise<PnlLedger>(() => undefined)) };
    render(<PaperPnlLedger client={reading} venue="coinbase" pair="ETH-USD" />);
    expect(unlabeledPnl(screen.getByTestId("paper-pnl-ledger"))).toEqual([]);
    cleanup();

    // Each error the client itself can raise for a bad body.
    const refusals: unknown[] = [];
    for (const raw of [{ ...ledger(), pair: "BTC-USD" }, { ...ledger(), runs: null }, { ...ledger(), wallet: "x" }]) {
      try {
        adaptPnlLedger(raw as unknown as Record<string, unknown>, { venue: "coinbase", pair: "ETH-USD" });
      } catch (error) {
        refusals.push(error);
      }
    }
    expect(refusals).toHaveLength(3);
    for (const reason of [...refusals, new Error("paper ledger read failed: 500"), "not an error"]) {
      const failing = { getPnlLedger: vi.fn().mockRejectedValue(reason) };
      render(<PaperPnlLedger client={failing} venue="coinbase" pair="ETH-USD" />);
      const root = screen.getByTestId("paper-pnl-ledger");
      await waitFor(() => {
        expect(within(root).getByTestId("paper-pnl-ledger-unavailable")).toBeTruthy();
      });
      expect(unlabeledPnl(root)).toEqual([]);
      cleanup();
    }
  });
});

describe("PaperPnlLedger words and layout", () => {
  it("keeps raw codes under a closed Details and puts no Details inside a paragraph", async () => {
    const root = await show(ledger({ runs: [run({ fee_source: "derived" })] }));

    const how = within(root).getByTestId("paper-pnl-ledger-how") as HTMLDetailsElement;
    expect(how.tagName).toBe("DETAILS");
    expect(how.open).toBe(false);
    expect(how.querySelector("summary")?.textContent).toBe("How this is worked out");
    expect(how.closest("p")).toBeNull();
    const shown = shownText(root);
    for (const code of ["last_paper_fill", "recorded", "matches", "fee_source", "_"]) {
      expect(shown, code).not.toContain(code);
    }
    expect(how.textContent).toContain("last_paper_fill");
  });

  it("explains the method in plain, short words, including which side the fees come off", async () => {
    const root = await show(ledger());
    const how = within(root).getByTestId("paper-pnl-ledger-how").textContent ?? "";

    expect(how).toContain("less the average cost of what they sold");
    expect(how).toContain("Fees on buys and on sells are taken off as they are paid");
    expect(how).toContain("at the last paper fill price");
    expect(how).toContain("cash is checked for the whole wallet");
  });

  it("ships a stylesheet that holds at 390px: rows stack, amounts wrap, 44px Details, no nested panel, tokens only", () => {
    const source = readFileSync(join(here, "PaperPnlLedger.tsx"), "utf8");
    expect(source).toMatch(/import "\.\/PaperPnlLedger\.signal\.css"/);
    const css = readFileSync(join(here, "PaperPnlLedger.signal.css"), "utf8");
    const rule = (selector: string, within: string = css): string => {
      const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const match = new RegExp(`${escaped}\\s*\\{([^}]*)\\}`).exec(within);
      expect(match, selector).not.toBeNull();
      return match?.[1] ?? "";
    };

    // At phone width every row is one column: the label over its amount.
    const phone = /@media \(max-width: 640px\)\s*\{([\s\S]*)\}\s*$/.exec(css)?.[1] ?? "";
    expect(rule(".kbot-paper-pnl-ledger__rows", phone)).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)/);
    expect(rule(".kbot-paper-pnl-ledger__row", phone)).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)/);
    // Amounts and sentences wrap rather than widen a 390px page.
    expect(rule(".kbot-paper-pnl-ledger__row dd")).toMatch(/overflow-wrap:\s*anywhere/);
    expect(rule(".kbot-paper-pnl-ledger__caution")).toMatch(/overflow-wrap:\s*anywhere/);
    expect(rule(".kbot-paper-pnl-ledger")).toMatch(/min-width:\s*0/);
    // The Details summary is a 44px touch target.
    const summary = rule(".kbot-paper-pnl-ledger__how > summary");
    expect(summary).toMatch(/min-height:\s*44px/);
    expect(summary).toMatch(/min-width:\s*44px/);
    // Inside the status panel: a hairline divider, never a second surface.
    const root = rule(".kbot-paper-pnl-ledger");
    expect(root).not.toMatch(/background|border-radius|box-shadow/);
    expect(root).toMatch(/border-top:\s*1px solid var\(--line\)/);
    // A mismatch is a caution rule on the left, not a box.
    const caution = rule(".kbot-paper-pnl-ledger__caution");
    expect(caution).toMatch(/border-left:\s*2px solid var\(--caution-border\)/);
    expect(caution).not.toMatch(/background/);
    // Tokens only: no raw colour anywhere in the sheet.
    expect(css.replace(/\/\*[\s\S]*?\*\//g, "")).not.toMatch(/#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(/);
  });
});
