/**
 * Exposure by asset (M30.9): what armed paper runs hold, per venue and coin,
 * at the last paper fill price, beside Portfolio history under Advanced.
 *
 * Pinned here: it sits right after Portfolio history and reads nothing until
 * opened; it says "paper, last fill mark" and that it is not live P&L; each
 * mark's time reads in local time; a row the ledger can't confirm says "not
 * exact" in plain words; a value or share that isn't known reads "not known",
 * never 0; a coin priced in two currencies is two rows; raw codes appear only
 * under a closed Details; and the stylesheet holds at 390 px with 44 px
 * targets and no panel inside the panel. jsdom has no layout engine, so the
 * 390 px proofs read the shipped stylesheet.
 *
 * The fixture is the backend's hand-worked one (tests/test_portfolio_asset_exposure.py),
 * on a synthetic clock: not market performance.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import {
  AssetExposurePanel,
  adaptAssetExposure,
  createAssetExposureHttpClient,
  sharePercent,
  type AssetExposure,
  type AssetExposureClient,
} from "./AssetExposurePanel";

const here = dirname(fileURLToPath(import.meta.url));
const HOUR_MS = 3_600_000;
const T_FILL_MS = 1_772_409_600_000; // 2026-03-02T00:00:00Z
const at = (hour: number): number => T_FILL_MS + hour * HOUR_MS;

// The viewer is in New York: 05:00 UTC reads as midnight there.
const realTz = process.env.TZ;
beforeAll(() => {
  process.env.TZ = "America/New_York";
});
afterAll(() => {
  process.env.TZ = realTz;
});

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

type Row = Record<string, unknown>;

function asset(over: Row = {}): Row {
  return {
    venue: "kraken",
    asset: "SUI",
    wallet_asset: "SUI",
    quote: "USD",
    pairs: ["SUIUSD"],
    owned_qty: "60",
    marks: [{ pair: "SUIUSD", source: "last_paper_fill", price: "2.5", ts_ms: at(5), side: "sell" }],
    value: "150",
    value_reason: null,
    share: "0.143960013666603964",
    share_reason: null,
    figures: "exact",
    reasons: [],
    wallet_qty: "70",
    held_by_all_runs: "60",
    runs: [
      { pack_id: "sui-a", pair: "SUIUSD", owned_qty: "60", journal_qty: "60", wallet_qty: "70", shortfall: "0", reasons: [] },
    ],
    ...over,
  };
}

const ADA = asset({
  asset: "ADA",
  wallet_asset: "ADA",
  pairs: ["ADAUSD"],
  owned_qty: "200",
  marks: [{ pair: "ADAUSD", source: "last_paper_fill", price: "0.45", ts_ms: at(4), side: "sell" }],
  // The runs' fills claim 200 ADA, the wallet holds none: no value or share is put on them.
  value: null,
  value_reason: "owned_exceeds_wallet",
  share: null,
  share_reason: "value_unknown",
  figures: "not_exact",
  reasons: ["owned_exceeds_wallet", "unlinked_sale"],
  wallet_qty: "0",
  held_by_all_runs: "200",
  runs: [
    {
      pack_id: "ada-b",
      pair: "ADAUSD",
      owned_qty: "200",
      journal_qty: "200",
      wallet_qty: "0",
      shortfall: "200",
      reasons: ["owned_exceeds_wallet", "unlinked_sale"],
    },
  ],
});

const DOT = asset({
  asset: "DOT",
  wallet_asset: "DOT",
  pairs: ["DOTUSD"],
  owned_qty: "0",
  marks: [],
  value: null,
  value_reason: "no_fill",
  share: null,
  share_reason: "value_unknown",
  wallet_qty: "0",
  held_by_all_runs: "0",
  runs: [{ pack_id: "dot-c", pair: "DOTUSD", owned_qty: "0", journal_qty: "0", wallet_qty: "0", shortfall: "0", reasons: [] }],
});

const ETH = asset({
  venue: "coinbase",
  asset: "ETH",
  wallet_asset: "ETH",
  pairs: ["ETH-USD"],
  owned_qty: "0.5",
  marks: [{ pair: "ETH-USD", source: "last_paper_fill", price: "2000", ts_ms: at(2), side: "buy" }],
  value: "1000",
  share: "0.5",
  wallet_qty: "0.5",
  held_by_all_runs: "0.5",
  runs: [{ pack_id: "eth-d", pair: "ETH-USD", owned_qty: "0.5", journal_qty: "0.5", wallet_qty: "0.5", shortfall: "0", reasons: [] }],
});

function wire(over: Row = {}): Row {
  return {
    schema_version: "1",
    mode: "paper",
    presentation: "simulated",
    label: "paper, last fill mark",
    mark_source: "last_paper_fill",
    share_step: "0.000000000000000001",
    venue: null,
    wallets: [
      { venue: "kraken", quote: "USD", equity: "1041.956", equity_ts_ms: at(5), equity_reason: null, reasons: [] },
      { venue: "coinbase", quote: "USD", equity: "2000", equity_ts_ms: at(2), equity_reason: null, reasons: [] },
    ],
    assets: [asset(), ADA, DOT, ETH],
    ...over,
  };
}

/** ETH priced in USD and in USDT on one wallet, whose USDT start can't be read back. */
function twoQuotes(): Row {
  return wire({
    wallets: [
      { venue: "coinbase", quote: "USD", equity: "1000", equity_ts_ms: at(1), equity_reason: null, reasons: [] },
      { venue: "coinbase", quote: "USDT", equity: null, equity_ts_ms: null, equity_reason: "deposit_unknown", reasons: [] },
    ],
    assets: [
      asset({ ...ETH, owned_qty: "0.2", value: "400", share: "0.4" }),
      asset({
        ...ETH,
        quote: "USDT",
        pairs: ["ETH-USDT"],
        owned_qty: "0.3",
        marks: [{ pair: "ETH-USDT", source: "last_paper_fill", price: "2010", ts_ms: at(2), side: "buy" }],
        value: "603",
        share: null,
        share_reason: "deposit_unknown",
      }),
    ],
  });
}

