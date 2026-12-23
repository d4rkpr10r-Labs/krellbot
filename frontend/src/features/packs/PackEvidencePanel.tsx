import { SpotContract } from "../paper/PaperContract";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type JSX,
  type ReactNode,
} from "react";
import {
  formatPercent,
  formatQuantity,
  roundHalfEven,
} from "../../components/format/decimalFormat";
import { plainTime, plainTimeFromSeconds, type PlainTime } from "../../components/format/timeFormat";
import { summarizeJobsKind } from "../../shell/jobsKindLabel";
import { researchCoverageLine } from "../research/client";
import {
  PackLibraryHttpError,
  type PackEvidenceCosts,
  type PackEvidenceForwardPaper,
  type PackEvidenceHistorical,
  type PackEvidenceHistoricalRun,
  type PackEvidenceLive,
  type PackEvidenceNumber,
  type PackEvidencePaperRun,
  type PackEvidencePublished,
  type PackEvidenceRecord,
  type PackEvidenceRefusal,
} from "./client";
import "./PackEvidencePanel.signal.css";

export type PackEvidencePanelProps = {
  packId: string;
  /** Reads ``GET /api/v1/packs/{pack_id}/evidence``; called only when the person asks. */
  loadEvidence: (packId: string) => Promise<PackEvidenceRecord>;
  /**
   * Changes when the library is refreshed. The panel then drops what it
   * showed (and any answer still on its way) and offers Show evidence again,
   * so a record read before the refresh never stays on screen as current.
   */
  refreshToken?: number;
};

/** Sets the element keyboard focus moves to once a read starts, ends or fails. */
type FocusTarget = (element: HTMLElement | null) => void;

type EvidenceLoad =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "loaded"; record: PackEvidenceRecord }
  | { status: "failed"; message: string };

// Paper results are tied to the pack id, not the bytes, so this says "this pack".
const BASIS =
  "Results recorded on this machine for this pack. Backtests and paper fills are simulated, never market performance.";
const UNAVAILABLE = "unavailable";
const NOT_VERIFIABLE_PREFIX = "not verifiable: ";
const NOT_INSTALLED = "not verifiable: pack bytes not installed";
const SHORT_DIGEST = 12;

/** Plain words for each refusal code the engine names (application/pack_evidence.py). */
const REFUSAL_WORDS: Readonly<Record<string, string>> = {
  pack_sha256_mismatch: "This evidence names other pack bytes than the pack on this machine.",
  kinds_mixed: "Historical, forward-paper and live results are never merged.",
  unknown_kind: "An evidence kind is historical, forward paper or live.",
  run_unverified: "This run's record does not name its stored receipt.",
  evidence_digest_mismatch: "This evidence no longer matches its own digest.",
  holdout_reveal_unrecorded: "This confirmation run's reveal of the locked holdout is not on record.",
  holdout_reveal_not_in_lock: "This confirmation run's reveal is not in the holdout lock file.",
  holdout_locks_unreadable:
    "The holdout lock file cannot be read, so this confirmation run cannot be checked.",
  confirmation_window_beyond_holdout:
    "This confirmation run scored bars outside the locked holdout, so its metrics are neither in-sample nor out-of-sample.",
  // Research batch member outcomes (application/research_batch.py): a trial, never a result.
  job_failed: "This run failed, so it has no result.",
  cancelled: "This run was cancelled before it finished, so it has no result.",
};
const REFUSED_FALLBACK = "This run was refused, so it is not shown as a result.";

const VALIDATION_WORDS: Readonly<Record<string, string>> = {
  out_of_sample_recorded: "Out-of-sample run recorded",
  in_sample_only: "In-sample only",
  no_results: "No results recorded",
};

