/**
 * The Guided watch step's content (M39.13). Contract: KRELL-SIGNAL-20261010.
 *
 * `WatchRunFacts` shows one paper run in plain words, from the engine's own
 * reads for that market, the same routes the Advanced status panel reads:
 *
 * - `GET /api/v1/paper/status`: strategy, new buys on or paused, still armed;
 * - `GET /api/v1/paper/health`: the last market check, read every 30 seconds
 *   by the same hook the Advanced panel uses (`usePaperHealth`), and whether
 *   the hourly check is on: while it isn't, the step says nothing checks the
 *   run yet, with one action that opens Operations → Scheduler (M39.38);
 * - `GET /api/v1/paper/position`: the open position and pretend cash;
 * - `GET /api/v1/paper/chart`: the P&L at the last simulated trade;
 * - `GET /api/v1/paper/assumptions`: the run's timeframe;
 * - `GET /api/v1/paper/daily-loss-limit`: the run's daily loss limit and
 *   whether it holds new buys (M39.36), read beside `entries_paused`.
 *
 * The strategy's label comes from the drafts read Guided already makes
 * (`GET /api/v1/strategies/drafts`), so the label and the loss limit both
 * survive leaving Run and coming back; what this screen armed is only a
 * fallback while those reads don't name them.
 *
 * Status, position, P&L and the loss limit are read when the step opens and
 * again whenever the health read reports a new market check. Nothing here
 * polls on its own.
 *
 * With a client that can send it and read the run's status, a paper run's
 * Pause new buys sits under its facts as a secondary action (M41, "Run's
 * controls where a person looks"), with the Advanced status panel's
 * semantics: it is offered only for a run whose status read (or, until that
 * answers, its runs row) says paper; one `paper.pause_entries` request
 * (`PaperClient.pauseEntries`) for this market per press; only `ok: true`
 * confirms it, the shell is told (`onStatusMutated`) and the facts are read
 * again; a refusal shows the engine's own message; a request that throws is
 * an unknown outcome that is never sent again on its own, and Check the run
 * reads the status. "New buys paused." stays until a later status read says
 * new buys are on again. Pause can be pressed only once a status read for
 * this market, since the facts mounted, says new buys are on (never from the
 * runs row); after a confirmation, and while an outcome is in flight,
 * unknown or being checked, it stays disabled until a status read sent after
 * it settles it. GuidedRun keeps each market's outcome and its request in
 * flight (`useGuidedPauses`), so leaving the watch and coming back forgets
 * neither. Resuming and stopping stay in Advanced.
 *
 * `RunsList` lists several runs going in short form, from the fleet read,
 * and links each one to its market in Advanced.
 */
import { useEffect, useId, useMemo, useRef, useState, type JSX, type MouseEvent, type ReactNode } from "react";
import type {
  FleetArmedDeployment,
  PaperArmDraftSummary,
  PaperChart,
  PaperClient,
  PaperCommandResult,
  PaperDailyLossLimitClient,
  PaperPosition,
  PaperStatus,
  PaperStatusSelect,
} from "../paper/client";
import { lossLimitHold, marketKey, useDailyLossLimitRead, useLossLimitHolds } from "../paper/entriesHold";
import { summarizePaperCommandRefusal } from "../paper/paperCommandRefusalSummary";
import { NothingChecksRunNote, paperHealthSentence, usePaperHealth } from "../paper/paperHealth";
import { NameDetails } from "../../components/format/NameDetails";
import { formatStrategyName } from "../../components/format/strategyName";
import { PAUSE_NEW_BUYS_DISCLOSURE } from "../paper/stopRunDisclosure";
import type { LoadTimeframe } from "./guidedEngine";
import { marketText, timeframeWords, type GuidedMarket } from "./guidedSteps";
import {
  checkTimeText,
  engineLossLimitText,
  engineStrategyLabel,
  entriesText,
  exactWording,
  isPaperLabel,
  pnlText,
  positionText,
  runEntriesText,
} from "./watchFacts";

