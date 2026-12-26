import { useEffect, useId, useRef, useState, type JSX } from "react";
import { formatMarket } from "../../components/format/marketName";
import type {
  RevisionComparison as Comparison,
  RevisionComparisonColumn,
  RevisionComparisonDifference,
  RevisionComparisonRead,
} from "./client";
import "./TimedEquity.signal.css";
import "./RevisionComparison.signal.css";

/**
 * The saved revisions of this result's strategy side by side (V-09, ADR 0809;
 * KRELL-SIGNAL-20261010). The server puts a revision in a column only when
 * its run used exactly this result's market, data, window, bars, costs,
 * starting cash and engine, and its saved revision, run record, receipt and
 * costs record all check out; every other revision is listed with the
 * reason it is left out. Read only on request, and never when the view
 * already knows this result cannot be compared. Columns keep the server's
 * order (this result, then the newest run first), name when each revision
 * was saved and where it differs from this result, and can be hidden.
 * Figures are the served decimal text, every digit; nothing is ranked or
 * coloured.
 */

const LOAD_LABEL = "Compare saved revisions";
const AGAIN_LABEL = "Compare again";
const LOADING_LABEL = "Comparing saved revisions…";
const WAIT_COPY =
  "Comparing saved revisions. Each is checked against its saved revision, run record, receipt and costs record.";
const INTRO_COPY =
  "This result beside every other saved revision of its strategy that ran on exactly the same market, data, " +
  "window, bars, costs, starting cash and engine. Nothing new is run.";
const EMPTY_COPY =
  "No other saved revision of this strategy has a run on exactly these conditions yet. Run another revision " +
  "with the same data, window, costs and starting cash, then compare again.";
const BUSY_COPY = "Another comparison is still being worked out. Try again when it finishes.";
const MISSING_COPY = "Krellbot no longer has this job, so there is nothing to compare. Open another result from Jobs.";
const UNREADABLE_COPY = "The comparison came back in a form this screen cannot check, so nothing is shown. Try again.";
const OFFLINE_COPY =
  "The workstation did not answer, so nothing was compared. Check that Krellbot is still running, then try again.";
const NOTE_COPY =
  "Backtest figures: simulated fills on historical bars, not market performance. Columns follow when each run " +
  "was made, newest first after this result; runs made in the same second keep one fixed order. Nothing is " +
  "ranked. The more revisions are tried on the same bars, the likelier one looks best by chance.";

/** Why a revision has no column, in plain words, by the server's code. */
const REASONS: Record<string, string> = {
  not_a_backtest: "It is not a single backtest.",
  not_finished: "It is still running. Compare again when it finishes.",
  not_succeeded: "Its run failed or was cancelled, so it has no result.",
  confirmation_run: "It is a holdout confirmation run. Confirmation runs are never compared.",
  other_market: "It ran on another market or timeframe.",
  other_dataset: "It ran on other data.",
  other_window: "It ran over another date range or holdout.",
  other_costs: "It ran with other fees or slippage.",
  other_engine: "It ran on another version of Krellbot.",
  other_bars: "Its bars are not the bars of this result.",
  other_starting_cash: "It started with other cash.",
  revision_unverified: "Its saved revision has changed or is gone, so the run cannot be checked against it.",
  run_unverified: "Its stored run record or receipt is missing or does not check out.",
  costs_unavailable:
    "It has no readable costs record, so its starting cash cannot be checked. Runs made before costs were " +
    "recorded have none: run it again to compare it.",
  costs_unverified: "Its costs record belongs to another run or states no usable starting cash.",
  holdout_overlap: "A locked holdout covers bars it scored, so its figures stay hidden.",
  not_checked: "Not checked: a comparison checks this result and at most seven other runs, newest first.",
};

/** Why this result itself cannot be compared, where that differs from a left-out revision's words. */
const REFUSALS: Record<string, string> = {
  not_a_saved_revision: "It ran from a strategy file, not a saved revision, so there is nothing to compare it with.",
  holdout_overlap: "A locked holdout covers bars it scored, so it is not compared with other revisions.",
  holdout_locks_unreadable: "The holdout lock file cannot be read, so no revision can be compared.",
};

/** Refusals of this result that no later comparison changes: comparing again is not offered. */
const SETTLED = new Set([
  "not_a_backtest",
  "not_succeeded",
  "not_a_saved_revision",
  "confirmation_run",
  "revision_unverified",
  "run_unverified",
  "costs_unavailable",
  "costs_unverified",
  "holdout_overlap",
]);

