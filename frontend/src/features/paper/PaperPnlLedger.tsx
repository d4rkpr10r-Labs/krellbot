import { useEffect, useId, useRef, useState, type JSX } from "react";
import {
  exactTitle,
  formatMoney,
  formatPrice,
  formatQuantity,
} from "../../components/format/decimalFormat";
import { plainTime } from "../../components/format/timeFormat";
import type {
  PaperPnlLedger as PnlLedger,
  PaperPnlLedgerClient,
  PaperPnlLedgerRun,
  PaperPnlLedgerWalletRow,
} from "./client";
import "./PaperPnlLedger.signal.css";

/**
 * The paper P&L ledger for one market, beside (never inside) the 'Owned
 * position' sentence (M30.1, KRELL-SIGNAL-20261010).
 *
 * Reads ``GET /api/v1/paper/pnl-ledger`` through the panel's client and
 * quotes it: realized and unrealized P&L, fees (saying 'derived' when they
 * were worked out rather than recorded), starting cash, and what this run
 * owns against the rest of that coin in the wallet. Then the wallet check:
 * whether the paper wallet holds what the fills say it should. A mismatch
 * is shown with its amount, never hidden. Everything is paper, simulated:
 * never live P&L. Amounts are rounded for the screen only; each rounded
 * amount keeps its exact value in a `title`.
 */

export type PaperPnlLedgerProps = {
  client: PaperPnlLedgerClient;
  venue: string;
  pair: string;
  /** The armed run the status shows: its row comes first. */
  packId?: string;
  /** Bumped to read again (after an arm, a tick or a refresh). */
  refreshKey?: number;
  /** The clock the read time is stamped with; tests pin it. */
  now?: () => number;
};

/** Whether a paper client can read the P&L ledger; the panel shows none without it. */
export function hasPnlLedger<T extends object>(client: T): client is T & PaperPnlLedgerClient {
  return typeof (client as Partial<PaperPnlLedgerClient>).getPnlLedger === "function";
}

type LoadState =
  | { status: "loading" }
  | { status: "ready"; ledger: PnlLedger; readAtMs: number }
  | { status: "failed"; message: string };

const REASON_WORDS: Readonly<Record<string, string>> = {
  starting_cash_unknown:
    "its starting cash isn't recorded, because the run that funded this wallet is no longer armed",
  no_wallet: "there are no paper fills yet; the paper wallet starts at the run's first tick",
  wallet_unreadable: "the paper wallet file can't be read",
  fee_unknown: "the fee of a fill isn't known",
  balance_unreadable: "its balance in the paper wallet can't be read",
};

/** An amount of money in the quote, rounded for the screen, with its exact value in a title. */
function Money({ value, quote }: { value: string | null; quote: string }): JSX.Element {
  if (value === null) {
    return <span>unavailable</span>;
  }
  const shown = formatMoney(value, quote);
  return <span title={exactTitle(value, quote, shown)}>{shown ?? `${value} ${quote}`}</span>;
}

/** A quantity of a coin, as sent up to 8 places, with its exact value in a title. */
function Quantity({ value, asset }: { value: string | null; asset: string }): JSX.Element {
  if (value === null) {
    return <span>unavailable</span>;
  }
  const shown = formatQuantity(value, asset);
  return <span title={exactTitle(value, asset, shown)}>{shown ?? `${value} ${asset}`}</span>;
}

function amountText(value: string | null, code: string, kind: string): string {
  if (value === null) {
    return "unavailable";
  }
  const shown = kind === "cash" ? formatMoney(value, code) : formatQuantity(value, code);
  return shown ?? `${value} ${code}`;
}

/** The run's fees are worked out rather than recorded (for some or all of its fills). */
function feesDerived(run: PaperPnlLedgerRun): boolean {
  return run.fee_source === "derived" || run.fee_source === "mixed";
}

