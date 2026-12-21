/**
 * What your bot did and why (M41, Run and Home keep the site's promise).
 * Contract: KRELL-SIGNAL-20261010.
 *
 * Guided Run's watch step, for one paper run, lists that run's market checks
 * from the forward paper ledger (`GET /api/v1/paper/ledger`, read through the
 * paper client like Advanced's Forward paper ledger panel). It reads and
 * never writes.
 *
 * - Newest first, at most `CHECKS_SHOWN`, one plain sentence per check in the
 *   ledger's own words, the person's local time, and "Paper · simulated"
 *   once for the whole list.
 * - A reason only where the record carries one (`checkWhy`); the exact
 *   record stays one click away in a closed Details.
 * - Before the first check it says so, and only while the watch step's
 *   health read reports none. A failed or slow read says so with Try again,
 *   never a spinner that stays; a later failed read keeps the checks already
 *   shown.
 * - It reads once on open and again, once per change, when the run's reads
 *   stop backing the last answer: a market check it doesn't hold, checks it
 *   lists while the engine counts none (a stop and a new arm elsewhere), or
 *   another strategy than its own. Until that read answers it lists nothing.
 * - When a read sent after a check the engine reported still doesn't hold it
 *   (the ledger drops its newest records when it is full, so what it served
 *   may be an earlier run's), it lists nothing and says so, even once the
 *   health read can't say; when a read sent after the engine counted none
 *   still lists checks, it says it can't match them to the run. It never
 *   passes another run's checks off as this one's.
 */
import { useEffect, useId, useMemo, useRef, useState, type JSX } from "react";
import "./WhatYourBotDid.signal.css";
import { plainTimeFromSeconds, type TimeOptions } from "../../components/format/timeFormat";
import type { ForwardPaperLedger, ForwardPaperLedgerClient } from "../paper/client";
import type { GuidedMarket } from "./guidedSteps";
import { botActivity, type BotActivity, type BotCheck } from "./whatYourBotDid";

/** How many checks the panel lists; the rest stay in Advanced. */
export const CHECKS_SHOWN = 10;

/** A ledger read still unanswered after this long gets a plain note and Try again. */
const READ_SLOW_MS = 10_000;

const TITLE = "What your bot did and why";
const EMPTY =
  "Your bot hasn't checked the market yet. Each check will show up here with what it did and why.";

export type WhatYourBotDidProps = {
  client: ForwardPaperLedgerClient;
  market: GuidedMarket;
  /** The run's strategy from the watch step's reads; null or absent until one names it. */
  packId?: string | null;
  /**
   * The run's last market check from its health read, in epoch seconds:
   * null when the read says there has been none, absent when it can't say.
   */
  lastCheck?: number | null;
  /** Pins the zone and the current year in tests. */
  timeOptions?: TimeOptions;
};

type Answer = {
  ledger: ForwardPaperLedger;
  /** The health read's last check when this read was sent. */
  sentFor: number | null | undefined;
  /** The run's strategy from its reads when this read was sent. */
  packFor: string | null;
};

function errorText(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason);
}

function trimEnd(message: string): string {
  return message.replace(/[.\s]+$/, "");
}

/** True when the run's checks include one at or after `check`. */
function holds(activity: BotActivity | null, check: number): boolean {
  return activity?.kind === "run" && activity.checks.some((row) => row.ts >= check);
}

/**
 * Row keys that stay with a check when newer checks arrive above it: its
 * time, and which of the checks at that time it is, counted from the oldest.
 * So an opened Details stays open, and focus stays put, as the list grows.
 */
function checkKeys(checks: readonly BotCheck[]): string[] {
  const seen = new Map<number, number>();
  const keys = new Array<string>(checks.length);
  for (let index = checks.length - 1; index >= 0; index--) {
    const { ts } = checks[index];
    const count = seen.get(ts) ?? 0;
    seen.set(ts, count + 1);
    keys[index] = `${ts}#${count}`;
  }
  return keys;
}

function checksNoun(count: number): string {
  return count === 1 ? "check" : "checks";
}

