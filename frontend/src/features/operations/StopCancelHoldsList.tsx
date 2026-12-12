/**
 * Runs a stop cancel record holds (M46.K7), listed under Unresolved orders.
 * Krellbot started to cancel the run's stop (an exit or Close records the
 * stop before it asks the venue to cancel it) and has not seen the cancel
 * confirmed, so the run's new buys and stop raises wait, and once the
 * stop has left the book so do its exits, Close and stop repair, until the
 * venue shows what the stop did. The paper venue keeps no record of that, so
 * nothing ends a paper hold once its stop has left the book. Each run reads as
 * one plain sentence of fixed words and its market; the stop's order IDs sit
 * in a closed Details, never in the sentence.
 *
 * Check the stop is the M28.22 shape for this hold: the engine asks the venue
 * for the stop's own order record, under the venue's tick lock, and settles
 * the hold only from that answer. It never sends, places, cancels or sells,
 * and the answer says when the hold stays. A record the engine cannot read is
 * listed naming no stop, in its own sentence and without Check the stop: it
 * names no stop to ask about, so no check can end that hold.
 * Contract: KRELL-SIGNAL-20261010.
 */
import { useCallback, useEffect, useId, useRef, useState, type JSX } from "react";
import "../../components/format/NameDetails.signal.css";
import "./UnresolvedOrdersList.signal.css";
import { formatMarket } from "../../components/format/marketName";
import type { OperationsClient, SettleStopCancelResult, StopCancelHoldRow } from "./client";

const PANEL_TITLE = "Stop cancels not confirmed";
const HELPER_TEXT =
  "Check the stop asks the venue for the stop's own order record and settles the hold only from that answer. It never sends, cancels or sells. Refresh reloads the list without asking the venue.";
const EMPTY_TEXT = "No run is held by a stop cancel.";
const LIST_ERROR_PREFIX = "Could not load stop cancels — check the workstation is running.";
const RETRY_TEXT = "Retry";
const CHECK_LABEL = "Check the stop";
const CHECKING_LABEL = "Checking…";
const CHECK_FAILED_PREFIX =
  "Could not check the stop. Checking never sends an order, so you can try again.";
const SETTLED_FALLBACK = "This stop cancel no longer holds the run.";
const HELD_FALLBACK = "The hold stays. Nothing was sent to the venue.";
const MODE_PAPER = "Paper";
const MODE_LIVE = "Live";
const DETAILS_LABEL = "Details";
const VENUE_SYMBOL_TERM = "Venue symbol";
const ORDER_IDS_TERM = "Stop order IDs";

export type StopCancelHoldsListProps = {
  client: OperationsClient;
  /** Reloads the list when it changes: the view's stop cancel alerts, so a new hold shows. */
  refreshKey?: string;
  /**
   * Called with each answer the engine gave to Check the stop, and with null when a check's
   * answer did not arrive: that check may still have recorded something.
   */
  onChecked?: (result: SettleStopCancelResult | null) => void;
};

function holdKey(row: StopCancelHoldRow): string {
  return `${row.venue}\u0000${row.pair}`;
}

function holdTestId(row: StopCancelHoldRow): string {
  return `ops-stop-cancel-hold-${row.venue}-${row.pair}`;
}

/** A record the engine cannot read is listed naming no stop order (`order_ids` empty). */
function recordReadable(row: StopCancelHoldRow): boolean {
  return row.order_ids.length > 0;
}

/** The hold in one plain sentence: fixed words and the run's market, worded for its mode. */
function holdSentence(row: StopCancelHoldRow): string {
  const market = formatMarket({ venue: row.venue, pair: row.pair });
  const paper = row.mode === "paper";
  if (!recordReadable(row)) {
    const where = paper ? "the paper venue" : "the exchange";
    return `Krellbot cannot read its own record of a stop cancel for the ${paper ? "paper" : "live"} run on ${market}, so it cannot tell which stop to look up at ${where}: the run's exits, Close, stop repair, stop raises and new buys are held, and checking the stop cannot end this hold.`;
  }
  if (paper) {
    return `Krellbot started to cancel the stop of the paper run on ${market} and has not seen the cancel confirmed, so the run's new buys and stop raises are held. Once the stop has left the book, its exits, Close and stop repair are held too, and checking the stop cannot end that hold: the paper venue keeps no record of what a cancelled stop did.`;
  }
  return `Krellbot started to cancel the stop of the live run on ${market} and has not seen the cancel confirmed, so the run's new buys and stop raises are held. Once the stop has left the book, its exits, Close and stop repair are held too, until the exchange shows what the stop did.`;
}

type Feedback = { ok: boolean; text: string };

