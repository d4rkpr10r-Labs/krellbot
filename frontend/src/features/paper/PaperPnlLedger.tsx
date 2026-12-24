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
 * were worked out rather than recorded), starting cash (and whether it was
 * ever deposited in the shared wallet), and what this run owns against the
 * rest of that coin in the wallet. Then the checks: whether the paper wallet
 * holds what the fills say it should, and whether this run's figures are
 * complete. A mismatch is shown with its amount, never hidden. Everything is
 * paper, simulated: never live P&L. Amounts are rounded for the screen only;
 * each rounded amount keeps its exact value in a `title`.
 *
 * Every element that says P&L also says it is not live P&L (J10.1's
 * honesty check), so the copy below says Realized, Unrealized and figures.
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
  // ``staleBecause``: a later re-read failed, so these are the last good read's figures (read at ``readAtMs``).
  | { status: "ready"; ledger: PnlLedger; readAtMs: number; staleBecause: string | null }
  | { status: "failed"; message: string };

/** Why a wallet row can't be checked, in plain words. */
const REASON_WORDS: Readonly<Record<string, string>> = {
  no_wallet: "there are no paper fills yet; the paper wallet starts at the run's first tick",
  wallet_unreadable: "the paper wallet file can't be read",
  fee_unknown: "the fee of a fill isn't known",
  fee_step_unknown:
    "a fee was worked out without the pair's price step, and the difference is within that fee estimate's rounding",
  order_records_unreadable: "the paper order records can't be read, so sales can't be linked to runs",
  balance_unreadable: "its balance in the paper wallet can't be read",
};

/** Why the paper wallet's starting cash is unknown, in plain words. */
const STARTING_CASH_WORDS: Readonly<Record<string, string>> = {
  no_paper_arm:
    "no paper run is armed on this venue now, and the paper wallet doesn't record the cash it was funded with",
  arm_details_missing: "the first armed run's starting cash or arm time isn't recorded",
  funded_before_arm:
    "the paper wallet was funded before this venue's first armed run was armed, and the cash it was funded with isn't recorded",
  funder_stopped:
    "a run that may have funded the paper wallet has stopped, and the cash it was funded with isn't recorded",
};
const STARTING_CASH_UNKNOWN = "the cash this paper wallet was funded with isn't recorded";

/** An amount of money in the quote, rounded for the screen, with its exact value in a title. */
function Money({ value, quote }: { value: string | null; quote: string }): JSX.Element {
  if (value === null) {
    return <span>unavailable</span>;
  }
  const shown = formatMoney(value, quote);
  return <span title={exactTitle(value, quote, shown)}>{shown ?? `${value} ${quote}`}</span>;
}

