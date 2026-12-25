import { useCallback, useEffect, useRef, useState, type JSX } from "react";
import { formatMarket } from "../../components/format/marketName";
import { formatStrategyName } from "../../components/format/strategyName";
import type {
  RestoredHomeArm,
  RestoredHomeClient,
  RestoredHomeVenue,
  RestoredHomeView,
} from "./restoredHomeClient";
import "./RestoredHomePanel.signal.css";

/**
 * A restored home's hold on live runs (M46). Shown while a restore
 * holds a venue: the account Krellbot reads, each live run's restored
 * records beside what the exchange reports now, and one confirmation per
 * venue once the exchange agrees. It reads once when it opens and again
 * only when the person asks or confirms. Nothing here places, cancels or
 * moves an order.
 */

const TITLE = "Restored home";
const READ_AGAIN = "Read again";
const READING = "Reading…";
const CONFIRMING = "Confirming…";
const RESTORED_HEADING = "Restored records";
const READ_FAILED = "The comparison could not be read again, so what is shown may be out of date.";
const CONFIRM_UNANSWERED =
  "Krellbot did not answer, so the confirmation may not have been saved. The comparison is read again below.";
const CANNOT_READ = "cannot be read";
/** A run's message from a build that runs no live tick (`run/restored_home.py`; its acceptance test pins it). */
const NOT_READ_IN_THIS_BUILD = "Krellbot does not read the exchange for this run in this build.";

export type RestoredHomePanelProps = {
  client: RestoredHomeClient;
  /** Operations also warns when the hold status is still unknown. */
  initialReadError?: string;
};

type Outcome = { ok: boolean; message: string };

function testIdPart(value: string): string {
  return value.replace(/[^A-Za-z0-9-]/g, "-");
}

function plural(count: number, one: string, many: string): string {
  return count === 1 ? one : many;
}

function withBase(amount: string, base: string): string {
  return base === "" ? amount : `${amount} ${base}`;
}

/** What the restored records hold for one run, as sentences. */
function restoredLines(arm: RestoredHomeArm, venueLabel: string): string[] {
  const { position, stop_qty: stopQty, unknown_orders: unknown } = arm.restored;
  const lines = [
    position === null
      ? `What this run holds ${CANNOT_READ}.`
      : `${withBase(position, arm.base)} held for this run.`,
    // What the records need, never a claim that a stop rests: the exchange's side says what does.
    stopQty === null
      ? `The stop cover this run needs ${CANNOT_READ}.`
      : Number(stopQty) === 0
        ? "No stop needed."
        : `This run needs a stop covering ${withBase(stopQty, arm.base)}.`,
  ];
  if (unknown === null) {
    lines.push(`Orders with an unknown outcome ${CANNOT_READ}.`);
  } else if (unknown === 0) {
    lines.push("No order with an unknown outcome.");
  } else {
    const them = plural(unknown, "it", "them");
    const line =
      `${unknown} ${plural(unknown, "order", "orders")} with an unknown outcome. ` +
      `Krellbot never sends ${them} again.`;
    // Only a live tick asks the exchange. Say when, as the run's own message does, because this is read before then
    // too, and name the grant only as something live ticks need. A build that runs no live tick never asks.
    lines.push(
      arm.message === NOT_READ_IN_THIS_BUILD
        ? line
        : `${line} When the kill switch is released and live ticks run on this exchange again (they need a live ` +
            `grant for this market), each live tick asks ${venueLabel} about ${them}.`,
    );
  }
  return lines;
}

/** What the exchange reports now for one run, as sentences. */
function venueLines(arm: RestoredHomeArm): string[] {
  const { position, stops, other_orders: others } = arm.venue;
  if (position === null && stops === null && others === null) {
    return ["Not read."];
  }
  const lines = [
    position === null
      ? "The account balance was not read."
      : `${withBase(position, arm.base)} in the account.`,
  ];
  if (stops === null) {
    lines.push("This run's stops were not read.");
  } else if (stops.length === 0) {
    lines.push("No stop from this run.");
  } else {
    for (const stop of stops) {
      const qty = withBase(stop.qty, arm.base);
      lines.push(
        stop.stop_price === null
          ? `This run's stop covers ${qty}.`
          : `This run's stop covers ${qty} at ${stop.stop_price}.`,
      );
    }
  }
  if (others !== null) {
    lines.push(
      others === 0
        ? "No other order on this market."
        : `${others} other ${plural(others, "order", "orders")} on this market, left as ${plural(
            others,
            "it is",
            "they are",
          )}.`,
    );
  }
  return lines;
}