function CheckRow({ check, timeOptions }: { check: BotCheck; timeOptions?: TimeOptions }): JSX.Element {
  const shown = plainTimeFromSeconds(check.ts, timeOptions);
  return (
    <li className="kbot-bot-activity__check" data-testid="run-guided-activity-check">
      {shown.iso === null ? (
        <span className="kbot-bot-activity__time">{shown.text}</span>
      ) : (
        <time className="kbot-bot-activity__time" dateTime={shown.iso} title={shown.iso}>
          {shown.text}
        </time>
      )}
      <p className="kbot-bot-activity__did" data-testid="run-guided-activity-did">
        {trimEnd(check.did)}.
      </p>
      {check.why !== null ? (
        <p className="kbot-bot-activity__why" data-testid="run-guided-activity-why">
          {trimEnd(check.why)}.
        </p>
      ) : null}
      <details className="kbot-bot-activity__details" data-testid="run-guided-activity-details">
        <summary className="kbot-bot-activity__toggle" aria-label={`Details of the check at ${shown.text}`}>
          Details
        </summary>
        <pre className="kbot-bot-activity__record">{JSON.stringify(check.record, null, 2)}</pre>
      </details>
    </li>
  );
}

export function WhatYourBotDid({
  client,
  market,
  packId = null,
  lastCheck,
  timeOptions,
}: WhatYourBotDidProps): JSX.Element {
  const titleId = useId();
  const [epoch, setEpoch] = useState(0);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [reading, setReading] = useState(true);
  const [slow, setSlow] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const lastCheckRef = useRef(lastCheck);
  lastCheckRef.current = lastCheck;
  const packRef = useRef(packId);
  packRef.current = packId;
  /** What the run's reads said when the latest read was sent, answered or not. */
  const sentWith = useRef<{ lastCheck: number | null | undefined; packId: string | null }>({
    lastCheck: undefined,
    packId: null,
  });

  // One read on open, on Try again, and when the run's reads change under it.
  useEffect(() => {
    let active = true;
    const sent = lastCheckRef.current;
    const sentPack = packRef.current;
    sentWith.current = { lastCheck: sent, packId: sentPack };
    setReading(true);
    setSlow(false);
    const timer = window.setTimeout(() => {
      if (active) setSlow(true);
    }, READ_SLOW_MS);
    client.listForwardLedger().then(
      (next) => {
        if (!active) return;
        window.clearTimeout(timer);
        setAnswer({ ledger: next, sentFor: sent, packFor: sentPack });
        setFailed(null);
        setSlow(false);
        setReading(false);
      },
      (reason: unknown) => {
        if (!active) return;
        window.clearTimeout(timer);
        setFailed(errorText(reason));
        setSlow(false);
        setReading(false);
      },
    );
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [client, epoch]);

  // Matched in render, so a strategy the reads name later needs no new read.
  const { venue, pair } = market;
  const activity = useMemo(
    () => (answer === null ? null : botActivity(answer.ledger, { venue, pair }, packId)),
    [answer, venue, pair, packId],
  );
  // The answer's run whatever its strategy, to tell when the only thing that
  // keeps it from being this run's is that the reads name another strategy.
  const anyStrategy = useMemo(
    () => (answer === null || packId === null ? null : botActivity(answer.ledger, { venue, pair }, null)),
    [answer, venue, pair, packId],
  );
  const otherStrategyThanAnswer = activity?.kind === "unmatched" && anyStrategy?.kind === "run";
  // The engine counts no check for the run, yet the answer lists checks after
  // the newest arm it holds: they are an earlier arm's (a stop and a new arm
  // elsewhere, or a ledger that dropped this run's arm), or landed after the
  // health read. They are never listed as the run's.
  const noneButListed = lastCheck === null && activity?.kind === "run" && activity.checks.length > 0;

  // Read again when the run's reads change under the answer: a market check
  // it doesn't hold; checks it lists while the engine counts none; or another
  // strategy than the one it holds. Each is judged against the answer, so a
  // first read sent before the reads answered still gets its re-read. A read
  // is never sent twice for the same reads, answered or failed, so a ledger
  // that never agrees can't start a loop of reads: Try again stays the way.
  useEffect(() => {
    if (reading) return;
    const sent = sentWith.current;
    const newCheck =
      typeof lastCheck === "number" &&
      !holds(activity, lastCheck) &&
      !(typeof sent.lastCheck === "number" && sent.lastCheck >= lastCheck);
    const checksGone = noneButListed && sent.lastCheck !== null;
    const otherStrategy = otherStrategyThanAnswer && sent.packId !== packId;
    if (newCheck || checksGone || otherStrategy) {
      setEpoch((value) => value + 1);
    }
  }, [lastCheck, packId, reading, activity, noneButListed, otherStrategyThanAnswer]);

  const retry = (): void => setEpoch((value) => value + 1);
  const reported = typeof lastCheck === "number";
  const holdsReported = reported && holds(activity, lastCheck);
  // A read sent after a market check the engine reported that doesn't hold it
  // can't be tied to the run: the ledger may have dropped this run's arm and
  // checks, leaving an earlier run's. It lists nothing then, rather than guess,
  // judged by the check it was read for, so a later health read that can't
  // say brings nothing back. Once the engine counts no check for the run, that
  // check is an earlier arm's, and `noneButListed` decides instead.
  const missing =
    activity?.kind === "run" &&
    lastCheck !== null &&
    typeof answer?.sentFor === "number" &&
    !holds(activity, answer.sentFor);
  const run = activity?.kind === "run" && !missing && !noneButListed ? activity : null;
  const checks = run?.checks ?? [];
  const unplaced = run?.unplaced ?? 0;
  // "Hasn't checked yet" only while the engine reports no check.
  const empty = run !== null && !reported && checks.length === 0 && unplaced === 0;
  // A check the engine reports that the panel has nothing for yet: its read is out.
  const catchingUp = run !== null && reported && !holdsReported && checks.length === 0 && unplaced === 0;
  // An answer read for other reads than these, with the read for these out:
  // checks listed while the engine counts none, or another strategy.
  const rereading =
    (noneButListed && answer?.sentFor !== null) || (otherStrategyThanAnswer && answer?.packFor !== packId);
  // The same, once a read sent for these reads answers: can't be tied to the run.
  const unmatched = (activity?.kind === "unmatched" || noneButListed) && !rereading;
  const missingAt = typeof lastCheck === "number" ? lastCheck : answer?.sentFor;
  const missingTime = typeof missingAt === "number" ? plainTimeFromSeconds(missingAt, timeOptions).text : "";
  const keys = checkKeys(checks);

  return (
    <aside className="kbot-bot-activity" aria-labelledby={titleId} data-testid="run-guided-activity">
      <div className="kbot-bot-activity__head">
        <h3 className="kbot-bot-activity__title" id={titleId}>
          {TITLE}
        </h3>
        <span className="kbot-guided-run__tag">Paper · simulated</span>
      </div>

      {failed !== null ? (
        <div className="kbot-guided-run__problem" data-testid="run-guided-activity-failed">
          <p className="kbot-guided-run__caution" role="status">
            Krellbot couldn&apos;t read what your bot did: {trimEnd(failed)}.
          </p>
          <button type="button" onClick={retry}>
            Try again
          </button>
        </div>
      ) : slow ? (
        <div className="kbot-guided-run__problem" data-testid="run-guided-activity-slow">
          <p className="kbot-guided-run__caution" role="status">
            Reading what your bot did is taking longer than usual.
          </p>
          <button type="button" onClick={retry}>
            Try again
          </button>
        </div>
      ) : answer === null || catchingUp || rereading ? (
        <p className="kbot-bot-activity__loading" role="status" data-testid="run-guided-activity-loading">
          Reading what your bot did…
        </p>
      ) : null}

      {unmatched ? (
        <p className="kbot-guided-run__caution" data-testid="run-guided-activity-unmatched">
          Krellbot couldn&apos;t match its records to this run, so what your bot did can&apos;t be listed here.
        </p>
      ) : null}

      {missing ? (
        <p className="kbot-guided-run__caution" role="status" data-testid="run-guided-activity-missing">
          Your bot checked the market at {missingTime}, but that check&apos;s record couldn&apos;t be read here, so what
          your bot did can&apos;t be listed.
        </p>
      ) : null}

      {empty ? (
        // The next check's time joins this line when the engine reports one (M41.12).
        <p className="kbot-bot-activity__empty" data-testid="run-guided-activity-empty">
          {EMPTY}
        </p>
      ) : null}

      {checks.length > 0 ? (
        <ol className="kbot-bot-activity__checks" aria-label="Market checks, newest first" data-testid="run-guided-activity-checks">
          {checks.slice(0, CHECKS_SHOWN).map((check, index) => (
            <CheckRow key={keys[index]} check={check} timeOptions={timeOptions} />
          ))}
        </ol>
      ) : null}

      {checks.length > CHECKS_SHOWN ? (
        <p className="kbot-bot-activity__note" data-testid="run-guided-activity-more">
          Showing the {CHECKS_SHOWN} newest of {checks.length} checks. The rest are in Advanced, under Forward paper
          ledger.
        </p>
      ) : null}

      {unplaced > 0 ? (
        <p className="kbot-bot-activity__note" data-testid="run-guided-activity-unplaced">
          {unplaced} {checksNoun(unplaced)} on this exchange didn&apos;t record which market{" "}
          {unplaced === 1 ? "it was for, so it isn't listed." : "they were for, so they aren't listed."}
        </p>
      ) : null}
    </aside>
  );
}