const FIGURES: ReadonlyArray<{ label: string; value: (column: RevisionComparisonColumn) => string }> = [
  { label: "Total return (%)", value: (column) => column.total_return_pct },
  { label: "Max drawdown (%)", value: (column) => column.max_drawdown_pct },
  { label: "Time in market (%)", value: (column) => column.exposure_pct },
  { label: "Trades", value: (column) => String(column.trade_count) },
];

type Load =
  | { status: "idle" | "loading" | "busy" | "missing" | "unreadable" | "offline" }
  | { status: "refused"; reason: string }
  | { status: "ready"; comparison: Comparison }
  | { status: "failed"; message: string };

export type RevisionComparisonProps = {
  jobId: string;
  read: (jobId: string, signal?: AbortSignal) => Promise<RevisionComparisonRead>;
  /** Why this result cannot be compared, when the view already knows: shown at once, and nothing is read. */
  refusal?: string | null;
};

function reasonWords(reason: string): string {
  return REASONS[reason] ?? `Left out (${reason}).`;
}

function refusalWords(reason: string): string {
  return REFUSALS[reason] ?? reasonWords(reason);
}

/** "2026-03-02 09:00": a time to the minute, in UTC; past the calendar's range, the raw milliseconds. */
function utcMinute(ms: number): string {
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) {
    return `${ms} ms since 1970-01-01`;
  }
  const iso = date.toISOString();
  const at = iso.indexOf("T");
  return `${iso.slice(0, at)} ${iso.slice(at + 1, at + 6)}`;
}

/** "saved 2026-12-01 00:00:05 UTC", from the revision's own record. */
function savedWords(savedAt: string | null): string {
  return savedAt === null ? "saved time unknown" : `saved ${savedAt.slice(0, 10)} ${savedAt.slice(11, 19)} UTC`;
}

function shortId(revisionId: string): string {
  return revisionId.slice(0, 12);
}

function plural(count: number, one: string): string {
  return `${count} ${one}${count === 1 ? "" : "s"}`;
}

/**
 * "risk.stop.pct: 3 (this result: 10)": a field's exact JSON values, "not set" where a pack lacks it. The path
 * and each value sit in their own `<bdi>`, so text-direction characters in one cannot reorder the line.
 */
function DifferenceWords({ difference }: { difference: RevisionComparisonDifference }): JSX.Element {
  const path = <bdi>{difference.path}</bdi>;
  if (difference.value === undefined || difference.this_result === undefined) {
    return (
      <>
        {path}
        {" (values not shown)"}
      </>
    );
  }
  const shown = (text: string | null): JSX.Element => (text === null ? <>not set</> : <bdi>{text}</bdi>);
  return (
    <>
      {path}
      {": "}
      {shown(difference.value)}
      {" (this result: "}
      {shown(difference.this_result)}
      {")"}
    </>
  );
}

/** The status line for an answer: how many revisions sit side by side, and how many are left out. */
function comparedWords({ columns, left_out: leftOut, unlisted }: Comparison): string {
  const left = leftOut.length + unlisted;
  if (columns.length > 1) {
    return `${plural(columns.length, "saved revision")} side by side${left > 0 ? `, ${left} left out.` : "."}`;
  }
  // A revision left out may have run on exactly these conditions and failed a check.
  return left > 0 ? `No other saved revision can be shown beside this result: ${left} left out.` : EMPTY_COPY;
}

/** A network failure or a deadline that passed: the workstation did not answer. */
function didNotAnswer(error: unknown): boolean {
  return error instanceof TypeError || (error instanceof Error && error.message.startsWith("read timed out"));
}