function fakeClient(...bodies: Row[]): AssetExposureClient & { getExposure: ReturnType<typeof vi.fn> } {
  const getExposure = vi.fn();
  for (const body of bodies) getExposure.mockResolvedValueOnce(adaptAssetExposure(body));
  return { getExposure };
}

/** Render, open the Advanced section, and wait for the first answer. */
async function show(body: Row): Promise<HTMLElement> {
  const client = fakeClient(body);
  render(<AssetExposurePanel client={client} />);
  fireEvent.click(screen.getByTestId("asset-exposure-disclosure-toggle"));
  await waitFor(() => {
    expect(client.getExposure).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("asset-exposure-refresh").textContent).toBe("Refresh");
    // The answer is on screen: its rows, or the empty line.
    expect(screen.queryAllByTestId(/^asset-exposure-(row|empty|unreadable)$/).length).toBeGreaterThan(0);
  });
  return screen.getByTestId("asset-exposure");
}

function rowFor(root: HTMLElement, title: RegExp): HTMLElement {
  const row = within(root)
    .getAllByTestId("asset-exposure-row")
    .find((el) => title.test(el.querySelector("h4")?.textContent ?? ""));
  if (row === undefined) throw new Error(`no row ${title}`);
  return row;
}

/** Text a person reads: everything but the closed Details. */
function visibleText(root: HTMLElement): string {
  const copy = root.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("details").forEach((el) => el.remove());
  return copy.textContent ?? "";
}

// ---- where it sits ---------------------------------------------------------------