export type WatchClient = Partial<
  Pick<PaperClient, "getStatus" | "getHealth" | "getPosition" | "getChart" | "getDailyLossLimit" | "pauseEntries">
>;

/** What became of the daily loss limit chosen in setup, sent after the arm. */
export type LossLimitOutcome =
  | { kind: "set"; pct: string }
  | { kind: "refused"; pct: string; message: string }
  | { kind: "unknown"; pct: string; message: string }
  | { kind: "not-sent"; pct: string };

type Read<T> =
  | { status: "loading" }
  | { status: "failed"; message: string }
  | { status: "ready"; value: T }
  | { status: "none" };

const PAPER_HONESTY = "Paper results are not evidence of live returns.";

/** New buys when the daily-loss-limit read failed: never a bare "On" for a hold not known. */
const HOLD_NOT_READ = "Whether the daily loss limit holds them couldn't be read.";

function errorText(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason);
}

function trimEnd(message: string): string {
  return message.replace(/[.\s]+$/, "");
}

/** The engine's own label: drawn only when the read says the run is paper. */
function EngineTag({ mode }: { mode: unknown }): JSX.Element | null {
  return isPaperLabel(mode) ? <span className="kbot-guided-run__tag">Paper · simulated</span> : null;
}

function Fact({ id, term, children }: { id: string; term: string; children: ReactNode }): JSX.Element {
  return (
    <div className="kbot-guided-run__review-row" data-testid={`run-guided-watch-${id}`}>
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function forMarket(row: { armed: boolean; venue?: string; pair?: string }, select: PaperStatusSelect): boolean {
  return row.armed === true && row.venue === select.venue && row.pair === select.pair;
}

function lossLimitText(outcome: LossLimitOutcome): string {
  switch (outcome.kind) {
    case "set":
      return `${outcome.pct}%, set on this run. New buys stop for the day once today's losses reach it.`;
    case "refused":
      return `Not set: ${trimEnd(outcome.message)}. Set it on this run in Advanced.`;
    case "unknown":
      return `Krellbot couldn't tell whether ${outcome.pct}% was set (${trimEnd(outcome.message)}). Check it in Advanced.`;
    case "not-sent":
      return `${outcome.pct}% wasn't set on this run. Set it in Advanced.`;
  }
}

const PAUSE_LABEL = "Pause new buys";

/**
 * What became of the last Pause new buys for one market. `since` is the
 * number of the last status read sent when the outcome was recorded: only a
 * read with a larger number was sent after it.
 */
export type PauseOutcome =
  | { kind: "idle" }
  | { kind: "pending" }
  /** The engine confirmed it. */
  | { kind: "paused"; since: number }
  | { kind: "refused"; message: string }
  | { kind: "unknown"; message: string }
  /** Check the run was pressed; its read hasn't answered. */
  | { kind: "checking"; since: number };

const IDLE_PAUSE: PauseOutcome = { kind: "idle" };

/**
 * Pause new buys for each market, kept by GuidedRun so it outlives the watch
 * step's facts: Start another paper run unmounts them, and a reply can land
 * while they are away. Status reads are numbered in the order they are sent,
 * across mounts, so "a read sent after the outcome" holds across a remount.
 */
export type GuidedPauses = {
  outcomes: ReadonlyMap<string, PauseOutcome>;
  /** Moves one market's outcome on; returning `current` changes nothing. */
  update(key: string, next: (current: PauseOutcome) => PauseOutcome): void;
  /** Takes the market's one request in flight; false while one is out. */
  claim(key: string): boolean;
  release(key: string): void;
  /** The number of a status read about to be sent. */
  nextRead(): number;
  /** The number of the last status read sent. */
  readsSent(): number;
};

export function useGuidedPauses(): GuidedPauses {
  const [outcomes, setOutcomes] = useState<ReadonlyMap<string, PauseOutcome>>(() => new Map());
  const [book] = useState(() => {
    const inFlight = new Set<string>();
    let sent = 0;
    return {
      update(key: string, next: (current: PauseOutcome) => PauseOutcome): void {
        setOutcomes((all) => {
          const current = all.get(key) ?? IDLE_PAUSE;
          const value = next(current);
          return value === current ? all : new Map(all).set(key, value);
        });
      },
      claim(key: string): boolean {
        if (inFlight.has(key)) {
          return false;
        }
        inFlight.add(key);
        return true;
      },
      release(key: string): void {
        inFlight.delete(key);
      },
      nextRead(): number {
        sent += 1;
        return sent;
      },
      readsSent(): number {
        return sent;
      },
    };
  });
  return useMemo(() => ({ outcomes, ...book }), [outcomes, book]);
}

/** A status read for this market that answered, and its number. */
type StatusReadAnswer = { read: number; entriesPaused: boolean; client: WatchClient };

/** A status read that says nothing about this market's new buys: it failed, or didn't name this run. */
type StatusReadMiss = { read: number; reason: string };

function unknownOutcomeMessage(reason: string): string {
  return (
    `${PAUSE_LABEL} outcome unknown: ${trimEnd(reason)}. ` +
    "Check the run to see whether new buys are paused before you press it again."
  );
}

/**
 * A confirmed pause waits for a read sent after it that says new buys are on;
 * a check waits for the first read sent after the press, whatever it says.
 */
function settleOnRead(
  current: PauseOutcome,
  answered: StatusReadAnswer | null,
  missed: StatusReadMiss | null,
): PauseOutcome {
  if (current.kind !== "paused" && current.kind !== "checking") {
    return current;
  }
  const fresh = answered !== null && answered.read > current.since ? answered : null;
  const freshMiss = missed !== null && missed.read > current.since ? missed : null;
  if (current.kind === "paused") {
    // New buys were resumed since (in Advanced, by Krell, in another tab):
    // "New buys paused." no longer holds.
    return fresh !== null && !fresh.entriesPaused ? IDLE_PAUSE : current;
  }
  if (freshMiss !== null && (fresh === null || freshMiss.read > fresh.read)) {
    return { kind: "unknown", message: unknownOutcomeMessage(freshMiss.reason) };
  }
  return fresh !== null ? IDLE_PAUSE : current;
}

type PauseNewBuysProps = {
  pauseEntries: NonNullable<WatchClient["pauseEntries"]>;
  market: GuidedMarket;
  /** This market's outcome, as GuidedRun keeps it. */
  outcome: PauseOutcome;
  pauses: Pick<GuidedPauses, "update" | "claim" | "release" | "readsSent">;
  /** The last status read for this market that answered since the facts mounted. */
  lastStatusRead: StatusReadAnswer | null;
  /** The engine confirmed the pause: tell the shell. */
  onConfirmed(): void;
};

/**
 * The run's Pause new buys, read the way the Advanced status panel reads it
 * (`StatusPanel`'s `runCommand`): no second request while one is in flight,
 * only `ok: true` is a pause, a refusal is the engine's own message, and a
 * thrown request is an unknown outcome that is never sent again on its own.
 *
 * It can be pressed only while the last outcome is settled (none yet, or a
 * refusal: the engine changed nothing) and a status read for this market,
 * since the facts mounted, says new buys are on; never from the runs row.
 * After a confirmation it stays disabled until a status read sent after it
 * says, for this market, that new buys are on. While a request is in flight
 * or its outcome is unknown it stays disabled; Check the run reads the
 * status once (no second check while that read is out), and the first read
 * sent after the press decides: one for this market settles it (on brings
 * Pause back, paused keeps it disabled), and one that fails or doesn't name
 * this run leaves the outcome unknown, with Check the run offered again. The
 * request finishes into GuidedRun's record even if these facts have
 * unmounted by then.
 */
function PauseNewBuys({
  pauseEntries,
  market,
  outcome,
  pauses,
  lastStatusRead,
  onConfirmed,
}: PauseNewBuysProps): JSX.Element {
  const ids = useId();
  const disclosureId = `${ids}-pause-disclosure`;
  const key = marketKey(market);
  const { update, claim, release, readsSent } = pauses;

  // Settled: nothing sent yet, or the engine refused and changed nothing.
  const settled = outcome.kind === "idle" || outcome.kind === "refused";
  const pressable = settled && lastStatusRead !== null && !lastStatusRead.entriesPaused;

  const pause = async (): Promise<void> => {
    if (!pressable || !claim(key)) {
      return;
    }
    update(key, () => ({ kind: "pending" }));
    try {
      let result: PaperCommandResult;
      try {
        result = await pauseEntries(market.venue, market.pair);
      } catch (reason) {
        update(key, () => ({ kind: "unknown", message: unknownOutcomeMessage(errorText(reason)) }));
        return;
      }
      if (result?.ok !== true) {
        update(key, () => ({ kind: "refused", message: summarizePaperCommandRefusal(PAUSE_LABEL, result).label }));
        return;
      }
      const since = readsSent();
      update(key, () => ({ kind: "paused", since }));
      onConfirmed();
    } finally {
      release(key);
    }
  };

  const checkRun = (): void => {
    if (outcome.kind !== "unknown") {
      return;
    }
    const since = readsSent();
    update(key, (current) => (current.kind === "unknown" ? { kind: "checking", since } : current));
  };

  return (
    <div className="kbot-guided-run__pause" data-testid="run-guided-pause">
      <button
        type="button"
        className="kbot-guided-run__pause-action"
        aria-describedby={disclosureId}
        disabled={!pressable}
        onClick={() => {
          void pause();
        }}
      >
        {outcome.kind === "pending" ? "Pausing…" : PAUSE_LABEL}
      </button>
      {/* The extra class goes first: the shell styles by the class ending (__hint, __error). */}
      <p className="kbot-guided-run__pause-note kbot-guided-run__hint" id={disclosureId}>
        {PAUSE_NEW_BUYS_DISCLOSURE}
      </p>
      {outcome.kind === "paused" ? (
        <p
          className="kbot-guided-run__pause-outcome kbot-guided-run__hint"
          role="status"
          data-testid="run-guided-pause-outcome"
        >
          New buys paused.
        </p>
      ) : null}
      {outcome.kind === "refused" || outcome.kind === "unknown" ? (
        <p
          className="kbot-guided-run__pause-outcome kbot-guided-run__error"
          role="alert"
          data-testid="run-guided-pause-outcome"
        >
          {outcome.message}
        </p>
      ) : null}
      {outcome.kind === "checking" ? (
        <p
          className="kbot-guided-run__pause-outcome kbot-guided-run__hint"
          role="status"
          data-testid="run-guided-pause-checking"
        >
          Checking the run…
        </p>
      ) : null}
      {outcome.kind === "unknown" || outcome.kind === "checking" ? (
        <button type="button" disabled={outcome.kind === "checking"} onClick={checkRun}>
          Check the run
        </button>
      ) : null}
    </div>
  );
}

export type WatchRunFactsProps = {
  client: WatchClient;
  market: GuidedMarket;
  /** The fleet row for this market, when the runs read has it. */
  row: FleetArmedDeployment | null;
  /** The strategy's label, when this screen armed it: a fallback for the drafts read. */
  label: string | null;
  /** What became of the limit this screen sent: a fallback for the engine's read. */
  lossLimit: LossLimitOutcome | null;
  /** The runnable strategies from the drafts read, which name the armed strategy. */
  strategies?: readonly PaperArmDraftSummary[] | null;
  loadTimeframe: LoadTimeframe;
  /** The status read says this market has no run going any more. */
  onGone(market: GuidedMarket): void;
  /** Fired after a pause the engine confirms, as the Advanced panel's `onStatusMutated`. */
  onStatusMutated?(): void;
  /** Pause new buys per market, kept by GuidedRun across remounts; without it, kept here. */
  pauses?: GuidedPauses;
};

type LossLimitRow = { text: string; caution: boolean };

export function WatchRunFacts({
  client,
  market,
  row,
  label,
  lossLimit,
  strategies = null,
  loadTimeframe,
  onGone,
  onStatusMutated,
  pauses: keptPauses,
}: WatchRunFactsProps): JSX.Element {
  const { venue, pair } = market;
  const select = useMemo<PaperStatusSelect>(() => ({ venue, pair }), [venue, pair]);
  const [readEpoch, setReadEpoch] = useState(0);
  const [status, setStatus] = useState<Read<PaperStatus>>(() =>
    client.getStatus ? { status: "loading" } : { status: "none" },
  );
  const [showFleetFallback, setShowFleetFallback] = useState(false);
  const [position, setPosition] = useState<Read<PaperPosition>>(() =>
    client.getPosition ? { status: "loading" } : { status: "none" },
  );
  const [chart, setChart] = useState<Read<PaperChart>>(() =>
    client.getChart ? { status: "loading" } : { status: "none" },
  );
  const [timeframe, setTimeframe] = useState<Read<string | null>>({ status: "loading" });
  const onGoneRef = useRef(onGone);
  onGoneRef.current = onGone;
  const onStatusMutatedRef = useRef(onStatusMutated);
  onStatusMutatedRef.current = onStatusMutated;
  const [lastStatusRead, setLastStatusRead] = useState<StatusReadAnswer | null>(null);
  const [lastStatusMiss, setLastStatusMiss] = useState<StatusReadMiss | null>(null);
  const { pauseEntries } = client;
  // Pause is offered only where its outcome can be read back.
  const canReadStatus = typeof client.getStatus === "function";
  const ownPauses = useGuidedPauses();
  const pauses = keptPauses ?? ownPauses;
  const { update: updatePause, nextRead } = pauses;
  const pauseKey = marketKey(select);
  const pauseOutcome = pauses.outcomes.get(pauseKey) ?? IDLE_PAUSE;
  /** The number of the last status read these facts sent. */
  const lastSentRead = useRef(0);

  // The Advanced panel's own health hook: one read now, then every 30 seconds.
  const health = usePaperHealth(client.getHealth ? (client as PaperClient) : undefined, select);

  useEffect(() => {
    let cancelled = false;
    // A re-read keeps the last value on screen until the new one lands.
    const { getStatus, getPosition, getChart } = client;
    if (getStatus) {
      const read = nextRead();
      lastSentRead.current = read;
      getStatus.call(client, select).then(
        (next) => {
          if (cancelled) return;
          setStatus({ status: "ready", value: next });
          const matches = forMarket(next, select);
          if (matches && next.mode === "paper" && typeof next.entries_paused === "boolean") {
            setLastStatusRead({ read, entriesPaused: next.entries_paused, client });
          } else {
            setLastStatusMiss({
              read,
              reason:
                next.armed !== true
                  ? `the status read says no run is armed on ${select.venue} ${select.pair}`
                  : matches
                    ? "the status read didn't confirm the paper run's entry setting"
                    : `the status read didn't name ${select.venue} ${select.pair}`,
            });
          }
          if (next.armed !== true) {
            onGoneRef.current({ venue: select.venue, pair: select.pair });
          }
        },
        (reason: unknown) => {
          if (cancelled) return;
          setStatus({ status: "failed", message: errorText(reason) });
          setLastStatusMiss({ read, reason: errorText(reason) });
        },
      );
      // Give an already resolved status priority over the runs row. Otherwise
      // the first paint can say On with Pause disabled or even flash the wrong
      // status. A pending read still shows the row without enabling Pause.
      queueMicrotask(() => {
        if (!cancelled) setShowFleetFallback(true);
      });
    }
    getPosition?.call(client, select).then(
      (next) => {
        if (!cancelled) setPosition({ status: "ready", value: next });
      },
      (reason: unknown) => {
        if (!cancelled) setPosition({ status: "failed", message: errorText(reason) });
      },
    );
    getChart?.call(client).then(
      (next) => {
        if (!cancelled) setChart({ status: "ready", value: next });
      },
      (reason: unknown) => {
        if (!cancelled) setChart({ status: "failed", message: errorText(reason) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [client, select, readEpoch, nextRead]);

  // Each status read that answers moves this market's pause outcome on.
  useEffect(() => {
    updatePause(pauseKey, (current) => settleOnRead(current, lastStatusRead, lastStatusMiss));
  }, [updatePause, pauseKey, lastStatusRead, lastStatusMiss]);

  // An outcome that waits for a read sent after it gets one: after a
  // confirmation, and for Check the run. A remount's first read already is.
  useEffect(() => {
    const waiting = pauseOutcome.kind === "paused" || pauseOutcome.kind === "checking";
    if (waiting && lastSentRead.current <= pauseOutcome.since) {
      setReadEpoch((epoch) => epoch + 1);
    }
  }, [pauseOutcome]);

  useEffect(() => {
    let cancelled = false;
    loadTimeframe(select).then(
      (next) => {
        if (!cancelled) setTimeframe({ status: "ready", value: next });
      },
      (reason: unknown) => {
        if (!cancelled) setTimeframe({ status: "failed", message: errorText(reason) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [loadTimeframe, select]);

  // A new market check may have changed the position and the P&L: read them
  // once more. The first health read only sets the baseline.
  const seenCheck = useRef<number | null | undefined>(undefined);
  useEffect(() => {
    if (health === null) {
      return;
    }
    const check = typeof health.last_check === "number" ? health.last_check : null;
    if (seenCheck.current === undefined) {
      seenCheck.current = check;
      return;
    }
    if (check !== seenCheck.current) {
      seenCheck.current = check;
      setReadEpoch((epoch) => epoch + 1);
    }
  }, [health]);

  // The run's daily loss limit and whether it holds new buys, read with the
  // status and again after each new market check.
  const lossRead = useDailyLossLimitRead(client, select, readEpoch);
  const lossValue = lossRead.status === "ready" && forMarket(lossRead.value, select) ? lossRead.value : null;
  const hold = lossLimitHold(lossValue, select);

  const statusValue = status.status === "ready" && forMarket(status.value, select) ? status.value : null;
  const packId = statusValue?.pack_id ?? row?.pack_id ?? null;
  const strategyLabel = engineStrategyLabel(strategies, packId, select) ?? label;
  const fleetPaused = status.status === "loading" && !showFleetFallback ? null : row?.entries_paused ?? null;
  const paused = statusValue === null ? fleetPaused :
    typeof statusValue.entries_paused === "boolean" ? statusValue.entries_paused : null;
  // The same client's confirmed setting stands during a background refresh.
  // A failed reply, incomplete status or client change cannot authorize a pause.
  const confirmed = statusValue?.mode === "paper" && statusValue.entries_paused === false &&
    lastStatusRead?.client === client ? lastStatusRead : null;
  // Advanced offers its controls only for a paper run; the status read
  // decides, and the runs row stands in until it answers.
  const paperRun = (statusValue?.mode ?? row?.mode) === "paper";

  // The engine's limit wins; what this screen sent explains a limit that isn't set.
  let lossLimitRow: LossLimitRow | null = null;
  if (lossValue !== null) {
    const notSet = (lossValue.daily_loss_limit_pct ?? null) === null;
    if (notSet && lossLimit?.kind === "refused") {
      lossLimitRow = { text: lossLimitText(lossLimit), caution: true };
    } else if (notSet && (lossLimit?.kind === "unknown" || lossLimit?.kind === "not-sent")) {
      lossLimitRow = { text: lossLimitText({ kind: "not-sent", pct: lossLimit.pct }), caution: true };
    } else {
      lossLimitRow = { text: engineLossLimitText(lossValue), caution: false };
    }
  } else if (lossLimit !== null) {
    lossLimitRow = { text: lossLimitText(lossLimit), caution: lossLimit.kind !== "set" };
  } else if (lossRead.status === "loading") {
    lossLimitRow = { text: "Reading…", caution: false };
  } else if (lossRead.status === "failed") {
    lossLimitRow = { text: `The daily loss limit couldn't be read: ${trimEnd(lossRead.message)}.`, caution: true };
  }

  const reading = "Reading…";
  const unreadable = (what: string, read: Read<unknown>): string =>
    read.status === "failed" ? `${what} couldn't be read: ${trimEnd(read.message)}.` : `${what} can't be read here.`;
  const strategyName = formatStrategyName(packId, strategyLabel);

  return (
    <>
      <dl className="kbot-guided-run__review kbot-guided-run__facts">
        <Fact id="strategy" term="Strategy">
          {strategyLabel !== null || packId !== null ? (
            packId !== null && strategyName === packId ? (
              // With no name but its slug, the slug is shown once, as the name.
              <span className="kbot-guided-run__mono">{packId}</span>
            ) : (
              <>
                {strategyName}
                <NameDetails strategyId={packId} testId="run-guided-watch-strategy-details" />
              </>
            )
          ) : status.status === "loading" ? (
            reading
          ) : (
            unreadable("The strategy", status)
          )}
        </Fact>
        <Fact id="market" term="Market">
          {marketText(market)}
          <NameDetails venue={market.venue} pair={market.pair} testId="run-guided-watch-market-details" />
        </Fact>
        <Fact id="timeframe" term="Timeframe">
          {timeframe.status === "loading"
            ? reading
            : timeframe.status === "ready"
              ? timeframe.value !== null
                ? `${timeframe.value}, ${timeframeWords(timeframe.value)}`
                : "not named by this strategy"
              : unreadable("The timeframe", timeframe)}
        </Fact>
        <Fact id="entries" term="New buys">
          {paused !== null
            ? lossRead.status === "loading"
              ? reading
              : lossRead.status === "failed"
                ? `${entriesText(paused, null).replace(/\.?$/, ".")} ${HOLD_NOT_READ}`
                : entriesText(paused, hold)
            : status.status === "loading"
              ? reading
              : unreadable("Whether new buys are on", status)}
        </Fact>
        <Fact id="last-check" term="Last market check">
          {!client.getHealth
            ? "Market checks can't be read here."
            : health === null
              ? reading
              : typeof health.last_check === "number"
                ? `${checkTimeText(health.last_check * 1000)}. ${paperHealthSentence(health)}`
                : paperHealthSentence(health)}
        </Fact>
        <Fact id="position" term="Position">
          {position.status === "ready" && forMarket(position.value, select) ? (
            <>
              <span title={exactWording(positionText(position.value), positionText(position.value, { exact: true }))}>
                {positionText(position.value)}
              </span>{" "}
              <EngineTag mode={position.value.mode} />
            </>
          ) : position.status === "loading" ? (
            reading
          ) : position.status === "ready" ? (
            "The position for this run can't be read here."
          ) : (
            unreadable("The position", position)
          )}
        </Fact>
        <Fact id="pnl" term="P&L">
          {chart.status === "ready" && forMarket(chart.value, select) ? (
            <>
              <span title={exactWording(pnlText(chart.value, pair), pnlText(chart.value, pair, { exact: true }))}>
                {pnlText(chart.value, pair)}
              </span>{" "}
              <EngineTag mode={chart.value.mode} />
            </>
          ) : chart.status === "loading" ? (
            reading
          ) : chart.status === "ready" ? (
            "The P&L for this run is in Advanced."
          ) : (
            unreadable("The P&L", chart)
          )}
        </Fact>
        {lossLimitRow !== null ? (
          <Fact id="loss-limit" term="Daily loss limit">
            <span className={lossLimitRow.caution ? "kbot-guided-run__caution" : undefined}>{lossLimitRow.text}</span>
          </Fact>
        ) : null}
      </dl>
      <NothingChecksRunNote health={health} className="kbot-guided-run__caution" linkClassName="kbot-guided-run__link" />
      <p className="kbot-guided-run__hint" data-testid="run-guided-watch-honesty">
        {PAPER_HONESTY}
      </p>
      {pauseEntries && canReadStatus && paperRun ? (
        <PauseNewBuys
          pauseEntries={(pauseVenue, pausePair) => pauseEntries.call(client, pauseVenue, pausePair)}
          market={market}
          outcome={pauseOutcome}
          pauses={pauses}
          lastStatusRead={confirmed}
          onConfirmed={() => {
            onStatusMutatedRef.current?.();
          }}
        />
      ) : null}
    </>
  );
}

/** A plain primary-button click with no modifier: one the page handles in place, not a new tab. */
export function plainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}

export type RunsListProps = {
  runs: readonly FleetArmedDeployment[];
  /**
   * The engine's drafts read, so each run is named by its saved strategy's
   * label as the watch facts name it; without it (not read yet, or the read
   * failed), by its id, since a runs row carries no label.
   */
  strategies?: readonly PaperArmDraftSummary[] | null;
  /** Reads each run's daily loss limit hold; without it each line reads only `entries_paused`. */
  client?: Partial<PaperDailyLossLimitClient>;
  /** Opens one run in Advanced without a reload; without it the link navigates. */
  onOpenRunInAdvanced?: (href: string, venue: string, pair: string) => void;
};

/** Several runs going, one line each, from `GET /api/v1/paper/fleet`. */
export function RunsList({ runs, client, strategies, onOpenRunInAdvanced }: RunsListProps): JSX.Element {
  const ids = useId();
  // One hold read per run, again with each runs read.
  const holds = useLossLimitHolds(client, runs, runs);
  return (
    <ul className="kbot-guided-run__runs" data-testid="run-guided-runs">
      {runs.map((run, index) => {
        const describedBy = `${ids}-run-${index}`;
        // Until the drafts read answers, or when it fails, the run's label is
        // unknown: the run reads by its slug, never by a starter's title a
        // person may have renamed.
        const name =
          strategies === null || strategies === undefined
            ? run.pack_id
            : formatStrategyName(run.pack_id, engineStrategyLabel(strategies, run.pack_id, run));
        // With no name but its slug, the slug is shown once, as the name.
        const slugOnly = name === run.pack_id;
        return (
          <li
            key={`${run.venue}-${run.pair}`}
            className="kbot-guided-run__run"
            data-testid={`run-guided-run-${run.venue}-${run.pair}`}
          >
            <div className="kbot-guided-run__run-name">
              <span className="kbot-guided-run__choice-text" id={describedBy}>
                <span className="kbot-guided-run__choice-title">{name}</span>
                <span className="kbot-guided-run__choice-detail">
                  {marketText(run)} · {runEntriesText(run.entries_paused, holds.get(marketKey(run)) ?? null)} ·{" "}
                  {run.last_tick_ts_ms !== null
                    ? `Last check ${checkTimeText(run.last_tick_ts_ms)}`
                    : "No market check yet"}
                </span>
              </span>
              <NameDetails
                strategyId={slugOnly ? null : run.pack_id}
                venue={run.venue}
                pair={run.pair}
                testId={`run-guided-run-details-${run.venue}-${run.pair}`}
              />
            </div>
            <a
              className="kbot-guided-run__link"
              href={run.detail_href}
              aria-describedby={describedBy}
              onClick={(event) => {
                if (onOpenRunInAdvanced && plainClick(event)) {
                  event.preventDefault();
                  onOpenRunInAdvanced(run.detail_href, run.venue, run.pair);
                }
              }}
            >
              Watch in Advanced
            </a>
          </li>
        );
      })}
    </ul>
  );
}
