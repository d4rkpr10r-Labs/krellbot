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
 * polls on its own, and nothing here pauses, resumes or stops a run:
 * Advanced keeps those.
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
  PaperDailyLossLimitClient,
  PaperPosition,
  PaperStatus,
  PaperStatusSelect,
} from "../paper/client";
import { lossLimitHold, marketKey, useDailyLossLimitRead, useLossLimitHolds } from "../paper/entriesHold";
import { NothingChecksRunNote, paperHealthSentence, usePaperHealth } from "../paper/paperHealth";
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
  Pick<PaperClient, "getStatus" | "getHealth" | "getPosition" | "getChart" | "getDailyLossLimit">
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
}: WatchRunFactsProps): JSX.Element {
  const { venue, pair } = market;
  const select = useMemo<PaperStatusSelect>(() => ({ venue, pair }), [venue, pair]);
  const [readEpoch, setReadEpoch] = useState(0);
  const [status, setStatus] = useState<Read<PaperStatus>>(() =>
    client.getStatus ? { status: "loading" } : { status: "none" },
  );
  const [position, setPosition] = useState<Read<PaperPosition>>(() =>
    client.getPosition ? { status: "loading" } : { status: "none" },
  );
  const [chart, setChart] = useState<Read<PaperChart>>(() =>
    client.getChart ? { status: "loading" } : { status: "none" },
  );
  const [timeframe, setTimeframe] = useState<Read<string | null>>({ status: "loading" });
  const onGoneRef = useRef(onGone);
  onGoneRef.current = onGone;

  // The Advanced panel's own health hook: one read now, then every 30 seconds.
  const health = usePaperHealth(client.getHealth ? (client as PaperClient) : undefined, select);

  useEffect(() => {
    let cancelled = false;
    // A re-read keeps the last value on screen until the new one lands.
    const { getStatus, getPosition, getChart } = client;
    getStatus?.call(client, select).then(
      (next) => {
        if (cancelled) return;
        setStatus({ status: "ready", value: next });
        if (next.armed !== true) {
          onGoneRef.current({ venue: select.venue, pair: select.pair });
        }
      },
      (reason: unknown) => {
        if (!cancelled) setStatus({ status: "failed", message: errorText(reason) });
      },
    );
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
  }, [client, select, readEpoch]);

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
  const paused =
    statusValue !== null ? statusValue.entries_paused === true : row !== null ? row.entries_paused : null;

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

  return (
    <>
      <dl className="kbot-guided-run__review kbot-guided-run__facts">
        <Fact id="strategy" term="Strategy">
          {strategyLabel !== null ? (
            <>
              {strategyLabel}
              {packId !== null ? <span className="kbot-guided-run__choice-detail"> {packId}</span> : null}
            </>
          ) : packId !== null ? (
            <span className="kbot-guided-run__mono">{packId}</span>
          ) : status.status === "loading" ? (
            reading
          ) : (
            unreadable("The strategy", status)
          )}
        </Fact>
        <Fact id="market" term="Market">
          {marketText(market)}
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
    </>
  );
}

function plainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}

export type RunsListProps = {
  runs: readonly FleetArmedDeployment[];
  /** Reads each run's daily loss limit hold; without it each line reads only `entries_paused`. */
  client?: Partial<PaperDailyLossLimitClient>;
  /** Opens one run in Advanced without a reload; without it the link navigates. */
  onOpenRunInAdvanced?: (href: string, venue: string, pair: string) => void;
};

/** Several runs going, one line each, from `GET /api/v1/paper/fleet`. */
export function RunsList({ runs, client, onOpenRunInAdvanced }: RunsListProps): JSX.Element {
  const ids = useId();
  // One hold read per run, again with each runs read.
  const holds = useLossLimitHolds(client, runs, runs);
  return (
    <ul className="kbot-guided-run__runs" data-testid="run-guided-runs">
      {runs.map((run, index) => {
        const describedBy = `${ids}-run-${index}`;
        return (
          <li
            key={`${run.venue}-${run.pair}`}
            className="kbot-guided-run__run"
            data-testid={`run-guided-run-${run.venue}-${run.pair}`}
          >
            <span className="kbot-guided-run__choice-text" id={describedBy}>
              <span className="kbot-guided-run__choice-title">{run.pack_id}</span>
              <span className="kbot-guided-run__choice-detail">
                {marketText(run)} · {runEntriesText(run.entries_paused, holds.get(marketKey(run)) ?? null)} ·{" "}
                {run.last_tick_ts_ms !== null
                  ? `Last check ${checkTimeText(run.last_tick_ts_ms)}`
                  : "No market check yet"}
              </span>
            </span>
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