describe("Exposure by asset sits next to Portfolio history", () => {
  it("is mounted right after the Portfolio history section, with the Run view's refresh", () => {
    const shell = readFileSync(join(here, "../../shell/WorkstationShell.tsx"), "utf8");
    const portfolio = shell.indexOf('data-testid="paper-portfolio-disclosure"');
    expect(portfolio).toBeGreaterThan(0);
    const history = shell.indexOf("<PortfolioHistoryPanel", portfolio);
    const closes = shell.indexOf("</DisclosureSection>", history);
    expect(history).toBeGreaterThan(portfolio);
    // The next element after Portfolio history's section closes is this panel (comments aside).
    const after = shell
      .slice(closes + "</DisclosureSection>".length)
      .replace(/^\s*(\{\/\*[\s\S]*?\*\/\}\s*)*/, "");
    expect(after.startsWith("<AssetExposurePanel refreshKey={runRefreshKey} />")).toBe(true);
    expect(shell.match(/<AssetExposurePanel\b/g)).toHaveLength(1);
  });

  it("is its own Advanced section, closed by default, and reads nothing until opened", async () => {
    const client = fakeClient(wire());
    render(<AssetExposurePanel client={client} />);

    const toggle = screen.getByTestId("asset-exposure-disclosure-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.textContent).toContain("Exposure by asset");
    expect(toggle.textContent).toContain("Advanced");
    await act(async () => {});
    expect(client.getExposure).not.toHaveBeenCalled();

    fireEvent.click(toggle);
    await screen.findAllByTestId("asset-exposure-row");
    expect(client.getExposure).toHaveBeenCalledTimes(1);
  });

  it("reads again when a run changes while it is open, and keeps the last answer meanwhile", async () => {
    let answer: (body: AssetExposure) => void = () => {};
    const client = fakeClient(wire());
    client.getExposure.mockImplementationOnce(() => new Promise<AssetExposure>((resolve) => (answer = resolve)));
    const { rerender } = render(<AssetExposurePanel client={client} refreshKey={1} />);
    fireEvent.click(screen.getByTestId("asset-exposure-disclosure-toggle"));
    await screen.findAllByTestId("asset-exposure-row");

    rerender(<AssetExposurePanel client={client} refreshKey={2} />);
    await waitFor(() => expect(client.getExposure).toHaveBeenCalledTimes(2));
    // The last answer stays on screen while the new read is out.
    expect(screen.getAllByTestId("asset-exposure-row")).toHaveLength(4);
    await act(async () => {
      answer(adaptAssetExposure(wire({ assets: [ETH] })));
    });
    expect(screen.getAllByTestId("asset-exposure-row")).toHaveLength(1);
  });
});

// ---- what it says ------------------------------------------------------------------

describe("Exposure by asset in plain words", () => {
  it("says 'paper, last fill mark' and that it is simulated, not live P&L", async () => {
    const root = await show(wire());

    expect(within(root).getByTestId("asset-exposure-label").textContent).toBe("paper, last fill mark");
    const notes = within(root).getByTestId("asset-exposure-notes").textContent ?? "";
    expect(notes).toContain("Simulated paper fills, not live P&L.");
    expect(notes).toContain("valued at the last paper fill price on its pair");
    expect(notes).toContain("replayed from the wallet's fills (derived)");
    expect(notes).toContain("Only armed runs' own coins count.");
  });

  it("shows each coin's holding, last fill price, value and share of the wallet's value", async () => {
    const root = await show(wire());

    const sui = rowFor(root, /^SUI in USD/);
    expect(within(sui).getByTestId("asset-exposure-owned").textContent).toBe("60 SUI");
    expect(within(sui).getByTestId("asset-exposure-mark").textContent).toBe(
      `2.5 USD on SUIUSD at ${plainTime(at(5)).text}`,
    );
    expect(within(sui).getByTestId("asset-exposure-value").textContent).toBe("150.00 USD");
    const share = within(sui).getByTestId("asset-exposure-share");
    expect(share.textContent).toBe("14.40%");
    // The exact ratio stays reachable.
    expect(share.querySelector("[title]")?.getAttribute("title")).toBe("0.143960013666603964");
    // The outside 10 SUI show as the wallet's, never as the runs'.
    expect(within(sui).getByTestId("asset-exposure-wallet-qty").textContent).toBe("70 SUI");
    expect(within(sui).getByTestId("asset-exposure-runs").textContent).toBe("From sui-a.");
    expect(sui.getAttribute("data-exact")).toBe("1");
    expect(within(sui).queryByTestId("asset-exposure-not-exact")).toBeNull();

    const venues = within(root).getAllByTestId("asset-exposure-venue");
    expect(venues.map((v) => v.querySelector("h3")?.textContent)).toEqual([
      "Kraken paper wallet",
      "Coinbase paper wallet",
    ]);
    const kraken = within(venues[0]).getByTestId("asset-exposure-wallet");
    expect(kraken.textContent).toBe(
      `Paper wallet value in USD (derived): 1,041.96 USD, after the last paper fill at ${plainTime(at(5)).text}.`,
    );
    expect(within(kraken).getByTestId("asset-exposure-wallet-value").getAttribute("title")).toBe("1041.956 USD");
  });

  it("reads each mark's time in the viewer's local time, with the exact stamp in the markup", async () => {
    const root = await show(wire());

    const time = within(rowFor(root, /^SUI in USD/)).getByTestId("asset-exposure-mark-time");
    expect(time.tagName).toBe("TIME");
    expect(time.getAttribute("dateTime")).toBe("2026-03-02T05:00:00.000Z");
    // 05:00 UTC is midnight in New York, where this viewer is.
    expect(time.textContent).toBe(plainTime(at(5)).text);
    expect(time.textContent).toContain("12:00 AM");
    expect(time.textContent).not.toContain("5:00 AM");
  });

  it("says in plain words why a row is not exact, and never shows it as exact", async () => {
    const root = await show(wire());

    const ada = rowFor(root, /^ADA in USD/);
    expect(ada.getAttribute("data-exact")).toBe("0");
    expect(within(ada).getByTestId("asset-exposure-not-exact-tag").textContent?.trim()).toBe("not exact");
    const why = within(ada).getByTestId("asset-exposure-not-exact");
    expect(why.textContent).toContain("Not exact: these figures may be off.");
    // The shortfall is named with both amounts, never clamped away.
    expect(why.textContent).toContain("ada-b's own fills hold 200 ADA, but the paper wallet holds 0 ADA.");
    expect(why.textContent).toContain("A sale on this market isn't linked to any run");
    expect(within(ada).getByTestId("asset-exposure-owned").textContent).toBe("200 ADA");
    expect(within(ada).getByTestId("asset-exposure-value").textContent).toBe(
      "Not known: the runs' fills hold more of this coin than the paper wallet does.",
    );
    expect(within(ada).getByTestId("asset-exposure-share").textContent).toBe("Not known without a value.");
  });

  it("names a shortfall across runs when no single run's fills exceed the wallet", async () => {
    const short = asset({
      ...ETH,
      owned_qty: "0.2",
      figures: "not_exact",
      reasons: ["owned_exceeds_wallet"],
      wallet_qty: "0.4",
      held_by_all_runs: "0.5",
    });
    const root = await show(wire({ assets: [short] }));

    expect(within(root).getByTestId("asset-exposure-not-exact").textContent).toContain(
      "The runs' fills hold 0.5 ETH in all, but the paper wallet holds 0.4 ETH.",
    );
  });

  it("never shows a row as exact when the server names a reason, whatever its figures say", async () => {
    const root = await show(wire({ assets: [asset({ figures: "exact", reasons: ["journal_ambiguous"] })] }));

    const row = within(root).getByTestId("asset-exposure-row");
    expect(row.getAttribute("data-exact")).toBe("0");
    expect(within(row).getByTestId("asset-exposure-not-exact").textContent).toContain(
      "Some journal records can't be tied to one run",
    );
  });

  it("gives every reason the server sends plain words, and an unknown one a plain fallback", async () => {
    const reasons = [
      "owned_exceeds_wallet",
      "unlinked_sale",
      "order_records_unreadable",
      "journal_ambiguous",
      "journal_differs",
      "quantity_unchecked",
      "wallet_unchecked",
      "no_wallet",
      "fills_skipped",
      "fill_linked_to_two_runs",
      "wallet_unreadable",
      "balance_unreadable",
      "wallet_differs_from_fills",
      "something_new",
    ];
    const root = await show(wire({ assets: [asset({ figures: "not_exact", reasons })] }));

    const items = within(within(root).getByTestId("asset-exposure-not-exact")).getAllByRole("listitem");
    expect(items.length).toBeGreaterThanOrEqual(reasons.length);
    for (const item of items) {
      expect(item.textContent).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
    }
    expect(items.map((i) => i.textContent)).toContain("Krellbot can't confirm these figures.");
  });

  it("reads a value or share it can't know as not known, never 0", async () => {
    const root = await show(wire());

    const dot = rowFor(root, /^DOT in USD/);
    expect(within(dot).getByTestId("asset-exposure-mark").textContent).toBe("None yet");
    expect(within(dot).getByTestId("asset-exposure-value").textContent).toBe("Not known: no paper fill on DOTUSD yet.");
    expect(within(dot).getByTestId("asset-exposure-share").textContent).toBe("Not known without a value.");
    for (const id of ["asset-exposure-value", "asset-exposure-share"]) {
      expect(within(dot).getByTestId(id).textContent).not.toMatch(/0\.00|0%/);
    }
  });

  it("never shows an uncertain holding as a 0 value or a 0.00% share", async () => {
    // An ambiguous journal credits the run nothing, while its 100 SUI sit in the wallet.
    const uncertain = asset({
      owned_qty: "0",
      value: null,
      value_reason: "holding_unknown",
      share: null,
      share_reason: "value_unknown",
      figures: "not_exact",
      reasons: ["journal_ambiguous"],
      wallet_qty: "100",
      held_by_all_runs: "0",
    });
    const root = await show(wire({ assets: [uncertain] }));

    const row = within(root).getByTestId("asset-exposure-row");
    expect(row.getAttribute("data-exact")).toBe("0");
    expect(within(row).getByTestId("asset-exposure-value").textContent).toBe("Not known: a run's holding isn't certain.");
    expect(within(row).getByTestId("asset-exposure-share").textContent).toBe("Not known without a value.");
    expect(within(row).getByTestId("asset-exposure-value").textContent).not.toMatch(/0\.00/);
    expect(within(row).getByTestId("asset-exposure-share").textContent).not.toMatch(/%/);
    expect(within(row).getByTestId("asset-exposure-not-exact").textContent).toContain(
      "Some journal records can't be tied to one run",
    );
  });

  it("never shows a run whose journal records more than its fills as a 0 holding", async () => {
    // The journal records 100 SUI under a coid no fill carries; the wallet holds 100 SUI no run's fills explain.
    const differs = asset({
      owned_qty: "0",
      value: null,
      value_reason: "holding_unknown",
      share: null,
      share_reason: "value_unknown",
      figures: "not_exact",
      reasons: ["journal_differs"],
      wallet_qty: "100",
      held_by_all_runs: "0",
      runs: [{ pack_id: "sui-a", pair: "SUIUSD", owned_qty: "0", journal_qty: "100", wallet_qty: "100", shortfall: "0", reasons: ["journal_differs"] }],
    });
    const root = await show(wire({ assets: [differs] }));

    const row = within(root).getByTestId("asset-exposure-row");
    expect(within(row).getByTestId("asset-exposure-value").textContent).toBe("Not known: a run's holding isn't certain.");
    expect(within(row).getByTestId("asset-exposure-share").textContent).toBe("Not known without a value.");
    expect(within(row).getByTestId("asset-exposure-not-exact").textContent).toContain(
      "A run's fills and its journal disagree on how much it holds.",
    );
    expect(row.textContent).not.toMatch(/0\.00 USD|0\.00%/);
  });

  it("says why a value isn't known, for every reason the server sends", async () => {
    const cases: Array<[string, string]> = [
      ["holding_unknown", "Not known: a run's holding isn't certain."],
      ["owned_exceeds_wallet", "Not known: the runs' fills hold more of this coin than the paper wallet does."],
      ["wallet_unreadable", "Not known: the paper wallet can't be read."],
      ["balance_unreadable", "Not known: the paper wallet's balance of this coin can't be read."],
      ["no_fill", "Not known: no paper fill on SUIUSD yet."],
      ["something_new", "Not known."],
    ];
    for (const [reason, words] of cases) {
      const root = await show(wire({ assets: [asset({ value: null, value_reason: reason, share: null, share_reason: "value_unknown" })] }));
      expect(within(root).getByTestId("asset-exposure-value").textContent, reason).toBe(words);
      cleanup();
    }
  });

  it("marks a wallet value that may be off as not exact, and says why", async () => {
    const root = await show(
      wire({
        wallets: [
          {
            venue: "kraken",
            quote: "USD",
            equity: "1041.956",
            equity_ts_ms: at(5),
            equity_reason: null,
            reasons: ["fills_skipped", "wallet_differs_from_fills"],
          },
        ],
        assets: [asset({ figures: "not_exact", reasons: ["wallet_differs_from_fills"] })],
      }),
    );

    const line = within(root).getByTestId("asset-exposure-wallet");
    expect(line.getAttribute("data-exact")).toBe("0");
    expect(within(line).getByTestId("asset-exposure-wallet-not-exact").textContent?.trim()).toBe("not exact");
    expect(within(line).getByTestId("asset-exposure-wallet-may-be-off").textContent?.trim()).toBe(
      "It may be off: some fill records in the paper wallet can't be read; the paper wallet holds coins its fills don't explain.",
    );
    cleanup();
    const exact = await show(wire());
    const plain = within(exact).getAllByTestId("asset-exposure-wallet")[0];
    expect(plain.getAttribute("data-exact")).toBe("1");
    expect(within(plain).queryByTestId("asset-exposure-wallet-not-exact")).toBeNull();
    expect(within(plain).queryByTestId("asset-exposure-wallet-may-be-off")).toBeNull();
  });

  it("keeps a row whose mark has no usable time, and never says nothing is held when rows came", async () => {
    const zero = asset({
      marks: [{ pair: "SUIUSD", source: "last_paper_fill", price: "2.5", ts_ms: 0, side: "sell" }],
    });
    const root = await show(wire({ assets: [zero] }));
    expect(within(root).getByTestId("asset-exposure-mark").textContent).toBe("2.5 USD on SUIUSD at an unknown time");
    expect(within(root).getByTestId("asset-exposure-value").textContent).toBe("150.00 USD");
    cleanup();

    // Every row the server sent is unreadable: say so, never "No paper runs armed".
    const broken = await show(wire({ assets: [asset({ owned_qty: 60 })] }));
    expect(within(broken).queryByTestId("asset-exposure-empty")).toBeNull();
    expect(within(broken).getByTestId("asset-exposure-unreadable").textContent).toBe(
      "1 row couldn't be read, so it isn't shown.",
    );
    expect(within(broken).getByTestId("asset-exposure-codes").textContent).toContain("unreadable rows: 1");
  });

  it("says why a wallet's value or a share is not known", async () => {
    const cases: Array<[string, string, string]> = [
      ["no_fills", "not known until this wallet has a USD fill", "Not known until this wallet has a USD fill."],
      [
        "deposit_unknown",
        "not known: the USD cash this paper wallet started with can't be read back from it",
        "Not known: the USD cash this paper wallet started with can't be read back from it.",
      ],
      ["wallet_unreadable", "not known: the paper wallet can't be read", "Not known: the paper wallet can't be read."],
      ["no_account", "not known: this wallet's USD value can't be worked out", "Not known: this wallet's USD value can't be worked out."],
    ];
    for (const [reason, wallet, share] of cases) {
      const root = await show(
        wire({
          wallets: [{ venue: "kraken", quote: "USD", equity: null, equity_ts_ms: null, equity_reason: reason, reasons: [] }],
          assets: [asset({ share: null, share_reason: reason })],
        }),
      );
      expect(within(root).getByTestId("asset-exposure-wallet-unknown").textContent).toBe(`${wallet}.`);
      expect(within(root).getByTestId("asset-exposure-share").textContent).toBe(share);
      cleanup();
    }
    const root = await show(wire({ assets: [asset({ share: null, share_reason: "wallet_value_not_positive" })] }));
    expect(within(root).getByTestId("asset-exposure-share").textContent).toBe(
      "Not known: this wallet's USD value is zero or less.",
    );
  });

  it("keeps a coin priced in two currencies as two rows and says they are never added", async () => {
    const root = await show(twoQuotes());

    const rows = within(root).getAllByTestId("asset-exposure-row");
    expect(rows.map((r) => r.querySelector("h4")?.textContent)).toEqual(["ETH in USD", "ETH in USDT"]);
    expect(within(rows[0]).getByTestId("asset-exposure-value").textContent).toBe("400.00 USD");
    expect(within(rows[1]).getByTestId("asset-exposure-value").textContent).toBe("603.00 USDT");
    expect(within(root).getByTestId("asset-exposure-split").textContent).toBe(
      "ETH is priced in USD and USDT here, so it has a row for each. Amounts in different currencies are never added.",
    );
    // One wallet line per currency; no figure anywhere is a sum of the two.
    const wallets = within(root).getAllByTestId("asset-exposure-wallet");
    expect(wallets.map((w) => w.textContent?.split(":")[0])).toEqual([
      "Paper wallet value in USD (derived)",
      "Paper wallet value in USDT (derived)",
    ]);
    expect(root.textContent).not.toMatch(/1003|1,003|2000\.00 USD/);
  });

  it("keeps raw codes under a closed Details and out of everything a person reads", async () => {
    const quotes = await show(twoQuotes());
    expect(visibleText(quotes)).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
    cleanup();
    const full = await show(wire());

    const details = within(full).getByTestId("asset-exposure-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.closest("p")).toBeNull();
    expect(within(details).getByText("Details").tagName).toBe("SUMMARY");
    const codes = within(details).getByTestId("asset-exposure-codes").textContent ?? "";
    expect(codes).toContain("asset kraken ADA/USD: not_exact [owned_exceeds_wallet, unlinked_sale]");
    expect(codes).toContain("asset kraken DOT/USD: exact value no_fill share value_unknown");
    expect(codes).toContain("wallet kraken USD: known");
    expect(visibleText(full)).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
  });

  it("shows an empty home plainly, and a failed read without hiding the last answer", async () => {
    const root = await show(wire({ assets: [], wallets: [] }));
    expect(within(root).getByTestId("asset-exposure-empty").textContent).toBe(
      "No paper runs armed, so nothing is held.",
    );
    expect(within(root).queryByTestId("asset-exposure-details")).toBeNull();
    cleanup();

    const client = fakeClient(wire());
    client.getExposure.mockRejectedValueOnce(new Error("paper exposure refused: 500"));
    render(<AssetExposurePanel client={client} />);
    fireEvent.click(screen.getByTestId("asset-exposure-disclosure-toggle"));
    await screen.findAllByTestId("asset-exposure-row");
    fireEvent.click(screen.getByTestId("asset-exposure-refresh"));
    const error = await screen.findByTestId("asset-exposure-error");
    expect(error.textContent).toContain("Could not read paper exposure.");
    expect(error.textContent).toContain("The figures below are from the last read.");
    expect(error.textContent).not.toContain("500");
    expect(screen.getAllByTestId("asset-exposure-row")).toHaveLength(4);
  });
});

// ---- J10.1's wording rule ----------------------------------------------------------

/**
 * J10.1 reads every element on Run whose text says P&L or equity, and each must sit in the P&L chart
 * or Portfolio history, or say "not live P&L". This panel sits in neither, so every such element here
 * (the smallest one and every one around it) must say "not live P&L", in every state, Details included.
 */
function unlabeledPnl(root: HTMLElement): string[] {
  const says = /P&L|equity/i;
  return [root, ...Array.from(root.querySelectorAll("*"))]
    .map((el) => (el.textContent ?? "").trim())
    .filter((t) => says.test(t) && !/not live P&L/.test(t));
}

describe("Exposure by asset never says P&L or equity without 'not live P&L'", () => {
  it("holds in every state: rows, not exact, unknowns, two currencies, empty, failed, loading", async () => {
    const reasons = ["owned_exceeds_wallet", "wallet_differs_from_fills", "something_new"];
    const bodies = [
      wire(),
      twoQuotes(),
      wire({ assets: [asset({ figures: "not_exact", reasons, share: null, share_reason: "wallet_value_not_positive" })] }),
      wire({
        wallets: [{ venue: "kraken", quote: "USD", equity: null, equity_ts_ms: null, equity_reason: "no_fills", reasons }],
        assets: [asset({ share: null, share_reason: "no_fills" }), DOT],
      }),
      wire({ assets: [], wallets: [] }),
      wire({
        wallets: [
          { venue: "kraken", quote: "USD", equity: "1041.956", equity_ts_ms: 0, equity_reason: null, reasons },
        ],
        assets: [
          asset({ value: null, value_reason: "holding_unknown", share: null, share_reason: "value_unknown" }),
          asset({ asset: "BTC", marks: [{ pair: "SUIUSD", source: "x", price: "1", ts_ms: 0, side: "buy" }] }),
          asset({ owned_qty: 1 }),
        ],
      }),
    ];
    for (const body of bodies) {
      await show(body);
      const section = screen.getByTestId("asset-exposure-disclosure");
      // Details opened, so its codes are read too.
      section.querySelectorAll("details").forEach((d) => d.setAttribute("open", ""));
      expect(unlabeledPnl(section)).toEqual([]);
      cleanup();
    }
    const failing: AssetExposureClient = { getExposure: vi.fn().mockRejectedValue(new Error("x")) };
    render(<AssetExposurePanel client={failing} />);
    fireEvent.click(screen.getByTestId("asset-exposure-disclosure-toggle"));
    await screen.findByTestId("asset-exposure-error");
    expect(unlabeledPnl(screen.getByTestId("asset-exposure-disclosure"))).toEqual([]);
    cleanup();
    const pending: AssetExposureClient = { getExposure: vi.fn(() => new Promise<AssetExposure>(() => {})) };
    render(<AssetExposurePanel client={pending} />);
    fireEvent.click(screen.getByTestId("asset-exposure-disclosure-toggle"));
    await screen.findByTestId("asset-exposure-loading");
    expect(unlabeledPnl(screen.getByTestId("asset-exposure-disclosure"))).toEqual([]);
  });
});

// ---- the wire ------------------------------------------------------------------------

describe("Exposure by asset reads the wire carefully", () => {
  it("shows a share as a percent through the format helpers, shifted on the digits", () => {
    expect(sharePercent("0.143960013666603964")).toBe("14.40%");
    expect(sharePercent("0.086376008199962378")).toBe("8.64%");
    expect(sharePercent("0.5")).toBe("50.00%");
    expect(sharePercent("1.25")).toBe("125.00%");
    expect(sharePercent("0")).toBe("0.00%");
    // Not zero but under a hundredth of a percent: never "0.00%".
    expect(sharePercent("0.000000000000000001")).toBe("under 0.01%");
    // Half to even on the digits, never a float: 0.00125 is 0.125%, which rounds to 0.12%.
    expect(sharePercent("0.00125")).toBe("0.12%");
    // 1.215% is a tie on the digits, so half to even gives 1.22%; as a float, 0.01215 x 100 is 1.2149999…, 1.21%.
    expect(sharePercent("0.01215")).toBe("1.22%");
    expect(sharePercent("0.14505")).toBe("14.50%");
  });

  it("drops a malformed row or wallet rather than guess, and refuses a body without its lists", () => {
    const body = adaptAssetExposure(
      wire({
        assets: [asset(), asset({ owned_qty: 60 }), asset({ value: "lots" }), asset({ figures: "maybe" }), "x"],
        wallets: [{ venue: "kraken", quote: "USD", equity: "1e3" }, { venue: "kraken", quote: "USD", equity: "1" }],
      }),
    );
    expect(body.assets).toHaveLength(1);
    expect(body.unreadable).toBe(4);
    expect(body.wallets.map((w) => w.equity)).toEqual(["1"]);
    expect(() => adaptAssetExposure({ assets: [] })).toThrow("paper exposure body malformed");
  });

  it("reads GET /api/v1/portfolio/exposure with the session and fails on a refusal", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, json: async () => wire() })
      .mockResolvedValueOnce({ ok: false, status: 403, json: async () => ({}) });
    vi.stubGlobal("fetch", fetchMock);
    const client = createAssetExposureHttpClient();

    expect((await client.getExposure()).assets.map((a) => a.asset)).toEqual(["SUI", "ADA", "DOT", "ETH"]);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/portfolio/exposure");
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: "GET", credentials: "include" });
    await expect(client.getExposure()).rejects.toThrow("paper exposure refused: 403");
  });
});

