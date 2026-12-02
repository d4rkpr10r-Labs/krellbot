/**
 * The paper client's P&L ledger read (M30.1): ``GET /api/v1/paper/pnl-ledger``
 * for one market, quoted as served. A body for another market is refused, a
 * value that is not a plain decimal is never repaired, and a refusal throws
 * the server's plain ``detail``.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { adaptPnlLedger, createHttpClient } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const SELECT = { venue: "coinbase", pair: "ETH-USD" };

function body(extra: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    schema_version: "1",
    mode: "paper",
    presentation: "simulated",
    disclaimer: "Paper ledger from simulated fills, not live P&L",
    venue: "coinbase",
    pair: "ETH-USD",
    mark_source: "last_paper_fill",
    fee_taker_bps: 120,
    status: "matches",
    runs: [
      {
        pack_id: "eth-breakout",
        pair: "ETH-USD",
        mode: "paper",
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
        mark: { source: "last_paper_fill", price: "1928.18", ts_ms: 1772485200000, side: "buy", own_fill: true },
        unrealized_pnl: "0",
        net_pnl: "-35.812328",
        wallet_qty: "0.16369",
        external_qty: "0",
        quantity_check: { status: "matches", journal_qty: "0.16369", fills_qty: "0.16369", difference: "0" },
        wallet_check: { status: "matches", owned_qty: "0.16369", wallet_qty: "0.16369", shortfall: "0" },
        figures: { status: "complete", reasons: [] },
      },
    ],
    wallet: {
      exists: true,
      starting_cash: "1000",
      starting_cash_quote: "USD",
      starting_cash_reason: null,
      funded_by: { pack_id: "eth-breakout", pair: "ETH-USD" },
      fills: 5,
      unlinked_fills: 0,
      rows: [
        {
          asset: "USD",
          kind: "cash",
          starting_cash: "1000",
          expected: "648.5638878",
          actual: "648.5638878",
          difference: "0",
          status: "matches",
          reason: null,
        },
      ],
    },
    skipped_fills: 0,
    notes: [],
    ...extra,
  };
}

describe("paper client P&L ledger read", () => {
  it("reads one market's ledger with the session envelope and quotes its decimals exactly", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(body()), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const ledger = await createHttpClient().getPnlLedger(SELECT);

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/paper/pnl-ledger?venue=coinbase&pair=ETH-USD");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    const [run] = ledger.runs;
    expect([run.realized_pnl, run.cost_basis, run.fees, run.fee_source]).toEqual([
      "-16.652328",
      "315.6237842",
      "19.16",
      "recorded",
    ]);
    expect(ledger.wallet.rows[0]).toEqual({
      asset: "USD",
      kind: "cash",
      starting_cash: "1000",
      expected: "648.5638878",
      actual: "648.5638878",
      difference: "0",
      status: "matches",
      reason: null,
      shortfall: null,
    });
    expect([ledger.wallet.funded_by, ledger.wallet.starting_cash_reason]).toEqual([
      { pack_id: "eth-breakout", pair: "ETH-USD" },
      null,
    ]);
    expect([run.mark?.own_fill, run.mark?.side, run.wallet_check.status, run.figures.status]).toEqual([
      true,
      "buy",
      "matches",
      "complete",
    ]);
  });

  it("refuses a ledger for another market, or one without runs and wallet rows", () => {
    expect(() => adaptPnlLedger(body({ pair: "BTC-USD" }), SELECT)).toThrow(/another market/);
    expect(() => adaptPnlLedger(body({ runs: null }), SELECT)).toThrow(/missing runs/);
    expect(() => adaptPnlLedger(body({ wallet: "x" }), SELECT)).toThrow(/malformed/);
  });

  it("keeps an unknown funder unknown: funded_wallet is true, false or null, never guessed", () => {
    for (const [sent, kept] of [[true, true], [false, false], [null, null], ["yes", null]] as const) {
      const raw = body();
      (raw.runs as Array<Record<string, unknown>>)[0].funded_wallet = sent;
      expect(adaptPnlLedger(raw, SELECT).runs[0].funded_wallet).toBe(kept);
    }
  });

  it("never repairs a value that is not a plain decimal", () => {
    const raw = body();
    const [run] = raw.runs as Array<Record<string, unknown>>;
    run.realized_pnl = 12.5;
    run.fees = "1e3";
    const ledger = adaptPnlLedger(raw, SELECT);
    expect([ledger.runs[0].realized_pnl, ledger.runs[0].fees]).toEqual([null, null]);
  });

  it("throws the server's plain detail on a refusal", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({ schema_version: "1", code: "no_paper_run", detail: "No paper run on this venue and pair." }),
          { status: 404 },
        ),
      ),
    );

    await expect(createHttpClient().getPnlLedger(SELECT)).rejects.toThrow("No paper run on this venue and pair.");
  });
});
