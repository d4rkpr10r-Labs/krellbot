import { useEffect, useId, useRef, useState, type JSX } from "react";
import { formatMarket } from "../../components/format/marketName";
import { CarriedDepthFill } from "../paper/DepthFill";
import { units } from "./BarAndFills";
import { RECORDED_DEPTH_MAX_AGE_MS, type FillLeg, type RecordedDepth as Depth, type RecordedDepthRead } from "./client";
import "./RecordedDepth.signal.css";

/**
 * One bar's first fill beside the order book recorded at that bar's open
 * (M-03b, ADR 0715; KRELL-SIGNAL-20261010). Read only on request. The server
 * walks the fill the run recorded against the newest book this workstation
 * recorded at or before the open, at most 15 seconds earlier, on the run's
 * exact venue and pair, and says why when it cannot. One isolated order
 * against one recorded book: no order is sent, and the backtest, its
 * balances and its later bars stay as they are. Amounts are the served
 * decimal text, every digit.
 */

const MAX_AGE_SECONDS = RECORDED_DEPTH_MAX_AGE_MS / 1000;
const CHECK_LABEL = "Check recorded depth";
const AGAIN_LABEL = "Check again";
const CHECKING_LABEL = "Checking recorded depth…";
const INTRO_COPY =
  "Checks this bar's first fill against the newest order book this workstation recorded for exactly this " +
  `market at or before the bar opened, at most ${MAX_AGE_SECONDS} seconds earlier.`;
const NOTE_COPY =
  "One isolated order against one recorded book, not evidence of a real fill. No order is sent, and the " +
  "backtest, its balances and its later bars stay as they are.";
const WAIT_COPY = "Checking the book recorded at this bar's open.";
const MISSING_COPY = "Krellbot no longer has this job, so there is nothing to check. Open another result from Jobs.";
const UNREADABLE_COPY = "The check came back in a form this screen cannot verify, so nothing is shown. Try again.";
const OFFLINE_COPY =
  "The workstation did not answer, so nothing was checked. Check that Krellbot is still running, then try again.";
const STOP_COPY = "The candle does not say when inside the bar the stop fired, so no book can be matched to it.";
const DEEPER_COPY = "Only recorded levels count: liquidity past the last recorded level is unknown.";
const CUT_COPY = "The recorder kept only the best 50 levels of this book.";

/** Why a checked fill's outcome is unknown, by the server's code. */
const UNKNOWN: Record<string, string> = {
  stop_timing: `This bar's first fill is a stop. ${STOP_COPY}`,
  order_out_of_range: "This order's size is outside what a recorded book can be checked against.",
  fee_out_of_range: "This run's fee rate is outside the 0 to 10000 bps a fill can be checked at.",
  not_recorded: "No book was recorded for this market at or before the bar opened.",
  stale: `The newest book before the open was recorded more than ${MAX_AGE_SECONDS} seconds earlier.`,
  gap:
    "The recording has a gap, a failed read or a clock change around the open, so the book in force then " +
    "is not known.",
  invalid_book: "The book recorded at the open fails its checks, so it is not used.",
  read_failed: "The recording couldn't be read just now. Try again.",
};

/** Why this bar's fill cannot be checked at all, by the server's code. */
const REFUSED: Record<string, string> = {
  not_a_backtest: "Only a single backtest's fills can be checked.",
  not_finished: "The run has not finished. Check again when it has.",
  not_succeeded: "The run failed or was cancelled, so it has no fills.",
  run_unverified: "This run's stored record or receipt does not check out, so its fills are not checked.",
  holdout: "Bars of a confirmation run, and bars inside a run's declared holdout, are never checked.",
  market_unsupported: "Krellbot does not record order books for this market.",
  no_bar: "This bar is not in the run's trace.",
  repeated_time: "Another row in this trace has the same time, so the run's fills cannot say which row they belong to.",
  fills_unverified: "This run's fills record is missing, damaged or incomplete, so there is no fill to check.",
  no_fill: "The run recorded no fill on this bar.",
  unreadable: "This run's records couldn't be read just now. Try again.",
};

/** Refusals that checking again cannot change. */
const SETTLED = new Set([
  "not_a_backtest",
  "not_succeeded",
  "run_unverified",
  "holdout",
  "market_unsupported",
  "no_bar",
  "repeated_time",
  "fills_unverified",
  "no_fill",
]);

type Load =
  | { status: "idle" | "loading" | "missing" | "unreadable" | "offline" }
  | { status: "refused"; reason: string }
  | { status: "ready"; depth: Depth }
  | { status: "failed"; message: string };