export function RevisionComparison({ jobId, read, refusal = null }: RevisionComparisonProps): JSX.Element {
  // An answer belongs to the job it was asked for: another job reads idle again.
  const [state, setState] = useState<{ jobId: string; load: Load } | null>(null);
  const load: Load =
    refusal !== null ? { status: "refused", reason: refusal } : state?.jobId === jobId ? state.load : { status: "idle" };
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => new Set());
  const pending = useRef<AbortController | null>(null);
  const titleId = useId();

  // Leaving the job drops the read in flight and any late answer; a dropped
  // read offers the button again rather than waiting forever.
  useEffect(
    () => () => {
      if (pending.current !== null) {
        pending.current.abort();
        pending.current = null;
        setState((current) => (current?.load.status === "loading" ? null : current));
      }
    },
    [jobId, read],
  );

  const compare = async (): Promise<void> => {
    if (load.status === "loading") {
      return;
    }
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setState({ jobId, load: { status: "loading" } });
    let next: Load;
    try {
      const answer = await read(jobId, controller.signal);
      if (answer.status === "loaded") {
        next = answer.comparison.job_id === jobId ? { status: "ready", comparison: answer.comparison } : { status: "unreadable" };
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
    // A later request or another job: this answer is stale and is not shown.
    if (pending.current !== controller || controller.signal.aborted) {
      return;
    }
    pending.current = null;
    setState({ jobId, load: next });
  };

  const toggle = (revisionId: string): void => {
    setHidden((current) => {
      const next = new Set(current);
      if (!next.delete(revisionId)) {
        next.add(revisionId);
      }
      return next;
    });
  };

  const busy = load.status === "loading";
  // Asking again is offered only where another answer is possible.
  const offered = load.status === "missing" ? false : load.status !== "refused" || !SETTLED.has(load.reason);
  const comparison = load.status === "ready" ? load.comparison : null;
  const status =
    load.status === "loading"
      ? WAIT_COPY
      : comparison !== null
        ? comparedWords(comparison)
        : load.status === "refused"
          ? `This result cannot be compared. ${refusalWords(load.reason)}`
          : load.status === "busy"
            ? BUSY_COPY
            : load.status === "missing"
              ? MISSING_COPY
              : load.status === "unreadable"
                ? UNREADABLE_COPY
                : "";
  return (
    <section
      className="kbot-research__equity-curve kbot-revision-comparison"
      data-testid="research-revision-comparison"
      aria-labelledby={titleId}
    >
      <div className="kbot-research__equity-curve-head">
        <h2 className="kbot-research__equity-curve-title" id={titleId}>
          Saved revisions side by side
        </h2>
        <p className="kbot-research__equity-curve-source">Backtest: not market performance · times in UTC</p>
      </div>
      {comparison !== null ? (
        <ComparisonTable comparison={comparison} hidden={hidden} onToggle={toggle} />
      ) : (
        <p className="kbot-timed-equity__note">{INTRO_COPY}</p>
      )}
      {offered ? (
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-revision-comparison-load"
          aria-busy={busy}
          aria-disabled={busy}
          onClick={() => void compare()}
        >
          {busy ? LOADING_LABEL : load.status === "idle" ? LOAD_LABEL : AGAIN_LABEL}
        </button>
      ) : null}
      {load.status === "offline" || load.status === "failed" ? (
        <p className="kbot-research__error" role="alert" data-testid="research-revision-comparison-error">
          {load.status === "failed" ? `Comparing failed (${load.message}). Try again.` : OFFLINE_COPY}
        </p>
      ) : null}
      {/* Mounted before its text changes, so each change is announced. */}
      <p className="kbot-timed-equity__note" role="status" data-testid="research-revision-comparison-status">
        {status}
      </p>
    </section>
  );
}

/** Where a column's saved revision differs from this result's: the fields served, then a count of the rest. */
function Differences({ column }: { column: RevisionComparisonColumn }): JSX.Element {
  const { differences, differences_unlisted: more } = column;
  if (differences.length === 0) {
    return <>{more === 0 ? "No difference in strategy fields" : `${plural(more, "field")}, not listed`}</>;
  }
  return (
    <ul className="kbot-revision-comparison__differences">
      {differences.map((difference, index) => (
        <li key={index}>
          <DifferenceWords difference={difference} />
        </li>
      ))}
      {more > 0 ? <li>{`and ${plural(more, "more field")}`}</li> : null}
    </ul>
  );
}

type ComparisonTableProps = {
  comparison: Comparison;
  hidden: ReadonlySet<string>;
  onToggle: (revisionId: string) => void;
};

function ComparisonTable({ comparison, hidden, onToggle }: ComparisonTableProps): JSX.Element {
  const { conditions, columns, left_out: leftOut, unlisted } = comparison;
  const shown = columns.filter((column, index) => index === 0 || !hidden.has(column.revision_id));
  const asked =
    conditions.from_ms === null && conditions.to_ms === null
      ? "The whole dataset"
      : `${conditions.from_ms === null ? "Start of data" : utcMinute(conditions.from_ms)} to ${
          conditions.to_ms === null ? "end of data" : utcMinute(conditions.to_ms)
        }`;
  const holdout =
    conditions.holdout_from_ms === null || conditions.holdout_to_ms === null
      ? "None declared"
      : `${utcMinute(conditions.holdout_from_ms)} to ${utcMinute(conditions.holdout_to_ms)}`;
  return (
    <>
      <p className="kbot-timed-equity__note">{NOTE_COPY}</p>
      <dl className="kbot-timed-equity__readout" data-testid="research-revision-comparison-conditions">
        <div>
          <dt>Market</dt>
          <dd>{`${formatMarket({ venue: conditions.venue, pair: conditions.pair })} · ${conditions.tf}`}</dd>
        </div>
        <div>
          <dt>Bars</dt>
          <dd>
            {`${plural(conditions.bar_count, "bar")}, ${utcMinute(conditions.first_bar_ms)} to ${utcMinute(conditions.last_bar_ms)}`}
          </dd>
        </div>
        <div>
          <dt>Window asked for</dt>
          <dd>{asked}</dd>
        </div>
        <div>
          <dt>Holdout</dt>
          <dd>{holdout}</dd>
        </div>
        <div>
          <dt>Starting cash</dt>
          <dd>{conditions.starting_cash}</dd>
        </div>
        <div>
          <dt>Costs</dt>
          <dd>{`Fee ${conditions.fee_bps} bps · slippage ${conditions.slippage_bps} bps × ${conditions.slippage_mult}`}</dd>
        </div>
        <div>
          <dt>Engine</dt>
          <dd>{conditions.engine_version}</dd>
        </div>
        <div>
          <dt>Data SHA-256</dt>
          <dd>{conditions.data_manifest_sha256}</dd>
        </div>
      </dl>
      {columns.length > 1 ? (
        <>
          <fieldset className="kbot-revision-comparison__columns">
            <legend>Columns shown (this result always shows)</legend>
            {columns.slice(1).map((column) => (
              <label key={column.revision_id} className="kbot-revision-comparison__choice">
                <input
                  type="checkbox"
                  checked={!hidden.has(column.revision_id)}
                  onChange={() => onToggle(column.revision_id)}
                />
                <span>{`Revision ${shortId(column.revision_id)}, ${savedWords(column.saved_at)}`}</span>
              </label>
            ))}
          </fieldset>
          <div className="kbot-timed-equity__table-frame">
            <div
              className="kbot-research__per-year-scroll kbot-timed-equity__table-scroll"
              tabIndex={0}
              role="region"
              aria-label="Revision comparison table, scrolls sideways"
              data-testid="research-revision-comparison-scroll"
            >
              <table className="kbot-research__per-year-table" data-testid="research-revision-comparison-table">
                <caption className="kbot-revision-comparison__caption">
                  {`${plural(shown.length, "revision")} shown of ${columns.length}`}
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Figure</th>
                    {shown.map((column, index) => (
                      // The spaces keep the parts apart for a screen reader; each part shows on its own line.
                      <th scope="col" key={column.revision_id}>
                        <span>{index === 0 ? "This result" : "Revision"}</span>{" "}
                        <span className="kbot-revision-comparison__id">{shortId(column.revision_id)}</span>{" "}
                        <span className="kbot-revision-comparison__saved">{savedWords(column.saved_at)}</span>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr className="kbot-revision-comparison__difference-row">
                    <th scope="row">Differs from this result in</th>
                    {shown.map((column, index) => (
                      <td key={column.revision_id}>{index === 0 ? "—" : <Differences column={column} />}</td>
                    ))}
                  </tr>
                  {FIGURES.map((figure) => (
                    <tr key={figure.label}>
                      <th scope="row">{figure.label}</th>
                      {shown.map((column) => (
                        <td key={column.revision_id}>{figure.value(column)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          <details className="kbot-research__disclosure">
            <summary>Run identities</summary>
            {shown.map((column, index) => (
              <dl className="kbot-timed-equity__readout kbot-revision-comparison__identity" key={column.revision_id}>
                <div>
                  <dt>{index === 0 ? "This result's revision" : "Revision"}</dt>
                  <dd>{column.revision_id}</dd>
                </div>
                <div>
                  <dt>Job</dt>
                  <dd>{column.job_id}</dd>
                </div>
                <div>
                  <dt>Run id</dt>
                  <dd>{column.run_id}</dd>
                </div>
                <div>
                  <dt>Receipt SHA-256</dt>
                  <dd>{column.receipt_canonical_sha256}</dd>
                </div>
              </dl>
            ))}
          </details>
        </>
      ) : null}
      {leftOut.length > 0 || unlisted > 0 ? (
        <section className="kbot-revision-comparison__left-out" aria-label="Saved revisions left out">
          <h3 className="kbot-timed-equity__title">Left out</h3>
          <ul data-testid="research-revision-comparison-left-out">
            {leftOut.map((entry) => (
              <li key={entry.revision_id}>
                <span className="kbot-revision-comparison__id">Revision {shortId(entry.revision_id)}</span>{" "}
                {reasonWords(entry.reason)}
              </li>
            ))}
          </ul>
          {unlisted > 0 ? (
            <p className="kbot-timed-equity__note">{`${plural(unlisted, "more saved revision")} left out, not listed.`}</p>
          ) : null}
        </section>
      ) : null}
    </>
  );
}