/** A quantity of a coin, as sent up to 8 places, with its exact value in a title. */
function Quantity({
  value,
  asset,
  missing = "unavailable",
}: {
  value: string | null;
  asset: string;
  missing?: string;
}): JSX.Element {
  if (value === null) {
    return <span>{missing}</span>;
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

function StartingCash({ run }: { run: PaperPnlLedgerRun }): JSX.Element {
  if (run.starting_cash === null) {
    return <span>{run.armed ? "unavailable" : "not kept after the run stopped"}</span>;
  }
  if (run.funded_wallet === true) {
    return <Money value={run.starting_cash} quote={run.quote} />;
  }
  if (run.funded_wallet === null) {
    // Nothing proves whether this run funded the shared wallet: never say it didn't.
    return (
      <span>
        <Money value={run.starting_cash} quote={run.quote} /> set at arm; whether it funded this shared
        wallet isn&apos;t known
      </span>
    );
  }
  // Only the run that funded the shared wallet deposited its starting cash.
  return (
    <span>
      <Money value={run.starting_cash} quote={run.quote} /> set at arm, not deposited
    </span>
  );
}

function RunRows({ run }: { run: PaperPnlLedgerRun }): JSX.Element {
  const quote = run.quote;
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
          <StartingCash run={run} />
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
          <Quantity
            value={run.external_qty}
            asset={run.base}
            missing={run.wallet_qty === null ? "unavailable" : "not known"}
          />
        </dd>
      </div>
    </dl>
  );
}

/** Where Unrealized is valued, and when: the last paper fill on the pair, with its local time. */
function MarkLine({ run }: { run: PaperPnlLedgerRun }): JSX.Element | null {
  const mark = run.mark;
  if (mark === null || mark.price === null || run.owned_qty === null || run.owned_qty === "0") {
    return null;
  }
  const at = plainTime(mark.ts_ms);
  const price = formatPrice(mark.price, run.quote) ?? `${mark.price} ${run.quote}`;
  const whose = mark.own_fill ? `, this run's own ${mark.side === "buy" ? "buy" : "sale"}` : "";
  return (
    <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-mark">
      Unrealized is valued at the last paper fill on {run.pair}
      {whose}: {price}
      {at.iso !== null ? (
        <>
          {" "}
          at <time dateTime={at.iso}>{at.text}</time>
        </>
      ) : null}
      .
    </p>
  );
}

/** The line under a run that isn't the shared wallet's funder: who funded it, and with what. */
function SharedWalletLine({ run, ledger }: { run: PaperPnlLedgerRun; ledger: PnlLedger }): JSX.Element | null {
  // Only for a run that provably didn't fund the wallet.
  if (run.funded_wallet !== false || !run.armed || !ledger.wallet.exists) {
    return null;
  }
  const funder = ledger.wallet.funded_by;
  const amount = ledger.wallet.starting_cash;
  return (
    <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-shared-wallet">
      {funder !== null && amount !== null
        ? `This venue's paper wallet is shared: it was funded once, with ${amountText(amount, ledger.wallet.starting_cash_quote, "cash")}, by ${funder.pack_id}.`
        : "This venue's paper wallet is shared: it was funded once, by an earlier run."}
    </p>
  );
}

function RunChecks({ run, ledger }: { run: PaperPnlLedgerRun; ledger: PnlLedger }): JSX.Element {
  const check = run.quantity_check;
  const held = run.wallet_check;
  return (
    <>
      {held.status === "mismatch" ? (
        <p className="kbot-paper-pnl-ledger__caution" data-testid="paper-pnl-ledger-wallet-shortfall">
          Mismatch: this run&apos;s fills say it owns {amountText(held.owned_qty, run.base, "coin")}, but
          the paper wallet holds {amountText(held.wallet_qty, run.base, "coin")}.
        </p>
      ) : null}
      {check.status === "mismatch" ? (
        <p className="kbot-paper-pnl-ledger__caution" data-testid="paper-pnl-ledger-quantity-mismatch">
          Mismatch: this run&apos;s fills hold {amountText(check.fills_qty, run.base, "coin")}, but its
          journal records {amountText(check.journal_qty, run.base, "coin")}.
        </p>
      ) : null}
      {check.status === "ambiguous" ? (
        <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-quantity-ambiguous">
          Some older records for this strategy can&apos;t be matched to a run, so its quantity
          isn&apos;t checked.
        </p>
      ) : null}
      {run.figures.status === "partial" ? (
        <p className="kbot-paper-pnl-ledger__caution" data-testid="paper-pnl-ledger-partial">
          {run.figures.reasons.includes("order_records_unreadable")
            ? `These figures may leave out a sale: the paper order records can't be read, so a sale on ${run.pair} isn't linked to this run.`
            : `These figures may leave out a sale: a sale on ${run.pair} in the paper wallet isn't linked to any run.`}
        </p>
      ) : null}
      <SharedWalletLine run={run} ledger={ledger} />
    </>
  );
}

function WalletLine({ row, ledger }: { row: PaperPnlLedgerWalletRow; ledger: PnlLedger }): JSX.Element {
  const what = row.kind === "cash" ? `${row.asset} cash` : row.asset;
  if (row.status === "matches") {
    return (
      <p className="kbot-paper-pnl-ledger__check" data-testid="paper-pnl-ledger-check">
        Matches the paper wallet: it holds {amountText(row.actual, row.asset, row.kind)}, as the
        fills say.
      </p>
    );
  }
  if (row.status === "mismatch" && row.reason === "owned_exceeds_wallet") {
    return (
      <p className="kbot-paper-pnl-ledger__caution" data-testid="paper-pnl-ledger-mismatch">
        Mismatch in {what}: the paper wallet holds {amountText(row.actual, row.asset, row.kind)},{" "}
        {amountText(row.shortfall, row.asset, row.kind)} less than the runs&apos; own fills say they
        own.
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
  let reason = row.reason !== null ? (REASON_WORDS[row.reason] ?? "it can't be read") : "it can't be read";
  if (row.reason === "starting_cash_unknown") {
    const why = ledger.wallet.starting_cash_reason;
    reason = why !== null ? (STARTING_CASH_WORDS[why] ?? STARTING_CASH_UNKNOWN) : STARTING_CASH_UNKNOWN;
  }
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
    // A re-read keeps the last answer (with the time it was read) until the new one lands.
    setState((current) => (current.status === "ready" ? current : { status: "loading" }));
    client
      .getPnlLedger({ venue, pair })
      .then((ledger) => {
        if (epoch === epochRef.current) {
          setState({ status: "ready", ledger, readAtMs: nowRef.current(), staleBecause: null });
        }
      })
      .catch((reason: unknown) => {
        if (epoch === epochRef.current) {
          const message = reason instanceof Error && reason.message ? reason.message : "read failed";
          // A failed re-read keeps the last good figures on screen, marked as from that read.
          setState((current) =>
            current.status === "ready" ? { ...current, staleBecause: message } : { status: "failed", message },
          );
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
      <p className="kbot-paper-pnl-ledger__muted">
        Historical fill replay. For current observed prices, open Paper exposure by capital pool.
      </p>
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
        <LedgerBody
          ledger={state.ledger}
          packId={packId}
          stale={state.staleBecause === null ? null : { readAtMs: state.readAtMs, message: state.staleBecause }}
        />
      ) : null}
    </div>
  );
}

/**
 * When the figures on screen are stale (a later re-read failed), when they were read and why they
 * weren't read again. A fresh read shows no clock time at all: the screen reads the same whenever it
 * is read (J10.2 compares screens across an engine restart).
 */
function StaleLine({ stale }: { stale: { readAtMs: number; message: string } }): JSX.Element {
  const readAt = plainTime(stale.readAtMs);
  return (
    <p className="kbot-paper-pnl-ledger__caution" data-testid="paper-pnl-ledger-stale">
      These figures were read
      {readAt.iso !== null ? (
        <>
          {" "}
          at <time dateTime={readAt.iso}>{readAt.text}</time>
        </>
      ) : null}
      ; reading the paper ledger again failed: {stale.message}
    </p>
  );
}

function LedgerBody({
  ledger,
  packId,
  stale,
}: {
  ledger: PnlLedger;
  packId: string | undefined;
  stale: { readAtMs: number; message: string } | null;
}): JSX.Element {
  // The status's own run first, then any stopped run on the same market.
  const runs = [...ledger.runs].sort(
    (a, b) => Number(b.pack_id === packId) - Number(a.pack_id === packId),
  );
  return (
    <>
      {stale !== null ? <StaleLine stale={stale} /> : null}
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
            <>
              <RunRows run={run} />
              <MarkLine run={run} />
            </>
          )}
          <RunChecks run={run} ledger={ledger} />
        </div>
      ))}
      {runs.length === 0 ? (
        <p className="kbot-paper-pnl-ledger__muted" data-testid="paper-pnl-ledger-empty">
          No paper fills for this run yet.
        </p>
      ) : null}
      {ledger.wallet.exists
        ? shownWalletRows(ledger, runs).map((row) => (
            <WalletLine key={`${row.kind} ${row.asset}`} row={row} ledger={ledger} />
          ))
        : null}
      {ledger.skipped_fills > 0 ? (
        <p className="kbot-paper-pnl-ledger__caution" data-testid="paper-pnl-ledger-skipped">
          {ledger.skipped_fills === 1
            ? "1 fill record in the paper wallet can't be read and was left out."
            : `${ledger.skipped_fills} fill records in the paper wallet can't be read and were left out.`}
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
          {ledger.wallet.starting_cash_reason !== null ? (
            <li>
              starting cash <code>{ledger.wallet.starting_cash_reason}</code>
            </li>
          ) : null}
          {runs.map((run) => (
            <li key={run.pack_id}>
              {run.pack_id}: fees <code>{run.fee_source}</code>, quantity{" "}
              <code>{run.quantity_check.status}</code>, wallet <code>{run.wallet_check.status}</code>,
              figures <code>{run.figures.status}</code>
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