export type RecordedDepthProps = {
  jobId: string;
  /** The selected bar's time: its open, in milliseconds. */
  barTs: number;
  /** The first fill the run filed under this bar: the check walks exactly this order. */
  leg: FillLeg;
  /** The result's receipt, for the units of its market. */
  receipt: Record<string, unknown>;
  read: (jobId: string, barTs: number, signal?: AbortSignal) => Promise<RecordedDepthRead>;
};

/** "2026-03-02 08:59:59.500": a time to the millisecond, in UTC; past the calendar's range, the raw milliseconds. */
function utcMillisecond(ms: number): string {
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) {
    return `${ms} ms since 1970-01-01`;
  }
  const iso = date.toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 23)}`;
}

function withUnit(text: string, unit: string | undefined): string {
  return `${text} ${unit ?? "(unit unknown)"}`;
}

/** A network failure or a deadline that passed: the workstation did not answer. */
function didNotAnswer(error: unknown): boolean {
  return error instanceof TypeError || (error instanceof Error && error.message.startsWith("read timed out"));
}

function unknownWords(depth: Depth): string {
  const why = depth.reason === null ? "" : (UNKNOWN[depth.reason] ?? `It cannot be told (${depth.reason}).`);
  const stale = depth.reason === "stale" && depth.book !== null ? ` That book was ${depth.book.age_ms} ms old.` : "";
  return `Unknown. ${why}${stale}`;
}

function comparedWords(depth: Depth): string {
  const fill = depth.fill;
  if (fill === null) {
    return "";
  }
  return fill.status === "filled"
    ? "The recorded book could have filled all of this order."
    : fill.status === "partial"
      ? "The recorded book could have filled only part of this order."
      : "The recorded book could have filled none of this order.";
}

export function RecordedDepth({ jobId, barTs, leg, receipt, read }: RecordedDepthProps): JSX.Element {
  // An answer belongs to the bar it was asked for: another bar or job reads idle again.
  const asked = `${jobId}/${barTs}`;
  const [state, setState] = useState<{ asked: string; load: Load } | null>(null);
  const load: Load = state?.asked === asked ? state.load : { status: "idle" };
  const pending = useRef<AbortController | null>(null);
  const title = useRef<HTMLParagraphElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const refocus = useRef(false);
  const titleId = useId();
  const [base, quote] = units(receipt);

  // Leaving the bar drops the read in flight and any late answer; a dropped
  // read offers the button again rather than waiting forever.
  useEffect(
    () => () => {
      if (pending.current !== null) {
        pending.current.abort();
        pending.current = null;
        setState((current) => (current?.load.status === "loading" ? null : current));
      }
    },
    [asked, read],
  );

  // A refusal that checking again cannot change takes the button away. If it
  // still had focus then, focus fell to the page with it, so it moves to the
  // title, as in the per-bar equity panel; a user who moved on keeps their place.
  useEffect(() => {
    if (!refocus.current || load.status === "loading") {
      return;
    }
    refocus.current = false;
    const active = document.activeElement;
    if (active === null || active === document.body) {
      title.current?.focus();
    }
  }, [load.status]);

  const check = async (): Promise<void> => {
    if (load.status === "loading") {
      return;
    }
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setState({ asked, load: { status: "loading" } });
    let next: Load;
    try {
      const answer = await read(jobId, barTs, controller.signal);
      if (answer.status === "loaded") {
        const { order } = answer.depth;
        // The check must be of the very fill shown above, digit for digit.
        next =
          order.side === leg.side && order.quantity === leg.qty && order.price === leg.price
            ? { status: "ready", depth: answer.depth }
            : { status: "unreadable" };
      } else if (answer.status === "refused") {
        next = { status: "refused", reason: answer.reason };
      } else {
        next = { status: answer.status };
      }
    } catch (error) {
      next = didNotAnswer(error)
        ? { status: "offline" }
        : { status: "failed", message: error instanceof Error ? error.message : String(error) };
    }
    // A later request, another bar or another job: this answer is stale and is not shown.
    if (pending.current !== controller || controller.signal.aborted) {
      return;
    }
    pending.current = null;
    // Read before the button can go: is focus still on it?
    refocus.current = document.activeElement !== null && document.activeElement === button.current;
    setState({ asked, load: next });
  };

  const busy = load.status === "loading";
  const depth = load.status === "ready" ? load.depth : null;
  const offered = !leg.is_stop && load.status !== "missing" && (load.status !== "refused" || !SETTLED.has(load.reason));
  const status = leg.is_stop
    ? `Unknown. ${UNKNOWN.stop_timing}`
    : busy
      ? WAIT_COPY
      : depth !== null
        ? depth.status === "compared"
          ? comparedWords(depth)
          : unknownWords(depth)
        : load.status === "refused"
          ? `This bar's fill can't be checked. ${REFUSED[load.reason] ?? `(${load.reason})`}`
          : load.status === "missing"
            ? MISSING_COPY
            : load.status === "unreadable"
              ? UNREADABLE_COPY
              : "";
  const fill = depth?.status === "compared" ? depth.fill : null;
  const book = depth?.status === "compared" ? depth.book : null;
  const buy = leg.side === "buy";
  return (
    <section className="kbot-research__recorded-depth" data-testid="research-recorded-depth" aria-labelledby={titleId}>
      <p className="kbot-research__bar-fills-title" id={titleId} ref={title} tabIndex={-1}>
        Recorded depth at this bar's open
      </p>
      {depth === null ? <p className="kbot-research__recorded-depth-note">{INTRO_COPY}</p> : null}
      {depth !== null ? (
        <dl className="kbot-research__recorded-depth-readout" data-testid="research-recorded-depth-result">
          <div>
            <dt>Market</dt>
            <dd>{formatMarket({ venue: depth.venue, pair: depth.pair })}</dd>
          </div>
          <div>
            <dt>Order checked</dt>
            <dd>{`${buy ? "Buy" : "Sell"} ${withUnit(depth.order.quantity, base)}, filled in the backtest at ${withUnit(depth.order.price, quote)}`}</dd>
          </div>
          {book !== null ? (
            <div>
              <dt>Book used</dt>
              <dd>{`Recorded ${utcMillisecond(book.observed_ms)} UTC, ${book.age_ms} ms before the open`}</dd>
            </div>
          ) : null}
          {fill !== null ? (
            <>
              <div>
                <dt>Would fill</dt>
                <dd>{withUnit(fill.filled, base)}</dd>
              </div>
              <div>
                <dt>Would not fill</dt>
                <dd>
                  {fill.unfilled_because === null
                    ? "Nothing"
                    : `${withUnit(fill.remaining, base)}, because the recorded levels ran out, and deeper liquidity is unknown`}
                </dd>
              </div>
              <div>
                <dt>{buy ? "Cost at book prices" : "Proceeds at book prices"}</dt>
                <dd>{withUnit(fill.notional, quote)}</dd>
              </div>
              <div>
                <dt>Fee</dt>
                <dd>{`${withUnit(fill.fee, quote)}, at the run's ${depth.fee_bps} bps`}</dd>
              </div>
              <div>
                <dt>Unused volume</dt>
                <dd>{`${withUnit(depth.unused ?? "", base)} left on the ${buy ? "asks" : "bids"}`}</dd>
              </div>
            </>
          ) : null}
        </dl>
      ) : null}
      {book !== null ? (
        <p className="kbot-research__recorded-depth-note">{book.truncated ? `${CUT_COPY} ${DEEPER_COPY}` : DEEPER_COPY}</p>
      ) : null}
      {depth?.stop_excluded ? (
        <p className="kbot-research__recorded-depth-note">{`The stop later on this bar is not checked. ${STOP_COPY}`}</p>
      ) : null}
      {!leg.is_stop ? <p className="kbot-research__recorded-depth-note">{NOTE_COPY}</p> : null}
      {offered ? (
        <button
          type="button"
          className="kbot-research__action"
          ref={button}
          data-testid="research-recorded-depth-check"
          aria-busy={busy}
          aria-disabled={busy}
          onClick={() => void check()}
        >
          {busy ? CHECKING_LABEL : load.status === "idle" ? CHECK_LABEL : AGAIN_LABEL}
        </button>
      ) : null}
      {load.status === "offline" || load.status === "failed" ? (
        <p className="kbot-research__error" role="alert" data-testid="research-recorded-depth-error">
          {load.status === "failed" ? `Checking failed (${load.message}). Try again.` : OFFLINE_COPY}
        </p>
      ) : null}
      {/* Mounted before its text changes, so each change is announced. */}
      <p className="kbot-research__recorded-depth-status" role="status" data-testid="research-recorded-depth-status">
        {status}
      </p>
      {/* A compared check can be carried into the depth, delay and queue study (M-04b, ADR 0717). */}
      <CarriedDepthFill key={asked} latest={depth} busy={busy} />
    </section>
  );
}
