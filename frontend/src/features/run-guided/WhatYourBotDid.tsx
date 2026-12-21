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
 * - Before the first check it says so. A failed or slow read says so with
 *   Try again, never a spinner that stays; a later failed read keeps the
 *   checks already shown.
 * - It reads once on open and again when the watch step's health read
 *   reports a market check the last answer doesn't hold. When a read sent
 *   after that check still doesn't hold it (the ledger keeps its oldest
 *   records when it is full), it says so instead of passing an older check
 *   off as the latest. Records it can't tie to the run are said to be
 *   unmatched, never listed as its checks.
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
  /** The health read's last check when the latest read was sent, answered or not. */
  const sentFor = useRef<number | null | undefined>(undefined);

  // One read on open, on Try again, and for a market check the panel lacks.
  useEffect(() => {
    let active = true;
    const sent = lastCheckRef.current;
    sentFor.current = sent;
    setReading(true);
    setSlow(false);
    const timer = window.setTimeout(() => {
      if (active) setSlow(true);
    }, READ_SLOW_MS);
    client.listForwardLedger().then(
      (next) => {
        if (!active) return;
        window.clearTimeout(timer);
        setAnswer({ ledger: next, sentFor: sent });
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

  // A market check the last answer doesn't hold, and no read was sent for it: read again, once.
  useEffect(() => {
    if (typeof lastCheck !== "number" || reading || holds(activity, lastCheck)) return;
    const sent = sentFor.current;
    if (typeof sent === "number" && sent >= lastCheck) return;
    setEpoch((value) => value + 1);
  }, [lastCheck, reading, activity]);

  const retry = (): void => setEpoch((value) => value + 1);
  const checks = activity?.kind === "run" ? activity.checks : [];
  const unplaced = activity?.kind === "run" ? activity.unplaced : 0;
  const missing =
    activity?.kind === "run" &&
    typeof lastCheck === "number" &&
    typeof answer?.sentFor === "number" &&
    answer.sentFor >= lastCheck &&
    !holds(activity, lastCheck);
  const missingTime = typeof lastCheck === "number" ? plainTimeFromSeconds(lastCheck, timeOptions).text : "";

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
      ) : answer === null ? (
        <p className="kbot-bot-activity__loading" role="status" data-testid="run-guided-activity-loading">
          Reading what your bot did…
        </p>
      ) : null}

      {activity?.kind === "unmatched" ? (
        <p className="kbot-guided-run__caution" data-testid="run-guided-activity-unmatched">
          Krellbot couldn&apos;t match its records to this run, so what your bot did can&apos;t be listed here.
        </p>
      ) : null}

      {missing ? (
        <p className="kbot-guided-run__caution" role="status" data-testid="run-guided-activity-missing">
          Your bot checked the market at {missingTime}, but that check&apos;s record couldn&apos;t be read here.
        </p>
      ) : null}

      {activity?.kind === "run" && checks.length === 0 && unplaced === 0 && !missing ? (
        // The next check's time joins this line when the engine reports one (M41.12).
        <p className="kbot-bot-activity__empty" data-testid="run-guided-activity-empty">
          {EMPTY}
        </p>
      ) : null}

      {checks.length > 0 ? (
        <ol className="kbot-bot-activity__checks" aria-label="Market checks, newest first" data-testid="run-guided-activity-checks">
          {checks.slice(0, CHECKS_SHOWN).map((check, index) => (
            <CheckRow key={`${check.ts}-${index}`} check={check} timeOptions={timeOptions} />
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