// ---- 390 px, 44 px, one surface ----------------------------------------------------------

describe("Exposure by asset at 390 px", () => {
  const css = readFileSync(join(here, "AssetExposurePanel.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const tsx = readFileSync(join(here, "AssetExposurePanel.tsx"), "utf8");
  const narrow = css.slice(css.indexOf("@media (max-width: 640px)"));

  function rule(source: string, selector: string): string {
    const index = source.indexOf(`${selector} {`);
    expect(index, `${selector} has a rule`).toBeGreaterThanOrEqual(0);
    return source.slice(index, source.indexOf("}", index));
  }

  it("gives Refresh and Details 44 px touch targets on a phone", () => {
    expect(tsx).toMatch(/import "\.\/AssetExposurePanel\.signal\.css"/);
    expect(narrow).toMatch(
      /\.kbot-asset-exposure \.kbot-asset-exposure__button,\s*\.kbot-asset-exposure \.kbot-asset-exposure__details-toggle\s*\{\s*min-width:\s*44px;\s*min-height:\s*44px;/,
    );
  });

  it("stacks the figures in one column and wraps long words, so nothing scrolls sideways", () => {
    expect(rule(narrow, ".kbot-asset-exposure .kbot-asset-exposure__figures")).toMatch(
      /grid-template-columns:\s*minmax\(0, 1fr\);/,
    );
    for (const selector of [
      ".kbot-asset-exposure .kbot-asset-exposure__row",
      ".kbot-asset-exposure .kbot-asset-exposure__row-title",
      ".kbot-asset-exposure .kbot-asset-exposure__venue-title",
      ".kbot-asset-exposure .kbot-asset-exposure__figure dd",
      ".kbot-asset-exposure .kbot-asset-exposure__callout",
      ".kbot-asset-exposure .kbot-asset-exposure__notes",
      ".kbot-asset-exposure .kbot-asset-exposure__text",
      ".kbot-asset-exposure .kbot-asset-exposure__codes",
    ]) {
      expect(rule(css, selector)).toMatch(/overflow-wrap:\s*anywhere;/);
    }
    expect(rule(css, ".kbot-asset-exposure")).toMatch(/min-width:\s*0;/);
    // No fixed width wider than a 390 px phone's column.
    for (const match of css.matchAll(/(?:^|[\s;{])(?:min-)?width:\s*(\d+)px/g)) {
      expect(Number(match[1])).toBeLessThanOrEqual(358);
    }
    expect(css).not.toMatch(/white-space:\s*nowrap/);
  });

  it("uses tokens only, with no panel inside the panel", () => {
    expect(css.toLowerCase().match(/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/g) ?? []).toEqual([]);
    // Only the button paints a background; groups use hairline rules, callouts a left rule.
    const painted = [...css.matchAll(/([^{}]+)\{[^}]*\bbackground:/g)].map((m) => m[1].trim());
    expect(painted).toEqual([".kbot-asset-exposure .kbot-asset-exposure__button"]);
    expect(css).not.toMatch(/box-shadow/);
    expect(rule(css, ".kbot-asset-exposure .kbot-asset-exposure__callout")).toMatch(
      /border-left:\s*2px solid var\(--caution-border\);/,
    );
    expect(rule(css, ".kbot-asset-exposure .kbot-asset-exposure__venue")).toMatch(/border-top:\s*1px solid var\(--line\);/);
    // The shell paints any section.kbot-* as a panel, so the groups inside are not sections.
    expect(tsx).not.toMatch(/<section\b/);
  });

  it("renders no section and no details inside a paragraph", async () => {
    const root = await show(wire());
    expect(root.tagName).toBe("DIV");
    expect(root.querySelector("section")).toBeNull();
    expect(root.querySelector("p details, p div, p ul")).toBeNull();
  });
});