function RunRows({ run }: { run: PaperPnlLedgerRun }): JSX.Element {
  const quote = run.quote;
  const mark = run.mark?.price ?? null;
  return (
    <dl className="kbot-paper-pnl-ledger__rows" data-testid="paper-pnl-ledger-rows">
      <div className="kbot-paper-pnl-ledger__row" data-testid="paper-pnl-ledger-realized">
        <dt>Realized</dt>
        <dd>
          <Money value={run.realized_pnl} quote={quote} />
        </dd>
      </div>
      <div className="kbot-paper-pnl-ledger__row" data-testid="paper-pnl-ledger-unrealized">
        <dt>Unrealized</dt>
        <dd>
          <Money value={run.unrealized_pnl} quote={quote} />
          {mark !== null ? (
            <span className="kbot-paper-pnl-ledger__note">
              {" "}
              at the last paper fill price, {formatPrice(mark, quote) ?? `${mark} ${quote}`}
            </span>
          ) : null}
        </dd>
      </div>
      <div className="kbot-paper-pnl-ledger__row" data-testid="paper-pnl-ledger-fees">
        <dt>
          Fees
          {feesDerived(run) ? (
            <span className="kbot-paper-pnl-ledger__tag" data-testid="paper-pnl-ledger-fees-derived">
              derived
            </span>
          ) : null}
        </dt>
        <dd>
          <Money value={run.fees} quote={quote} />
        </dd>
      </div>
      <div className="kbot-paper-pnl-ledger__row" data-testid="paper-pnl-ledger-starting-cash">
        <dt>Starting cash</dt>
        <dd>
          {run.starting_cash !== null ? (
            <Money value={run.starting_cash} quote={quote} />
          ) : (
            <span>not kept after the run stopped</span>
          )}
        </dd>
      </div>
      <div className="kbot-paper-pnl-ledger__row" data-testid="paper-pnl-ledger-owned">
        <dt>Owned by this run</dt>
        <dd>
          <Quantity value={run.owned_qty} asset={run.base} />
        </dd>
      </div>
      <div className="kbot-paper-pnl-ledger__row" data-testid="paper-pnl-ledger-external">
        <dt>Other {run.base} in the wallet</dt>
        <dd>
          <Quantity value={run.external_qty} asset={run.base} />
        </dd>
      </div>
    </dl>
  );
}

function QuantityLine({ run }: { run: PaperPnlLedgerRun }): JSX.Element | null {
  const check = run.quantity_check;
  if (check.status === "mismatch") {
    return (
      <p className="kbot-paper-pnl-ledger__caution" data-testid="paper-pnl-ledger-quantity-mismatch">
        Mismatch: this run&apos;s fills hold {amountText(check.fills_qty, run.base, "coin")}, but its
        journal records {amountText(check.journal_qty, run.base, "coin")}.
      </p>
    );
  }
  if (check.status === "ambiguous") {
    return (
      <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-quantity-ambiguous">
        Some older records for this strategy can&apos;t be matched to a run, so its quantity
        isn&apos;t checked.
      </p>
    );
  }
  return null;
}

function WalletLine({ row }: { row: PaperPnlLedgerWalletRow }): JSX.Element {
  const what = row.kind === "cash" ? `${row.asset} cash` : row.asset;
  if (row.status === "matches") {
    return (
      <p className="kbot-paper-pnl-ledger__check" data-testid="paper-pnl-ledger-check">
        Matches the paper wallet: it holds {amountText(row.actual, row.asset, row.kind)}, as the
        fills say.
      </p>
    );
  }
  if (row.status === "mismatch") {
    return (
      <p className="kbot-paper-pnl-ledger__caution" data-testid="paper-pnl-ledger-mismatch">
        Mismatch in {what}: the fills say the paper wallet should hold{" "}
        {amountText(row.expected, row.asset, row.kind)}, but it holds{" "}
        {amountText(row.actual, row.asset, row.kind)}. Difference:{" "}
        <span title={row.difference !== null ? `${row.difference} ${row.asset}` : undefined}>
          {amountText(row.difference, row.asset, row.kind)}
        </span>
        .
      </p>
    );
  }
  const reason = row.reason !== null ? (REASON_WORDS[row.reason] ?? "it can't be read") : "it can't be read";
  return (
    <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-unchecked">
      Can&apos;t check {what} against the paper wallet: {reason}.
    </p>
  );
}

/** The wallet rows worth a line here: this market's cash and coin, and any other row that doesn't match. */
function shownWalletRows(ledger: PnlLedger, runs: PaperPnlLedgerRun[]): PaperPnlLedgerWalletRow[] {
  // The wallet keys a coin by its pair's own spelling (Kraken's XXBTZUSD holds "XXBTZ", shown as BTC),
  // so such a coin row shows here only when it doesn't match. The cash row always shows.
  const own = new Set<string>();
  for (const run of runs) {
    own.add(run.quote);
    own.add(run.base);
  }
  const rows = ledger.wallet.rows.filter((row) => own.has(row.asset) || row.status === "mismatch");
  // Cash first: the coin rows only follow.
  return [...rows.filter((row) => row.kind === "cash"), ...rows.filter((row) => row.kind !== "cash")];
}

