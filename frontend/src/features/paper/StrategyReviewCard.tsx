import { useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { formatPercent } from "../../components/format/decimalFormat";
import { plainTime } from "../../components/format/timeFormat";
import {
  readStrategyReview,
  recordStrategyReview,
  STRATEGY_REVIEW_COUNTS,
  type PaperStatusSelect,
  type StrategyReview,
  type StrategyReviewAnswer,
  type StrategyReviewCount,
  type StrategyReviewDecision,
  type StrategyReviewEvidence,
} from "./client";
import "./StrategyReviewCard.signal.css";

// M35.5: the linked backtest (expected) beside the paper run since it started
// (observed), the decisions recorded on it, and a way to record one more.
// Recording only appends to the review log; the run's own controls act on it.

const DECISION_NAMES: Record<StrategyReviewDecision, string> = {
  keep: "Keep",
  pause_entries: "Pause new buys",
  retire: "Retire",
};
const DECISIONS = Object.keys(DECISION_NAMES) as StrategyReviewDecision[];

// The comparison's own words for its counts, as Why different? shows them.
const COUNT_NAMES: Record<StrategyReviewCount, string> = {
  match: "Same decision",
  signal_gated: "A gate held the signal",
  signal_without_fill: "Signal without a fill",
  bar_missing: "Missing bar",
  decision_differs: "Decisions differ",
  unknown: "Unknown",
};

const EXPECTED_UNKNOWN: Record<string, string> = {
  no_research_run: "No saved backtest of this strategy was found.",
  no_stored_trace: "The linked backtest's result wasn't kept.",
  unverified: "The saved backtest failed its checks.",
  unreadable: "The saved backtest couldn't be read.",
  runs_not_read: "Saved backtests weren't read.",
};

const NO_ANSWER = "Krellbot didn't answer. Check that it is still running, then try again.";
const BAD_REPLY = "Krellbot sent a reply this page can't read, so the review isn't shown. Try again.";
const NOT_CONFIRMED =
  "Krellbot couldn't confirm the decision was saved. Read the review again: if it isn't under Decisions, record it again.";
const NO_RUN = "This market has no paper run now.";
const RECORDED = "Decision recorded. The paper run is unchanged.";
const ALREADY = "That decision was already the last one recorded. Nothing was added.";

type Refusal = Extract<StrategyReviewAnswer, { kind: "refused" }>;
type Busy = "read" | StrategyReviewDecision | null;
type Focus = "notice" | "reason" | "history";
type Failure = { text: string; keepForm: boolean; focus: Focus | null };

const plural = (count: number, noun: string) => `${count} ${noun}${count === 1 ? "" : "s"}`;

/** The session refusals every sibling words the same way. */
function sessionText(answer: Refusal, act: string): string | null {
  if (answer.status === 401) return "This page's session has ended. Reload the page and log in again.";
  if (answer.status === 403 && answer.code === "remote_read_only") {
    return `This Tailscale session is read-only, so it can't ${act}. Use a local session on this computer.`;
  }
  if (answer.status === 403) return "This page's session has ended. Reload the page, then try again.";
  return null;
}

/** Why the comparison cannot run, in words for a trader. */
function comparisonWhy(code: string, message: string | null, refusal: string | null): string {
  if (code === "venue_not_supported_for_replay") return "This venue can't be replayed, so there is nothing to compare.";
  if (code === "replay_refused") {
    return `The backtest can't replay this strategy on these bars${refusal ? ` (${refusal.replaceAll("_", " ")})` : ""}.`;
  }
  return message ?? "Krellbot couldn't compare this paper run.";
}

function readFailure(answer: StrategyReviewAnswer): string {
  if (answer.kind === "no_answer") return NO_ANSWER;
  if (answer.kind !== "refused") return BAD_REPLY;
  if (answer.status === 404) return NO_RUN;
  // The run or its pack file changed while it was read: the answer says so.
  if (answer.status === 409 && answer.code === "review_changed" && answer.message) return answer.message;
  return sessionText(answer, "read this review") ?? "Krellbot couldn't read this review. Try again.";
}

/** What a refused or unconfirmed decision says, and whether the form can be used again before a new read. */
function recordFailure(answer: StrategyReviewAnswer): Failure {
  if (answer.kind !== "refused" || answer.status >= 500) return { text: NOT_CONFIRMED, keepForm: false, focus: "notice" };
  const session = sessionText(answer, "record a decision");
  if (session !== null) return { text: session, keepForm: true, focus: null };
  const { status, code, message } = answer;
  if (status === 400 && (code === "invalid_review_reason" || code === "review_reason_refused") && message) {
    return { text: message, keepForm: true, focus: "reason" };
  }
  if (status === 409 && (code === "review_busy" || code === "review_clock_invalid") && message) {
    return { text: message, keepForm: true, focus: null };
  }
  if (status === 404) return { text: NO_RUN, keepForm: false, focus: "notice" };
  if (status === 409 && code !== null && message) {
    // The evidence changed, the log takes no more, or the comparison stopped: read again first.
    const text = code.startsWith("review_") ? message : `${comparisonWhy(code, message, null)} Read the review again.`;
    return { text, keepForm: false, focus: "notice" };
  }
  return { text: "Krellbot couldn't record this decision. Read the review again.", keepForm: false, focus: "notice" };
}

/** A decision can be recorded only on a comparison that works (it has a key) and a log that is complete. */
const recordable = (review: StrategyReview | null): review is StrategyReview & { review_key: string } =>
  review !== null && review.review_key !== null && review.history_status === "complete";

function readSaid(review: StrategyReview): string {
  const comparison = review.evidence === null ? " Comparison unavailable." : "";
  const decisions = review.history === null ? " Decisions can't be shown." : ` ${plural(review.history.length, "decision")} recorded.`;
  return `Strategy review read.${comparison}${decisions}`;
}

function Stamp({ ms, utc = false }: { ms: number; utc?: boolean }) {
  const shown = plainTime(ms, utc ? { timeZone: "UTC" } : {});
  return <time dateTime={shown.iso ?? undefined}>{shown.text}</time>;
}

function Expected({ evidence }: { evidence: StrategyReviewEvidence }) {
  const run = evidence.run_id === null ? null : (
    <p className="kbot-strategy-review__note">
      Linked backtest <code>{evidence.run_id.slice(0, 12)}…</code>
    </p>
  );
  const expected = evidence.expected;
  if (expected === null) {
    return (
      <>
        <p>
          Figures unknown. {EXPECTED_UNKNOWN[evidence.expected_reason ?? ""] ?? "Krellbot can't say why."}
        </p>
        {run}
      </>
    );
  }
  return (
    <>
      <dl>
        <div>
          <dt>Days (UTC)</dt>
          <dd>
            {expected.from} to {expected.to}
          </dd>
        </div>
        <div>
          <dt>Trades</dt>
          <dd>{expected.trade_count}</dd>
        </div>
        <div>
          <dt>Return</dt>
          <dd>{formatPercent(expected.total_return_pct) ?? "unknown"}</dd>
        </div>
        <div>
          <dt>Max drawdown</dt>
          <dd>{formatPercent(expected.max_drawdown_pct) ?? "unknown"}</dd>
        </div>
      </dl>
      {!expected.same_dataset && <p>Other data: this backtest didn't use the candles the paper run is compared on.</p>}
      {run}
    </>
  );
}

function Observed({ evidence }: { evidence: StrategyReviewEvidence }) {
  const bars = evidence.window;
  return (
    <>
      <p>
        Bars (UTC) <Stamp ms={bars.from_bar_ms} utc /> to <Stamp ms={bars.to_bar_ms} utc /> ·{" "}
        {plural(bars.paper_ticks, "paper tick")}
      </p>
      <p className="kbot-strategy-review__note">Paper decisions against a replay on the same bars:</p>
      <dl>
        {STRATEGY_REVIEW_COUNTS.map((key) => (
          <div key={key}>
            <dt>{COUNT_NAMES[key]}</dt>
            <dd>{evidence.observed[key]}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}

/** One short line on the evidence a past decision rested on, each side named. */
function thenText(evidence: StrategyReviewEvidence): string {
  const bars = STRATEGY_REVIEW_COUNTS.reduce((sum, key) => sum + evidence.observed[key], 0);
  const paper = `paper matched its replay on ${evidence.observed.match} of ${plural(bars, "bar")}`;
  const backtest = evidence.expected
    ? `backtest return ${formatPercent(evidence.expected.total_return_pct) ?? "unknown"}`
    : "backtest figures unknown";
  return `Then: ${paper} · ${backtest}`;
}

function History({ review, heading }: { review: StrategyReview; heading: RefObject<HTMLHeadingElement | null> }) {
  const history = review.history;
  return (
    <section>
      <h4 ref={heading} tabIndex={-1}>
        Decisions
      </h4>
      {review.history_problem && <p>{review.history_problem.message}</p>}
      {history !== null && history.length === 0 && <p>None recorded yet.</p>}
      {history !== null && history.length > 0 && (
        <ol className="kbot-strategy-review__history">
          {history
            .map((entry, index) => (
              <li key={index}>
                <p>
                  <Stamp ms={entry.recorded_ms} /> · Recorded: {DECISION_NAMES[entry.decision].toLowerCase()}
                </p>
                <p>{entry.reason}</p>
                <p className="kbot-strategy-review__note">{thenText(entry.evidence)}</p>
              </li>
            ))
            .reverse()}
        </ol>
      )}
    </section>
  );
}

export function StrategyReviewCard({ venue, pair }: PaperStatusSelect) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [review, setReview] = useState<StrategyReview | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  // Recording waits for a new read: what was shown may no longer hold.
  const [stale, setStale] = useState(false);
  const [notice, setNotice] = useState<{ text: string; alert: boolean } | null>(null);
  const [reason, setReason] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [said, setSaid] = useState("");
  const request = useRef<AbortController | null>(null);
  const focusNext = useRef<Focus | null>(null);
  const noticeRef = useRef<HTMLParagraphElement>(null);
  const reasonRef = useRef<HTMLInputElement>(null);
  const historyRef = useRef<HTMLHeadingElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);

  // A late answer after the card unmounts (another run, pair or venue) is dropped.
  useEffect(() => () => request.current?.abort(), []);
  useLayoutEffect(() => {
    const next = focusNext.current;
    if (next === null) return;
    focusNext.current = null;
    const target = { notice: noticeRef, reason: reasonRef, history: historyRef }[next].current;
    (target ?? historyRef.current ?? titleRef.current)?.focus();
  });

  function read() {
    request.current?.abort();
    const ask = new AbortController();
    request.current = ask;
    setBusy("read");
    setSaid("Reading the strategy review…");
    void readStrategyReview({ venue, pair }, ask.signal).then((answer) => {
      if (ask.signal.aborted) return;
      request.current = null;
      setBusy(null);
      if (answer.kind === "review") {
        setReview(answer.review);
        setStale(false);
        setNotice(null);
        setSaid(readSaid(answer.review));
        return;
      }
      setReview(null);
      setNotice({ text: readFailure(answer), alert: true });
      setSaid("");
    });
  }

  function toggle() {
    if (busy !== null && busy !== "read") return; // A decision is on its way: its answer is shown here.
    if (!open) {
      setOpen(true);
      read();
      return;
    }
    request.current?.abort();
    request.current = null;
    setOpen(false);
    setBusy(null);
    setReview(null);
    setStale(false);
    setNotice(null);
    setInvalid(false);
    setSaid("");
  }

  function record(decision: StrategyReviewDecision) {
    const text = reason.trim();
    // Busy buttons stay pressable (aria-disabled), so a second press while one is on its way sends nothing.
    if (busy !== null || !recordable(review) || !text) return;
    const ask = new AbortController();
    request.current = ask;
    setBusy(decision);
    setNotice(null);
    setSaid("Recording the decision…");
    const sent = { venue, pair, review_key: review.review_key, decision, reason: text };
    void recordStrategyReview(sent, ask.signal).then((answer) => {
      if (ask.signal.aborted) return;
      request.current = null;
      setBusy(null);
      if (answer.kind === "review") {
        const words = answer.appended ? RECORDED : ALREADY;
        setReview(answer.review);
        setReason("");
        setNotice({ text: words, alert: false });
        setSaid(words);
        focusNext.current = recordable(answer.review) ? "reason" : "history";
        return;
      }
      const failure = recordFailure(answer);
      setNotice({ text: failure.text, alert: true });
      setSaid("");
      setInvalid(failure.focus === "reason");
      if (!failure.keepForm) setStale(true);
      focusNext.current = failure.focus;
    });
  }

  const saving = busy !== null && busy !== "read";
  const evidence = review?.evidence ?? null;
  const formShown = !stale && recordable(review);
  return (
    <div className="kbot-strategy-review">
      <button
        type="button"
        className="kbot-paper-status__action"
        aria-expanded={open}
        aria-disabled={saving}
        onClick={toggle}
      >
        Review strategy
      </button>
      {open && (
        <p aria-live="polite" className="kbot-strategy-review__said">
          {said}
        </p>
      )}
      {open && (
        <section className="kbot-strategy-review__card" aria-labelledby={`${id}-title`}>
          <h3 id={`${id}-title`} ref={titleRef} tabIndex={-1}>
            Strategy review
          </h3>
          <p>Backtest and paper are both simulated, never market performance. No statistical test applied.</p>
          {busy === "read" && <p>Reading the review…</p>}
          {review !== null && evidence !== null && (
            <div className="kbot-strategy-review__comparison">
              <section>
                <h4>Expected · backtest</h4>
                <Expected evidence={evidence} />
              </section>
              <section>
                <h4>Observed · paper run since it started</h4>
                <Observed evidence={evidence} />
              </section>
            </div>
          )}
          {review?.unavailable && (
            <section>
              <h4>Comparison unavailable</h4>
              <p>
                {comparisonWhy(review.unavailable.code, review.unavailable.message, review.unavailable.refusal_code)}
              </p>
              <p>No decision can be recorded until the comparison works again.</p>
            </section>
          )}
          {formShown && (
            <div className="kbot-strategy-review__record" role="group" aria-labelledby={`${id}-record`}>
              <h4 id={`${id}-record`}>Record a decision</h4>
              <label htmlFor={`${id}-reason`}>Reason</label>
              <input
                id={`${id}-reason`}
                ref={reasonRef}
                type="text"
                value={reason}
                maxLength={600}
                autoComplete="off"
                spellCheck={false}
                readOnly={busy !== null}
                aria-invalid={invalid || undefined}
                aria-describedby={`${id}-hint`}
                onChange={(event) => {
                  setReason(event.target.value);
                  setInvalid(false);
                }}
              />
              <p id={`${id}-hint`} className="kbot-strategy-review__note">
                Kept in plain text on this computer. Leave out passwords and keys.
              </p>
              <div className="kbot-paper-status__actions">
                {DECISIONS.map((decision) => (
                  <button
                    key={decision}
                    type="button"
                    className="kbot-paper-status__action"
                    disabled={!reason.trim()}
                    aria-disabled={busy !== null}
                    onClick={() => record(decision)}
                  >
                    {busy === decision ? "Recording…" : `Record ${DECISION_NAMES[decision].toLowerCase()}`}
                  </button>
                ))}
              </div>
              <p className="kbot-strategy-review__note">
                Recording only adds it under Decisions. It doesn't pause, stop or change this paper run. To act on
                it, use Pause new buys or Stop paper run under Control the run.
              </p>
            </div>
          )}
          {notice && (
            <p ref={noticeRef} tabIndex={-1} role={notice.alert ? "alert" : undefined}>
              {notice.text}
            </p>
          )}
          {(review !== null || notice !== null) && (
            <div className="kbot-paper-status__actions">
              <button
                type="button"
                className="kbot-paper-status__action"
                aria-disabled={busy !== null}
                onClick={() => {
                  if (busy === null) read();
                }}
              >
                Read again
              </button>
            </div>
          )}
          {review !== null && <History review={review} heading={historyRef} />}
        </section>
      )}
    </div>
  );
}