function ArmComparison({
  arm,
  venue,
  venueLabel,
}: {
  arm: RestoredHomeArm;
  venue: string;
  venueLabel: string;
}): JSX.Element {
  const id = `ops-restored-home-arm-${testIdPart(venue)}-${testIdPart(arm.pair)}`;
  const name = formatStrategyName(arm.pack_id, arm.label || null) || arm.pack_id;
  return (
    <div
      className="kbot-ops__restored-home-arm"
      role="group"
      aria-labelledby={`${id}-title`}
      data-testid={id}
    >
      <p className="kbot-ops__restored-home-arm-title" id={`${id}-title`}>
        {name} · {formatMarket({ venue, pair: arm.pair })}
      </p>
      {arm.message !== "" ? (
        <p
          className={`kbot-ops__restored-home-arm-message${
            arm.agrees ? "" : " kbot-ops__restored-home-arm-message--caution"
          }`}
          data-testid={`${id}-message`}
        >
          {arm.message}
        </p>
      ) : null}
      <div className="kbot-ops__restored-home-sides">
        <div className="kbot-ops__restored-home-side" data-testid={`${id}-restored`}>
          <p className="kbot-ops__restored-home-side-title">{RESTORED_HEADING}</p>
          <ul className="kbot-ops__restored-home-lines">
            {restoredLines(arm, venueLabel).map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
        <div className="kbot-ops__restored-home-side" data-testid={`${id}-venue`}>
          <p className="kbot-ops__restored-home-side-title">{venueLabel} reports now</p>
          <ul className="kbot-ops__restored-home-lines">
            {venueLines(arm).map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}

function OutcomeLine({ venue, outcome }: { venue: string; outcome: Outcome }): JSX.Element {
  return (
    <p
      className={`kbot-ops__restored-home-result${
        outcome.ok ? "" : " kbot-ops__restored-home-result--refused"
      }`}
      role={outcome.ok ? "status" : "alert"}
      data-testid={`ops-restored-home-result-${testIdPart(venue)}`}
    >
      {outcome.message}
    </p>
  );
}

export function RestoredHomePanel({ client, initialReadError }: RestoredHomePanelProps): JSX.Element | null {
  const [view, setView] = useState<RestoredHomeView | null>(null);
  const [reading, setReading] = useState(false);
  const [readFailed, setReadFailed] = useState(false);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [outcomes, setOutcomes] = useState<Record<string, Outcome>>({});
  const mounted = useRef(false);
  const inFlight = useRef(false);

  useEffect(() => {
    mounted.current = true;
    let current = true;
    client.getRestoredHome().then(
      (next) => {
        if (current) {
          setView(next);
          setReadFailed(false);
        }
      },
      () => {
        if (current) {
          setReadFailed(true);
        }
      },
    );
    return () => {
      current = false;
      mounted.current = false;
    };
  }, [client]);

  const readAgain = useCallback(async (): Promise<void> => {
    setReading(true);
    try {
      const next = await client.getRestoredHome();
      if (mounted.current) {
        setView(next);
        setReadFailed(false);
      }
    } catch {
      if (mounted.current) {
        setReadFailed(true);
      }
    } finally {
      if (mounted.current) {
        setReading(false);
      }
    }
  }, [client]);

  const confirmVenue = useCallback(
    async (block: RestoredHomeVenue): Promise<void> => {
      if (inFlight.current) {
        return;
      }
      inFlight.current = true;
      setConfirming(block.venue);
      let outcome: Outcome;
      try {
        const result = await client.confirmRestoredHome(block.venue, block.confirm_token);
        outcome = { ok: result.ok, message: result.message };
      } catch {
        outcome = { ok: false, message: CONFIRM_UNANSWERED };
      }
      inFlight.current = false;
      if (!mounted.current) {
        return;
      }
      setOutcomes((previous) => ({ ...previous, [block.venue]: outcome }));
      setConfirming(null);
      await readAgain();
    },
    [client, readAgain],
  );

  const venues = view?.venues ?? [];
  const shown = new Set(venues.map((block) => block.venue));
  const settled = Object.keys(outcomes).filter((venue) => !shown.has(venue));
  const readError = readFailed ? (view === null ? initialReadError : READ_FAILED) : undefined;
  if (venues.length === 0 && settled.length === 0 && !readError) {
    return null;
  }

  return (
    <section
      className="kbot-ops__panel kbot-ops__restored-home"
      aria-labelledby="ops-restored-home-title"
      data-testid="ops-restored-home"
    >
      <h3 className="kbot-ops__panel-title" id="ops-restored-home-title">
        {TITLE}
      </h3>
      {venues.map((block) => {
        const part = testIdPart(block.venue);
        const outcome = outcomes[block.venue];
        const busy = confirming === block.venue;
        return (
          <div
            key={block.venue}
            className="kbot-ops__restored-home-venue"
            role="group"
            aria-labelledby={`ops-restored-home-${part}-title`}
            data-testid={`ops-restored-home-venue-${part}`}
          >
            <h4 className="kbot-ops__restored-home-venue-title" id={`ops-restored-home-${part}-title`}>
              {block.label}
            </h4>
            {block.message !== "" ? (
              <p
                className={`kbot-ops__restored-home-callout${
                  block.can_confirm ? "" : " kbot-ops__restored-home-callout--caution"
                }`}
                data-testid={`ops-restored-home-message-${part}`}
              >
                {block.message}
              </p>
            ) : null}
            <div
              className="kbot-ops__restored-home-account"
              data-testid={`ops-restored-home-account-${part}`}
            >
              <p className="kbot-ops__restored-home-side-title">{block.account.label}</p>
              {block.account.message !== "" ? (
                <p className="kbot-ops__restored-home-account-text">{block.account.message}</p>
              ) : null}
              {block.account.balances.length > 0 ? (
                <dl className="kbot-ops__restored-home-balances">
                  {block.account.balances.map((balance) => (
                    <div key={balance.asset} className="kbot-ops__restored-home-balance">
                      <dt>{balance.asset}</dt>
                      <dd>{balance.amount}</dd>
                    </div>
                  ))}
                </dl>
              ) : null}
            </div>
            {block.arms.map((arm) => (
              <ArmComparison
                key={`${arm.pack_id}-${arm.pair}`}
                arm={arm}
                venue={block.venue}
                venueLabel={block.label}
              />
            ))}
            {outcome !== undefined ? <OutcomeLine venue={block.venue} outcome={outcome} /> : null}
            {block.can_confirm ? (
              <button
                type="button"
                className="kbot-ops__restored-home-confirm"
                data-testid={`ops-restored-home-confirm-${part}`}
                disabled={confirming !== null}
                aria-busy={busy || undefined}
                onClick={() => {
                  void confirmVenue(block);
                }}
              >
                {busy ? CONFIRMING : `Confirm the ${block.label} account and records`}
              </button>
            ) : null}
          </div>
        );
      })}
      {settled.map((venue) => (
        <OutcomeLine key={venue} venue={venue} outcome={outcomes[venue]} />
      ))}
      {readError ? (
        <p
          className="kbot-ops__restored-home-result kbot-ops__restored-home-result--refused"
          role="alert"
          data-testid="ops-restored-home-read-failed"
        >
          {readError}
        </p>
      ) : null}
      {venues.length > 0 || readError ? (
        <button
          type="button"
          className="kbot-ops__restored-home-read"
          data-testid="ops-restored-home-read-again"
          disabled={reading || confirming !== null}
          aria-busy={reading || undefined}
          onClick={() => {
            void readAgain();
          }}
        >
          {reading ? READING : READ_AGAIN}
        </button>
      ) : null}
    </section>
  );
}