export function PaperPnlLedger({
  client,
  venue,
  pair,
  packId,
  refreshKey = 0,
  now = Date.now,
}: PaperPnlLedgerProps): JSX.Element {
  const [state, setState] = useState<LoadState>({ status: "loading" });
  const epochRef = useRef(0);
  // A clock, not an input: a new function never triggers a read.
  const nowRef = useRef(now);
  nowRef.current = now;
  const headingId = useId();

  useEffect(() => {
    const epoch = ++epochRef.current;
    setState({ status: "loading" });
    client
      .getPnlLedger({ venue, pair })
      .then((ledger) => {
        if (epoch === epochRef.current) {
          setState({ status: "ready", ledger, readAtMs: nowRef.current() });
        }
      })
      .catch((reason: unknown) => {
        if (epoch === epochRef.current) {
          const message = reason instanceof Error && reason.message ? reason.message : "read failed";
          setState({ status: "failed", message });
        }
      });
    return () => {
      epochRef.current += 1;
    };
  }, [client, venue, pair, refreshKey]);

  return (
    // A div, not a section: the shell paints every `kbot-` section as a panel
    // (`.kbot-shell__main section[class^="kbot-"]`), and this sits inside one.
    <div className="kbot-paper-pnl-ledger" data-testid="paper-pnl-ledger" role="group" aria-labelledby={headingId}>
      {/* Every element that says P&L here also says it is not live P&L (J10's honesty check). */}
      <h3 className="kbot-paper-pnl-ledger__title" id={headingId}>
        Paper P&amp;L ledger:{" "}
        <span className="kbot-paper-pnl-ledger__label" data-testid="paper-pnl-ledger-label">
          simulated fills, not live P&amp;L
        </span>
      </h3>
      {state.status === "loading" ? (
        <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-loading">
          Reading the paper ledger…
        </p>
      ) : null}
      {state.status === "failed" ? (
        <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-unavailable">
          Paper ledger unavailable: {state.message}
        </p>
      ) : null}
      {state.status === "ready" ? (
        <LedgerBody ledger={state.ledger} packId={packId} readAtMs={state.readAtMs} />
      ) : null}
    </div>
  );
}

function LedgerBody({
  ledger,
  packId,
  readAtMs,
}: {
  ledger: PnlLedger;
  packId: string | undefined;
  readAtMs: number;
}): JSX.Element {
  // The status's own run first, then any stopped run on the same market.
  const runs = [...ledger.runs].sort(
    (a, b) => Number(b.pack_id === packId) - Number(a.pack_id === packId),
  );
  const readAt = plainTime(readAtMs);
  return (
    <>
      {runs.map((run) => (
        <div className="kbot-paper-pnl-ledger__run" data-testid="paper-pnl-ledger-run" key={run.pack_id}>
          {runs.length > 1 ? (
            <h4 className="kbot-paper-pnl-ledger__run-title">
              {run.pack_id}
              {run.armed ? "" : " (stopped)"}
            </h4>
          ) : null}
          {run.fills === 0 ? (
            <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-empty">
              No paper fills for this run yet.
            </p>
          ) : (
            <RunRows run={run} />
          )}
          <QuantityLine run={run} />
        </div>
      ))}
      {runs.length === 0 ? (
        <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-empty">
          No paper fills for this run yet.
        </p>
      ) : null}
      {ledger.wallet.exists ? (
        shownWalletRows(ledger, runs).map((row) => <WalletLine key={`${row.kind} ${row.asset}`} row={row} />)
      ) : null}
      {ledger.skipped_fills > 0 ? (
        <p className="kbot-paper-pnl-ledger__caution" data-testid="paper-pnl-ledger-skipped">
          {ledger.skipped_fills === 1
            ? "1 fill record in the paper wallet can't be read and was left out."
            : `${ledger.skipped_fills} fill records in the paper wallet can't be read and were left out.`}
        </p>
      ) : null}
      {readAt.iso !== null ? (
        <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-read-at">
          Read <time dateTime={readAt.iso}>{readAt.text}</time>
        </p>
      ) : null}
      <details className="kbot-paper-pnl-ledger__how" data-testid="paper-pnl-ledger-how">
        <summary>How this is worked out</summary>
        <p>
          Realized is what sales brought in, less the average cost of what they sold. Fees on buys
          and on sells are taken off as they are paid; they aren&apos;t part of the cost. Fees the
          paper wallet recorded are used as they are; for an older fill without one, the fee is
          derived the way the paper venue charges it. Unrealized is what this run holds, valued at
          the last paper fill price, less what it cost, before the fee a sale would pay.
        </p>
        <p>
          Runs on one venue share one paper wallet, funded once by the first run armed there, so
          cash is checked for the whole wallet: starting cash plus every fill must equal what the
          wallet holds.
        </p>
        <ul className="kbot-paper-pnl-ledger__codes">
          <li>
            status <code>{ledger.status}</code>
          </li>
          <li>
            mark <code>{ledger.mark_source}</code>
          </li>
          {runs.map((run) => (
            <li key={run.pack_id}>
              {run.pack_id}: fees <code>{run.fee_source}</code>, quantity{" "}
              <code>{run.quantity_check.status}</code>
            </li>
          ))}
          {ledger.wallet.rows.map((row) => (
            <li key={`${row.kind} ${row.asset}`}>
              {row.asset}: <code>{row.status}</code>
              {row.reason !== null ? (
                <>
                  {" "}
                  <code>{row.reason}</code>
                </>
              ) : null}
            </li>
          ))}
          {ledger.notes.map((note) => (
            <li key={note}>
              note <code>{note}</code>
            </li>
          ))}
        </ul>
      </details>
    </>
  );
}