/** Plain messages for a failed read: never the body, the status code or the exception text. */
function failureMessage(err: unknown): string {
  if (err instanceof PackLibraryHttpError) {
    if (err.status === 400) {
      return "Krellbot can't read evidence for this pack id.";
    }
    if (err.status === 401 || err.status === 403) {
      // The session gate refused the read (the route only sends 403). The words other
      // session-gated reads use (KeysOnboardingPanel): a recover control is not always shown.
      return "Unable to read this pack's evidence. Check the local session and try again.";
    }
    if (err.status === 404) {
      return "This pack isn't on this machine any more. Refresh the pack library.";
    }
    if (err.status === 500) {
      return "Krellbot could not read this pack's evidence. Try again.";
    }
  }
  return "Evidence is unavailable right now. Try again.";
}

function countWords(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

function sentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/** A number as the record sent it, through the shared decimal format (never rounded here). */
function asSent(value: PackEvidenceNumber | null): string {
  return value === null ? UNAVAILABLE : (formatQuantity(String(value)) ?? UNAVAILABLE);
}

function percentText(value: number | string | null): string {
  return value === null ? UNAVAILABLE : (formatPercent(value) ?? UNAVAILABLE);
}

function ratioText(value: string | null): string {
  return value === null ? UNAVAILABLE : (roundHalfEven(value, 2) ?? UNAVAILABLE);
}

/** The exact wire value for a `title`, when the screen shows it rounded. */
function exactWhenRounded(exact: number | string | null, shown: string): string | undefined {
  if (exact === null || shown === UNAVAILABLE) {
    return undefined;
  }
  const text = String(exact);
  return shown === text || shown === `${text}%` ? undefined : text;
}

function unverifiableWords(verification: string): string {
  if (verification === NOT_INSTALLED) {
    return "Pack bytes not installed; evidence cannot be verified";
  }
  if (verification.startsWith(NOT_VERIFIABLE_PREFIX)) {
    return `Evidence cannot be verified: ${sentence(verification.slice(NOT_VERIFIABLE_PREFIX.length))}`;
  }
  return "Evidence cannot be verified.";
}

function packClaimWords(status: string | null): string {
  if (status === "matches") {
    return "Matches the installed pack bytes";
  }
  if (status === "refused") {
    return "Does not match the installed pack bytes";
  }
  if (status !== null && status.startsWith(NOT_VERIFIABLE_PREFIX)) {
    return `Not checked: ${status.slice(NOT_VERIFIABLE_PREFIX.length)}`;
  }
  return "Not checked";
}

function trialsWords(trials: PackEvidenceHistorical["trials"]): string {
  if (trials.runs_recorded === null || trials.distinct_pack_sha256 === null) {
    return "Trials: unavailable";
  }
  return `Trials: ${countWords(trials.runs_recorded, "run", "runs")} recorded, ${countWords(
    trials.distinct_pack_sha256,
    "pack variant",
    "pack variants",
  )} tried`;
}

function costsWords(costs: PackEvidenceCosts): string {
  const fee =
    costs.fee_bps === null
      ? "Fee unavailable"
      : `Fee ${asSent(costs.fee_bps)} bps${costs.fee_model !== null ? `, ${costs.fee_model}` : ""}`;
  const slippage =
    costs.slippage_bps === null
      ? "Slippage unavailable"
      : `Slippage ${asSent(costs.slippage_bps)} bps${
          costs.slippage_mult !== null ? `, multiplier ${asSent(costs.slippage_mult)}` : ""
        }`;
  return `${fee} · ${slippage}`;
}

function marketWords(parts: Array<string | null>): string {
  const known = parts.filter((part): part is string => part !== null);
  return known.length > 0 ? known.join(" · ") : "Market unavailable";
}

function Digest({ value }: { value: string }): JSX.Element {
  const shown = value.length > SHORT_DIGEST ? `${value.slice(0, SHORT_DIGEST)}…` : value;
  return (
    <code className="kbot-pack-evidence__digest" title={value}>
      {shown}
    </code>
  );
}

function Stamp({ time }: { time: PlainTime }): JSX.Element {
  return (
    <time dateTime={time.iso ?? undefined} title={time.iso ?? undefined}>
      {time.text}
    </time>
  );
}

/** "<from> to <to>" in local time, or "unavailable" unless both stamps are usable. */
function TimeRange({ from, to }: { from: PlainTime; to: PlainTime }): JSX.Element {
  if (from.iso === null || to.iso === null) {
    return <>{UNAVAILABLE}</>;
  }
  return (
    <>
      <Stamp time={from} /> to <Stamp time={to} />
    </>
  );
}

function Fact({
  term,
  testId,
  children,
}: {
  term: string;
  testId: string;
  children: ReactNode;
}): JSX.Element {
  return (
    <div className="kbot-pack-evidence__fact">
      <dt className="kbot-pack-evidence__term">{term}</dt>
      <dd className="kbot-pack-evidence__value" data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

function Metric({
  term,
  testId,
  shown,
  exact,
}: {
  term: string;
  testId: string;
  shown: string;
  exact: number | string | null;
}): JSX.Element {
  return (
    <div className="kbot-pack-evidence__metric" data-metric="">
      <dt className="kbot-pack-evidence__term">{term}</dt>
      <dd
        className="kbot-pack-evidence__value kbot-pack-evidence__number"
        data-testid={testId}
        title={exactWhenRounded(exact, shown)}
      >
        {shown}
      </dd>
    </div>
  );
}

function HistoricalRun({ run }: { run: PackEvidenceHistoricalRun }): JSX.Element {
  const block = run.sample === "in_sample" ? run.in_sample : run.out_of_sample;
  const metrics = block?.metrics ?? null;
  const risk = block?.risk ?? null;
  const reveal = run.sample === "out_of_sample" ? (block?.holdout_reveal ?? null) : null;
  const totalReturn = percentText(metrics?.total_return_pct ?? null);
  const drawdown = percentText(metrics?.max_drawdown_pct ?? null);
  const exposure = percentText(metrics?.exposure_pct ?? null);
  const sharpe = ratioText(risk?.sharpe ?? null);
  const winRate = percentText(risk?.win_rate_pct ?? null);
  return (
    <li className="kbot-pack-evidence__run" data-testid="pack-evidence-run" data-sample={run.sample}>
      <p className="kbot-pack-evidence__run-kind" data-testid="pack-evidence-run-kind">
        Historical · Simulated · {run.sample === "in_sample" ? "In-sample" : "Out-of-sample"}
      </p>
      <p className="kbot-pack-evidence__market" data-testid="pack-evidence-run-market">
        {marketWords([run.market.venue, run.market.pair, run.market.tf])}
      </p>
      {run.market.venue && run.market.pair && run.market.tf && (
        <details>
          <summary>Current paper assumptions for this market</summary>
          <SpotContract venue={run.market.venue} pair={run.market.pair} timeframe={run.market.tf} />
        </details>
      )}
      <dl className="kbot-pack-evidence__metrics">
        <Metric term="Simulated return" testId="pack-evidence-run-return" shown={totalReturn} exact={metrics?.total_return_pct ?? null} />
        <Metric term="Simulated max drawdown" testId="pack-evidence-run-drawdown" shown={drawdown} exact={metrics?.max_drawdown_pct ?? null} />
        <Metric
          term="Simulated trades"
          testId="pack-evidence-run-trades"
          shown={metrics?.trade_count != null ? String(metrics.trade_count) : UNAVAILABLE}
          exact={null}
        />
        <Metric term="Simulated exposure" testId="pack-evidence-run-exposure" shown={exposure} exact={metrics?.exposure_pct ?? null} />
        <Metric term="Simulated Sharpe" testId="pack-evidence-run-sharpe" shown={sharpe} exact={risk?.sharpe ?? null} />
        <Metric term="Simulated win rate" testId="pack-evidence-run-win-rate" shown={winRate} exact={risk?.win_rate_pct ?? null} />
      </dl>
      <dl className="kbot-pack-evidence__facts">
        <Fact term="Scored bars" testId="pack-evidence-run-window">
          <TimeRange from={plainTime(run.scored_from_ms)} to={plainTime(run.scored_to_ms)} />
        </Fact>
        <Fact term="Coverage" testId="pack-evidence-run-coverage">
          {run.coverage === null ? UNAVAILABLE : researchCoverageLine(run.coverage)}
        </Fact>
        <Fact term="Fees and slippage" testId="pack-evidence-run-costs">
          {costsWords(run.costs)}
        </Fact>
        {reveal !== null ? (
          <Fact term="Locked holdout" testId="pack-evidence-run-holdout">
            {reveal.words ?? "Reveal not described."} Holdout{" "}
            <TimeRange from={plainTime(reveal.holdout_from_ms)} to={plainTime(reveal.holdout_to_ms)} />
          </Fact>
        ) : null}
        <Fact term="Run" testId="pack-evidence-run-id">
          <Digest value={run.run_id} /> · receipt <Digest value={run.receipt_canonical_sha256} />
          {run.engine_version !== null ? ` · engine ${run.engine_version}` : ""}
        </Fact>
      </dl>
    </li>
  );
}

/**
 * One historical entry's identity, as the engine dedupes it: run id,
 * receipt digest and sample. Two runs can share a run id and sample (starting
 * cash is not a run-id input) and still be different results.
 */
function runKey(run: PackEvidenceHistoricalRun): string {
  return `${run.sample}-${run.run_id}-${run.receipt_canonical_sha256}`;
}

function RefusedRun({ refusal }: { refusal: PackEvidenceRefusal }): JSX.Element {
  return (
    <li className="kbot-pack-evidence__refused" data-testid="pack-evidence-refused-run">
      {refusal.run_id !== null ? <Digest value={refusal.run_id} /> : <span>Run id not recorded.</span>}{" "}
      {REFUSAL_WORDS[refusal.code] ?? REFUSED_FALLBACK}
    </li>
  );
}

function LinkedResearch({ historical }: { historical: PackEvidenceHistorical }): JSX.Element | null {
  const jobs = historical.linked_jobs;
  if (!jobs) return null;
  return (
    <div className="kbot-pack-evidence__group" data-testid="pack-evidence-linked-jobs">
      <h4 className="kbot-pack-evidence__subheading">Related research ({jobs.length})</h4>
      <p className="kbot-pack-evidence__note">
        These jobs include strategy variants and shared capital. Their results stay separate from pack validation.
      </p>
      {jobs.map((job) => (
        <details key={job.job_id}>
          <summary>{summarizeJobsKind(job.kind).label} · {job.state} · {countWords(job.runs.length, "run", "runs")}</summary>
          <p className="kbot-pack-evidence__line">Job <code>{job.job_id}</code></p>
          <ol>
            {job.runs.map((run, index) => (
              <li key={index}>
                <Digest value={run.run_id} /> · {run.state} · {run.matches_pack ? "same pack bytes" : "other variant"}
              </li>
            ))}
          </ol>
        </details>
      ))}
      {historical.unverifiable_jobs !== 0 ? (
        <p className="kbot-pack-evidence__note">
          Jobs on this machine with unverifiable links · {historical.unverifiable_jobs ?? UNAVAILABLE}
        </p>
      ) : null}
    </div>
  );
}

function HistoricalSection({
  historical,
  methodology,
}: {
  historical: PackEvidenceHistorical;
  methodology: string | null;
}): JSX.Element {
  const inSample = historical.runs.filter((run) => run.sample === "in_sample");
  const outOfSample = historical.runs.filter((run) => run.sample === "out_of_sample");
  return (
    <div className="kbot-pack-evidence__section" data-testid="pack-evidence-historical">
      <h3 className="kbot-pack-evidence__heading">Historical</h3>
      <p className="kbot-pack-evidence__label" data-testid="pack-evidence-kind-label">
        {historical.label ?? "Simulated backtests. Not market performance."}
      </p>
      <p className="kbot-pack-evidence__line" data-testid="pack-evidence-trials">
        {trialsWords(historical.trials)}
      </p>
      <div className="kbot-pack-evidence__group" data-testid="pack-evidence-in-sample">
        <h4 className="kbot-pack-evidence__subheading">In-sample ({inSample.length})</h4>
        {inSample.length > 0 ? (
          <ul className="kbot-pack-evidence__runs">
            {inSample.map((run) => (
              <HistoricalRun key={runKey(run)} run={run} />
            ))}
          </ul>
        ) : (
          <p className="kbot-pack-evidence__note">No in-sample run of these pack bytes is recorded.</p>
        )}
      </div>
      <div className="kbot-pack-evidence__group" data-testid="pack-evidence-out-of-sample">
        <h4 className="kbot-pack-evidence__subheading">Out-of-sample ({outOfSample.length})</h4>
        {outOfSample.length > 0 ? (
          <ul className="kbot-pack-evidence__runs">
            {outOfSample.map((run) => (
              <HistoricalRun key={runKey(run)} run={run} />
            ))}
          </ul>
        ) : (
          <p className="kbot-pack-evidence__note" data-testid="pack-evidence-out-of-sample-reason">
            {historical.out_of_sample_reason ?? "No out-of-sample run of these pack bytes is recorded."}
          </p>
        )}
      </div>
      <LinkedResearch historical={historical} />
      {historical.refused.length > 0 ? (
        <div className="kbot-pack-evidence__group" data-testid="pack-evidence-refused">
          <h4 className="kbot-pack-evidence__subheading">Refused ({historical.refused.length})</h4>
          <p className="kbot-pack-evidence__note">Refused runs count as trials, never as results.</p>
          <ul className="kbot-pack-evidence__runs">
            {historical.refused.map((refusal, index) => (
              <RefusedRun key={`${refusal.run_id ?? "none"}-${refusal.code}-${index}`} refusal={refusal} />
            ))}
          </ul>
        </div>
      ) : null}
      {methodology !== null ? <p className="kbot-pack-evidence__note">{methodology}</p> : null}
    </div>
  );
}

function paperTicks(run: PackEvidencePaperRun): JSX.Element {
  if (run.tick_count === null) {
    return <>{UNAVAILABLE}</>;
  }
  const from = plainTimeFromSeconds(run.first_tick_ts);
  const to = plainTimeFromSeconds(run.last_tick_ts);
  return (
    <>
      {countWords(run.tick_count, "paper tick", "paper ticks")}
      {from.iso !== null && to.iso !== null ? (
        <>
          , <TimeRange from={from} to={to} />
        </>
      ) : null}
    </>
  );
}

function paperFills(run: PackEvidencePaperRun): string {
  if (run.joined_fill_count === null) {
    return UNAVAILABLE;
  }
  const entries =
    run.entry_fill_count === null ? `entries ${UNAVAILABLE}` : countWords(run.entry_fill_count, "entry", "entries");
  const stops =
    run.stop_fill_count === null ? `stops ${UNAVAILABLE}` : countWords(run.stop_fill_count, "stop", "stops");
  return `${countWords(run.joined_fill_count, "fill", "fills")} joined: ${entries}, ${stops}`;
}

function PaperFigures({ ledger }: Pick<PackEvidencePaperRun, "ledger">): JSX.Element | null {
  if (ledger === undefined) return null;
  if (!ledger) return <Fact term="Ownership ledger" testId="paper-figures">{UNAVAILABLE}</Fact>;
  const amount = (value: string | null, unit = ledger.quote) =>
    value && /^-?\d+(?:\.\d+)?$/.test(value) && unit
      ? [value.replace(/(\.\d*?[1-9])0+$|\.0+$/, "$1"), unit].join(" ")
      : UNAVAILABLE;
  return (
    <>
      <Fact term="Ownership ledger" testId="paper-figures">
        Paper activity for this pack ID and market across all revisions.{" "}
        {ledger.status ?? UNAVAILABLE} · Checks {ledger.checks ?? UNAVAILABLE}
      </Fact>
      <Fact term="Bought / sold / held" testId="paper-quantities">
        {amount(ledger.bought_qty, ledger.base)} / {amount(ledger.sold_qty, ledger.base)} / {amount(ledger.owned_qty, ledger.base)}
      </Fact>
      <Fact term="Average buy / sell" testId="paper-prices">
        {amount(ledger.average_buy)} / {amount(ledger.average_sell)}
      </Fact>
      <Fact term="Last paper fill on pair" testId="paper-mark">
        {ledger.mark_source === "last_paper_fill" ? amount(ledger.mark_price) : UNAVAILABLE}
      </Fact>
      <Fact term="Realized / unrealized P&L before fees" testId="paper-gross-pnl">
        {amount(ledger.realized_pnl)} / {amount(ledger.unrealized_pnl)}
      </Fact>
      <Fact term="Fees" testId="paper-fees">{amount(ledger.fees)} · {ledger.fee_source ?? UNAVAILABLE}</Fact>
      <Fact term="Net paper P&L" testId="paper-net-pnl">
        {ledger.checks === "matches"
          ? (ledger.status === "complete" ? amount(ledger.net_pnl) : UNAVAILABLE)
          : "Net unavailable until quantities reconcile"}
      </Fact>
    </>
  );
}

function PaperRun({ run }: { run: PackEvidencePaperRun }): JSX.Element {
  return (
    <li className="kbot-pack-evidence__run" data-testid="pack-evidence-paper-run">
      <p className="kbot-pack-evidence__run-kind" data-testid="pack-evidence-run-kind">
        Forward paper · Simulated fills
      </p>
      <p className="kbot-pack-evidence__market" data-testid="pack-evidence-run-market">
        {marketWords([run.venue, run.pair])}
      </p>
      <dl className="kbot-pack-evidence__facts">
        <Fact term="Ticks" testId="pack-evidence-paper-ticks">
          {paperTicks(run)}
        </Fact>
        <Fact term="Fills" testId="pack-evidence-paper-fills">
          {paperFills(run)}
        </Fact>
        <PaperFigures ledger={run.ledger} />
        <Fact term="Fees and slippage" testId="pack-evidence-run-costs">
          {costsWords(run.costs)}
        </Fact>
      </dl>
    </li>
  );
}

function ForwardPaperSection({
  paper,
  methodology,
}: {
  paper: PackEvidenceForwardPaper;
  methodology: string | null;
}): JSX.Element {
  return (
    <div className="kbot-pack-evidence__section" data-testid="pack-evidence-forward-paper">
      <h3 className="kbot-pack-evidence__heading">Forward paper</h3>
      <p className="kbot-pack-evidence__label" data-testid="pack-evidence-kind-label">
        {paper.label ?? "Simulated paper fills. Not live trading and not market performance."}
      </p>
      {paper.binding_note !== null ? <p className="kbot-pack-evidence__note">{paper.binding_note}</p> : null}
      {paper.runs === null ? (
        <p className="kbot-pack-evidence__line" data-testid="pack-evidence-forward-paper-reason">
          {paper.reason ?? "No paper results of this pack are recorded."}
        </p>
      ) : (
        <ul className="kbot-pack-evidence__runs">
          {paper.runs.map((run, index) => (
            <PaperRun key={`${run.venue ?? ""}-${run.pair ?? ""}-${index}`} run={run} />
          ))}
        </ul>
      )}
      {methodology !== null ? <p className="kbot-pack-evidence__note">{methodology}</p> : null}
    </div>
  );
}

function LiveSection({ live }: { live: PackEvidenceLive }): JSX.Element {
  return (
    <div className="kbot-pack-evidence__section" data-testid="pack-evidence-live">
      <h3 className="kbot-pack-evidence__heading">Live</h3>
      <p className="kbot-pack-evidence__line" data-testid="pack-evidence-live-reason">
        {live.result_count === 0
          ? (live.reason ?? "No live results are recorded.")
          : "Live results are kept apart and are not shown here."}
      </p>
    </div>
  );
}

function PublishedClaim({ published }: { published: PackEvidencePublished }): JSX.Element {
  return (
    <div className="kbot-pack-evidence__section" data-testid="pack-evidence-published">
      <h3 className="kbot-pack-evidence__heading">Catalogue claim</h3>
      <dl className="kbot-pack-evidence__facts">
        <div className="kbot-pack-evidence__fact" data-testid="pack-evidence-published-pack">
          <dt className="kbot-pack-evidence__term">Pack bytes</dt>
          <dd className="kbot-pack-evidence__value">
            <Digest value={published.pack_sha256} />{" "}
            <span data-testid="pack-evidence-published-pack-status">
              {packClaimWords(published.pack_sha256_status)}
            </span>
          </dd>
        </div>
        {published.evidence_sha256 !== null ? (
          <div className="kbot-pack-evidence__fact" data-testid="pack-evidence-published-evidence">
            <dt className="kbot-pack-evidence__term">Evidence digest</dt>
            <dd className="kbot-pack-evidence__value">
              <Digest value={published.evidence_sha256} />{" "}
              <span data-testid="pack-evidence-published-evidence-status">
                {published.evidence_sha256_status ?? "published, not checked"}
              </span>
            </dd>
          </div>
        ) : null}
      </dl>
    </div>
  );
}

function Validation({
  record,
  focusTarget,
}: {
  record: PackEvidenceRecord;
  /** Set when this heading opens the loaded record, so focus lands on it. */
  focusTarget?: FocusTarget;
}): JSX.Element {
  const headline = VALIDATION_WORDS[record.validation.status];
  return (
    <div className="kbot-pack-evidence__section" data-testid="pack-evidence-validation">
      <h3
        className="kbot-pack-evidence__heading"
        ref={focusTarget}
        tabIndex={focusTarget !== undefined ? -1 : undefined}
      >
        Validation
      </h3>
      {headline !== undefined ? (
        <p className="kbot-pack-evidence__status" data-testid="pack-evidence-validation-status">
          {headline}
        </p>
      ) : null}
      {record.validation.message !== null ? (
        <p className="kbot-pack-evidence__line">{record.validation.message}</p>
      ) : null}
      {record.pack_sha256 !== null ? (
        <p className="kbot-pack-evidence__note" data-testid="pack-evidence-binding">
          Checked against the installed pack bytes <Digest value={record.pack_sha256} />
        </p>
      ) : null}
    </div>
  );
}

function Limits({ lines }: { lines: string[] }): JSX.Element {
  return (
    <div className="kbot-pack-evidence__section" data-testid="pack-evidence-limits">
      <h3 className="kbot-pack-evidence__heading">Limits</h3>
      <ul className="kbot-pack-evidence__limits">
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}

function EvidenceRecord({
  record,
  focusTarget,
}: {
  record: PackEvidenceRecord;
  /** The record's first line or heading takes focus when it loads. */
  focusTarget: FocusTarget;
}): JSX.Element {
  if (record.results === null) {
    return (
      <>
        <p
          className="kbot-pack-evidence__callout"
          data-testid="pack-evidence-unverifiable"
          ref={focusTarget}
          tabIndex={-1}
        >
          {unverifiableWords(record.verification)}
        </p>
        {record.published !== null ? <PublishedClaim published={record.published} /> : null}
      </>
    );
  }
  const { historical, forward_paper: paper, live } = record.results;
  const noEvidence =
    historical.runs.length === 0 &&
    !historical.linked_jobs?.length && !historical.unverifiable_jobs &&
    historical.refused.length === 0 &&
    paper.runs === null &&
    live.result_count === 0 &&
    (record.published?.evidence_sha256 ?? null) === null;
  if (noEvidence) {
    const trials = historical.trials.runs_recorded;
    return (
      <>
        <p
          className="kbot-pack-evidence__empty"
          data-testid="pack-evidence-empty"
          ref={focusTarget}
          tabIndex={-1}
        >
          No evidence published
        </p>
        {trials !== null && trials > 0 ? (
          <p className="kbot-pack-evidence__line" data-testid="pack-evidence-trials">
            {trialsWords(historical.trials)}
          </p>
        ) : null}
        <Validation record={record} />
        {record.published !== null ? <PublishedClaim published={record.published} /> : null}
      </>
    );
  }
  return (
    <>
      <Validation record={record} focusTarget={focusTarget} />
      {record.published !== null ? <PublishedClaim published={record.published} /> : null}
      <HistoricalSection historical={historical} methodology={record.methodology.historical} />
      <ForwardPaperSection paper={paper} methodology={record.methodology.forward_paper} />
      <LiveSection live={live} />
      {record.known_failure_modes.length > 0 ? <Limits lines={record.known_failure_modes} /> : null}
    </>
  );
}

/**
 * A pack's evidence record (M29.11) on its Packs row: each result labelled
 * by kind (historical, forward paper, live), in-sample apart from
 * out-of-sample, with coverage, trial count and the fees and slippage each
 * result assumed. Nothing is read until the person asks. Historical numbers
 * are simulated backtests and paper numbers simulated fills; neither is
 * market performance. Contract: KRELL-SIGNAL-20261010.
 */
export function PackEvidencePanel({
  packId,
  loadEvidence,
  refreshToken = 0,
}: PackEvidencePanelProps): JSX.Element {
  const [load, setLoad] = useState<EvidenceLoad>({ status: "idle" });
  const requestSeq = useRef(0);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const focusElement = useRef<HTMLElement | null>(null);
  const focusTarget = useCallback<FocusTarget>((element) => {
    focusElement.current = element;
  }, []);
  const seenToken = useRef(refreshToken);

  useEffect(() => {
    return () => {
      // A late answer after unmount is dropped.
      requestSeq.current += 1;
    };
  }, []);

  useEffect(() => {
    if (seenToken.current === refreshToken) {
      return;
    }
    seenToken.current = refreshToken;
    // The library was refreshed: drop the record shown and any answer still on its way.
    requestSeq.current += 1;
    setLoad({ status: "idle" });
  }, [refreshToken]);

  // The button that started a read unmounts, so keep keyboard focus in the panel:
  // on the loading line, then the record's first heading or line, or Try again.
  // Only when focus is still here (or was dropped to the page), never stolen back.
  // Focus never lands on a live region, so nothing is announced twice: the loading
  // line is not one (focus announces it), and the error stays an alert while focus
  // goes to Try again. preventScroll: the target replaces the control that started
  // the read, and a person who scrolled away during the read is never pulled back.
  useLayoutEffect(() => {
    const target = focusElement.current;
    if (load.status === "idle" || target === null) {
      return;
    }
    const active = document.activeElement;
    const root = rootRef.current;
    const dropped = active === null || active === document.body || !active.isConnected;
    if (dropped || (root !== null && root.contains(active))) {
      target.focus({ preventScroll: true });
    }
  }, [load]);

  const read = useCallback((): void => {
    const seq = (requestSeq.current += 1);
    setLoad({ status: "loading" });
    let pending: Promise<PackEvidenceRecord>;
    try {
      pending = loadEvidence(packId);
    } catch (err: unknown) {
      pending = Promise.reject(err);
    }
    pending.then(
        (record) => {
          if (seq === requestSeq.current) {
            setLoad({ status: "loaded", record });
          }
        },
        (err: unknown) => {
          if (seq === requestSeq.current) {
            setLoad({ status: "failed", message: failureMessage(err) });
          }
        },
      );
  }, [loadEvidence, packId]);

  return (
    <div className="kbot-pack-evidence" data-testid={`pack-evidence-panel-${packId}`} ref={rootRef}>
      <p className="kbot-pack-evidence__basis">{BASIS}</p>
      {load.status === "idle" ? (
        <button
          type="button"
          className="kbot-pack-evidence__action"
          data-testid="pack-evidence-load"
          onClick={read}
        >
          Show evidence
        </button>
      ) : null}
      {load.status === "loading" ? (
        <p
          className="kbot-pack-evidence__line"
          data-testid="pack-evidence-loading"
          ref={focusTarget}
          tabIndex={-1}
        >
          Loading evidence…
        </p>
      ) : null}
      {load.status === "failed" ? (
        <>
          <p className="kbot-pack-evidence__error" role="alert" data-testid="pack-evidence-error">
            {load.message}
          </p>
          <button
            type="button"
            className="kbot-pack-evidence__action"
            data-testid="pack-evidence-retry"
            ref={focusTarget}
            onClick={read}
          >
            Try again
          </button>
        </>
      ) : null}
      {load.status === "loaded" ? <EvidenceRecord record={load.record} focusTarget={focusTarget} /> : null}
    </div>
  );
}