export function StopCancelHoldsList({
  client,
  refreshKey,
  onChecked,
}: StopCancelHoldsListProps): JSX.Element | null {
  const [rows, setRows] = useState<StopCancelHoldRow[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const requestRef = useRef(0);
  const [pendingKey, setPendingKey] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const baseId = useId();
  const canCheck = typeof client.settleStopCancel === "function";

  const load = useCallback(async (): Promise<void> => {
    if (typeof client.listStopCancelHolds !== "function") {
      setRows([]);
      setError(null);
      setLoading(false);
      return;
    }
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const next = await client.listStopCancelHolds();
      if (requestId !== requestRef.current) {
        return;
      }
      setRows(next);
    } catch (err) {
      if (requestId !== requestRef.current) {
        return;
      }
      setError(err instanceof Error ? err.message : String(err));
      setRows((prev) => prev ?? []);
    } finally {
      if (requestId === requestRef.current) {
        setLoading(false);
      }
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const check = useCallback(
    async (row: StopCancelHoldRow): Promise<void> => {
      if (typeof client.settleStopCancel !== "function") {
        return;
      }
      const market = formatMarket({ venue: row.venue, pair: row.pair });
      setPendingKey(holdKey(row));
      setFeedback(null);
      try {
        const result = await client.settleStopCancel(row.venue, row.pair);
        const ok = result.ok === true;
        const message =
          typeof result.message === "string" && result.message !== ""
            ? result.message
            : ok
              ? SETTLED_FALLBACK
              : HELD_FALLBACK;
        setFeedback({ ok, text: `${market}: ${message}` });
        onChecked?.(result);
        await load();
      } catch (err) {
        setFeedback({
          ok: false,
          text: `${market}: ${CHECK_FAILED_PREFIX} ${err instanceof Error ? err.message : String(err)}`,
        });
        onChecked?.(null);
      } finally {
        setPendingKey(null);
      }
    },
    [client, load, onChecked],
  );

  const showRows = rows !== null && rows.length > 0;
  // Nothing to say until a hold, an answer or a failed read: the common case adds nothing here.
  if (!showRows && error === null && feedback === null) {
    return null;
  }

  return (
    <div className="kbot-ops__unresolved" data-testid="ops-stop-cancel-holds">
      <div className="kbot-ops__unresolved-head">
        <h3 className="kbot-ops__panel-title">{PANEL_TITLE}</h3>
        <button
          type="button"
          className="kbot-ops__unresolved-refresh"
          data-testid="ops-stop-cancel-refresh"
          disabled={loading}
          aria-busy={loading || undefined}
          onClick={() => {
            void load();
          }}
        >
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      <p className="kbot-ops__unresolved-helper">{HELPER_TEXT}</p>
      {feedback !== null ? (
        feedback.ok ? (
          <p
            className="kbot-ops__unresolved-feedback"
            role="status"
            data-testid="ops-stop-cancel-feedback"
          >
            {feedback.text}
          </p>
        ) : (
          <p
            className="kbot-ops__row-result"
            role="alert"
            data-testid="ops-stop-cancel-feedback"
          >
            {feedback.text}
          </p>
        )
      ) : null}
      {error !== null ? (
        <p className="kbot-ops__row-result" role="alert" data-testid="ops-stop-cancel-error">
          {LIST_ERROR_PREFIX} {error}{" "}
          <button
            type="button"
            data-testid="ops-stop-cancel-retry"
            onClick={() => {
              void load();
            }}
          >
            {RETRY_TEXT}
          </button>
        </p>
      ) : null}
      {!showRows && error === null ? (
        <p className="kbot-ops__empty" data-testid="ops-stop-cancel-empty">
          {EMPTY_TEXT}
        </p>
      ) : null}
      {showRows ? (
        <ul className="kbot-ops__live-promote" data-testid="ops-stop-cancel-hold-rows">
          {rows!.map((row, index) => {
            const key = holdKey(row);
            const testId = holdTestId(row);
            const sentenceId = `${baseId}-hold-${index}`;
            return (
              <li key={key} className="kbot-ops__live-group" data-testid={testId}>
                <div className="kbot-ops__live-promote-line">
                  <span className="kbot-ops__deployment-market">
                    {formatMarket({ venue: row.venue, pair: row.pair })}
                  </span>
                  <span className="kbot-ops__mode-chip" data-testid={`${testId}-mode`}>
                    {row.mode === "paper" ? MODE_PAPER : MODE_LIVE}
                  </span>
                  {canCheck && recordReadable(row) ? (
                    <button
                      type="button"
                      className="kbot-ops__unresolved-resolve-submit"
                      data-testid={`${testId}-check`}
                      disabled={pendingKey !== null}
                      aria-busy={pendingKey === key || undefined}
                      aria-describedby={sentenceId}
                      onClick={() => {
                        void check(row);
                      }}
                    >
                      {pendingKey === key ? CHECKING_LABEL : CHECK_LABEL}
                    </button>
                  ) : null}
                </div>
                <div className="kbot-ops__unresolved-resolve">
                  <p
                    className="kbot-ops__unresolved-resolve-help"
                    id={sentenceId}
                    data-testid={`${testId}-sentence`}
                  >
                    {holdSentence(row)}
                  </p>
                  <details className="kbot-name-details" data-testid={`${testId}-details`}>
                    <summary className="kbot-name-details__toggle">{DETAILS_LABEL}</summary>
                    <dl className="kbot-name-details__rows">
                      <div className="kbot-name-details__row">
                        <dt>{VENUE_SYMBOL_TERM}</dt>
                        <dd>
                          <code className="kbot-name-details__value">
                            {row.venue} {row.pair}
                          </code>
                        </dd>
                      </div>
                      {row.order_ids.length > 0 ? (
                        <div
                          className="kbot-name-details__row"
                          data-testid={`${testId}-order-ids`}
                        >
                          <dt>{ORDER_IDS_TERM}</dt>
                          <dd>
                            {row.order_ids.map((id) => (
                              <code key={id} className="kbot-name-details__value">
                                {id}
                              </code>
                            ))}
                          </dd>
                        </div>
                      ) : null}
                    </dl>
                  </details>
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
