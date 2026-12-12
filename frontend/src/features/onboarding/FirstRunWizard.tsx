/**
 * Full-screen Krell first-run wizard (KRELL-SIGNAL-20261010).
 *
 * ≤5 steps; one visual; ≤1 short sentence; one big sage CTA; quiet Skip
 * setup after welcome until the paper run starts; persist complete/skip so
 * users are never re-trapped. Once the paper run has started (status) and
 * on the win screen, only the way forward is offered, with no Skip setup.
 * When strategy and paper clients are passed (the App gate does), step 2
 * saves a free starter, step 3 arms paper only, and step 4 quotes real
 * paper status. Without those clients the shell still walks the steps.
 * The win screen is the celebration: completing it consumes the shell
 * toast so the workspace stays quiet. Its primary, Open Krellbot, only
 * completes; its secondary, Show me around, completes and hands over to the
 * setup tour (`onShowMeAround`). Krell is the one guide, so the tour never
 * starts by itself (M41.1).
 *
 * Recovery (KQ-04): after a lost arm response, Check status advances only
 * when the chosen venue and pair show this revision's paper arm, and a
 * Start that follows it checks first. A refused repeat of that revision
 * reads as already running. Neither path sends a second arm for a run
 * that exists. A failed loopback session is retried on the next action.
 *
 * Assumptions (F11): the status step's card states what the paper run
 * assumes, each value read from `GET /api/v1/paper/assumptions` for the
 * chosen venue and pair: the taker fee, the slippage, the decision
 * timeframe, the stop rule and the pretend balance. A value the backend
 * does not give reads 'unavailable'. The fee and the timeframe are said in
 * plain words ("Fee: 0.40% per trade", "finished hourly price bars"); the
 * exact basis points, the research fee-model label and the timeframe stay
 * in the card's Details.
 *
 * Holds still (M41.13): the card keeps one size on every step and fits the
 * viewport. The step's content scrolls inside it (`WizardScrollBody`, with
 * a fade at an edge while more is out of sight) and its actions stay in a
 * row at the card's foot, so the primary is on screen without scrolling.
 * The status step's honesty line leads its assumptions card, so it is on
 * screen before any figure. Tab stays inside the wizard
 * (`wizardFocusTrap`). The choose step's tiles
 * name their action ("Try Dual moving average") and recommend one for a
 * first run. The win step recaps what is armed on paper, read from paper
 * status for the chosen market, and claims nothing that read does not show.
 * It never says the run is trading. Paper health for that market decides the
 * rest: with the hourly check off the recap says the run is "not checking
 * automatically" and the step shows the Scheduler note; with it on and no
 * check yet, "waiting for the first market check"; otherwise nothing more.
 *
 * The hourly check (M41.12, owner decision 3): the Start step shows a box,
 * ticked by default, "Check the market every hour while this computer is on
 * (adds a background task to this computer)". It names no way to turn the
 * check off, as Settings and the API have none yet. Once the run has
 * started (or Check status finds it started), a ticked box turns on the
 * existing scheduler through `/api/v1/scheduler*`: it reads it, installs it
 * when not installed and enables it when not enabled, then shows the run. A
 * run that did not start gets none. Unticked, Start only starts the run. A
 * turn-on that fails is said plainly on the status step, which also keeps
 * saying nothing checks the run while paper health says so; with the check
 * on, the status sentence says when the first market check will be. An
 * install that installs but reports an error (`heartbeat_install_failed`:
 * the missed-check alerts weren't set up) is kept before the enable clears
 * the engine's record of it, and said on the status step with its code,
 * beside the next check time; so is that code whenever a read finds the
 * check installed with it. An install or enable whose reply is lost is
 * followed by a second read, and the check counts as on only when that
 * read says it is installed and enabled. After a lost install reply the
 * wizard doesn't turn the check on, so a task the read finds added is said
 * to be added but not turned on.
 *
 * Meet Krell (M38.19): the welcome step's secondary choice opens the
 * connect wizard (M39.11) in the wizard frame. Only Finish, which leaves the
 * new connection active and usable (`onConnected`), marks the wizard
 * complete and calls `onMeetKrell`; the App gate then opens the Krell tab,
 * whose own start says the opening. The connect wizard's Skip, Back to
 * welcome, or a check that fails leaves the wizard state as it was, and an
 * answer that arrives after Back is ignored, even once Meet Krell is open
 * again (each open has its own token). The connect wizard removes any
 * connection it stored but did not finish.
 */
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
} from "react";
import { releaseCopy } from "../../release/releaseCopy";
import { useReleasePolicy } from "../../release/ReleasePolicyProvider";
import { getCsrf } from "../../session";
import type {
  PaperClient,
  PaperCommandResult,
  PaperStatus,
  PaperStatusSelect,
} from "../paper/client";
import { paperMarketAvailability } from "../paper/marketAvailability";
import {
  nothingChecksRun,
  paperHealthSentence,
  usePaperHealth,
  type PaperHealth,
} from "../paper/paperHealth";
import { ConnectWizard } from "../ai-connect/ConnectWizard";
import {
  createHttpClient as createOperationsHttpClient,
  type SchedulerStatus,
} from "../operations/client";
import type { StrategyClient } from "../strategies/client";
import {
  CONSUMER_STARTER_CARD_ORDER,
  CONSUMER_STARTER_CARDS,
} from "../strategies/consumerStarterCopy";
import {
  fetchStarters,
  type StarterCatalogue,
  type StarterExample,
} from "../strategies/StarterPicker.client";
import {
  FIRST_RUN_WIZARD_STORAGE_KEY,
  isFirstRunWizardDismissed,
  readFirstRunWizardState,
  writeFirstRunWizardState,
  type FirstRunWizardPersisted,
  type FirstRunWizardStepId,
} from "./firstRunWizardPersistence";
import { markFirstWinCelebrateShown } from "./firstWinCelebratePersistence";
import { FirstRunSchedulerNote, HEARTBEAT_INSTALL_FAILED, type HourlyCheckFailure } from "./FirstRunSchedulerNote";
import { WIZARD_STEP_VISUALS } from "./wizardAssets";
import { keepTabInside } from "./wizardFocusTrap";
import { WizardScrollBody } from "./WizardScrollBody";
import "./FirstRunWizard.signal.css";

export type FirstRunWizardStep = {
  id: FirstRunWizardStepId;
  sentence: string;
  /**
   * The step's one filled button. The choose step has none: each starter
   * tile carries its own "Try <starter>" button.
   */
  primaryLabel?: string;
};

export const DEFAULT_FIRST_RUN_WIZARD_STEPS: ReadonlyArray<FirstRunWizardStep> =
  [
    {
      id: "welcome",
      sentence:
        "Let’s set up a pretend trading bot on this computer — no real money.",
      primaryLabel: "Let’s go",
    },
    {
      id: "choose",
      sentence: "Pick one free strategy to try.",
    },
    {
      id: "start_paper",
      sentence:
        "Start it with pretend money so you can see how it behaves.",
      primaryLabel: "Start paper run",
    },
    {
      id: "status",
      sentence:
        "It’s running on this computer (paper only — not live trading).",
      primaryLabel: "Looks good",
    },
    {
      id: "win",
      sentence: "You’re set. Here’s your workspace.",
      primaryLabel: "Open Krellbot",
    },
  ];

/** Same initial paper-arm defaults as the Run panel. Paper mode only. */
const WIZARD_MARKETS = { kraken: "XXBTZUSD", coinbase: "BTC-USD" } as const;
const WIZARD_PAPER_BALANCE = "1000";

/**
 * The Start step's hourly check (owner decision 3). It says plainly that it
 * adds a background task and names no way to turn it off: Settings and the
 * API have none yet (the owner's choice in M41.12).
 */
export const HOURLY_CHECK_LABEL =
  "Check the market every hour while this computer is on (adds a background task to this computer)";

/** The scheduler routes the hourly check uses (`/api/v1/scheduler*`). */
export type HourlyCheckClient = {
  getScheduler(): Promise<SchedulerStatus>;
  installScheduler(): Promise<SchedulerStatus>;
  enableScheduler(): Promise<SchedulerStatus>;
};

/**
 * What turning the hourly check on came to: on (installed and enabled), or
 * failed, with why. Either keeps `installError`: the engine's `last_error`
 * from an install that did install, such as `heartbeat_install_failed`
 * (the tick's units are in, the missed-check alerts' aren't). It is kept
 * from the install's answer, or from any read that shows the check
 * installed with `heartbeat_install_failed`, because a successful enable
 * clears the engine's record of it.
 */
type HourlyCheckOutcome =
  | { kind: "on"; installError: string | null }
  | { kind: "failed"; failure: HourlyCheckFailure; installError: string | null };

/** The Operations client's scheduler routes, for the App's wizard. */
function defaultHourlyCheckClient(): HourlyCheckClient | null {
  const operations = createOperationsHttpClient();
  const { getScheduler, installScheduler, enableScheduler } = operations;
  if (!getScheduler || !installScheduler || !enableScheduler) {
    return null;
  }
  return {
    getScheduler: () => getScheduler.call(operations),
    installScheduler: () => installScheduler.call(operations),
    enableScheduler: () => enableScheduler.call(operations),
  };
}

/**
 * Where turning the hourly check on stopped, in plain words. The engine's
 * code or the error's own text follows them on the status step.
 */
const HOURLY_CHECK_UNREAD = "Krellbot couldn't tell whether it was already on";
const HOURLY_CHECK_NOT_INSTALLED = "the background task wasn't installed";
const HOURLY_CHECK_NOT_ENABLED = "the background task wasn't turned on";
const HOURLY_CHECK_INSTALL_REQUEST_FAILED = "the request to add its background task failed";
/** An install request that failed, though a second read found its task added. */
const HOURLY_CHECK_ADDED_NOT_ON = "its background task was added but not turned on";
const HOURLY_CHECK_ENABLE_REQUEST_FAILED = "the request to turn its background task on failed";
/** Why a container scheduler that went quiet isn't on; the fix is outside the app. */
const CONTAINER_STOPPED = "the scheduler container has stopped checking; restart it";
const NO_SCHEDULER_ROUTES = "this build can't turn it on";

function hourlyCheckFailed(
  said: string,
  detail: string | null,
  installError: string | null,
): HourlyCheckOutcome {
  return { kind: "failed", failure: { said, detail }, installError };
}

/**
 * `heartbeat_install_failed` when `status` says the hourly check is
 * installed with it, else null. Only an install writes that code, and an
 * enable or another install replaces it, so a read or answer that shows it
 * says the missed-check alerts still aren't set up.
 */
function heartbeatInstallFailure(status: SchedulerStatus): string | null {
  return status.installed && status.last_error === HEARTBEAT_INSTALL_FAILED ? HEARTBEAT_INSTALL_FAILED : null;
}

/**
 * Turn on the existing scheduler: read it, install it when it isn't
 * installed, enable it when it isn't enabled. A scheduler already on (an OS
 * one, or a container's) is left alone. A container scheduler is never
 * installed or enabled from here, as Operations' Scheduler panel offers
 * neither for it: one that stopped is a failure that says to restart it.
 * Only installed and enabled is on; anything else is a failure with the
 * engine's reason when it gives one.
 *
 * An install that installs but reports an error is kept and the enable
 * still goes ahead. Any read that shows the check installed with
 * `heartbeat_install_failed` keeps that code too, the first read included,
 * even when it says the check is already on; no other code a read shows is
 * kept. An install or enable request that throws may still have done its
 * work (its reply was lost), so the scheduler is read again: on is on, and
 * anything else, or a read that fails too, is the request's own failure.
 * After an install request that threw, the check isn't turned on from
 * here: a task the second read finds added is said to be added but not
 * turned on.
 */
async function turnOnHourlyCheck(client: HourlyCheckClient): Promise<HourlyCheckOutcome> {
  let status: SchedulerStatus;
  try {
    status = await client.getScheduler();
  } catch (reason) {
    return hourlyCheckFailed(HOURLY_CHECK_UNREAD, errorText(reason), null);
  }
  // A read keeps the heartbeat's failure that an earlier install left,
  // even when it says the check is already on. Only that code: any other
  // error a read shows may be an earlier enable's.
  let installError = heartbeatInstallFailure(status);
  if (status.installed && status.enabled) {
    return { kind: "on", installError };
  }
  if (status.kind === "container") {
    return hourlyCheckFailed(CONTAINER_STOPPED, null, null);
  }
  /**
   * After a request that threw: read again. On is on. Otherwise the
   * request's own failure stands, said as `said`, or as `saidIfAdded` when
   * the read finds the task added.
   */
  const readAgain = async (reason: unknown, said: string, saidIfAdded: string): Promise<HourlyCheckOutcome> => {
    let added = false;
    try {
      const again = await client.getScheduler();
      installError = heartbeatInstallFailure(again) ?? installError;
      if (again.installed && again.enabled) {
        return { kind: "on", installError };
      }
      added = again.installed;
    } catch {
      // The second read failed too: the request's own failure stands.
    }
    return hourlyCheckFailed(added ? saidIfAdded : said, errorText(reason), installError);
  };
  if (!status.installed) {
    try {
      status = await client.installScheduler();
    } catch (reason) {
      // A task the second read finds added isn't turned on from here.
      return readAgain(reason, HOURLY_CHECK_INSTALL_REQUEST_FAILED, HOURLY_CHECK_ADDED_NOT_ON);
    }
    if (!status.installed) {
      return hourlyCheckFailed(HOURLY_CHECK_NOT_INSTALLED, status.last_error, null);
    }
    // Unlike a read's, the install's own answer is kept whatever its error:
    // it is this install's, `heartbeat_install_failed` included.
    installError = status.last_error?.trim() ? status.last_error : null;
  }
  if (!status.enabled) {
    try {
      status = await client.enableScheduler();
    } catch (reason) {
      return readAgain(reason, HOURLY_CHECK_ENABLE_REQUEST_FAILED, HOURLY_CHECK_ENABLE_REQUEST_FAILED);
    }
    if (!status.installed || !status.enabled) {
      return hourlyCheckFailed(HOURLY_CHECK_NOT_ENABLED, status.last_error, installError);
    }
  }
  return { kind: "on", installError };
}

/** The status chip in the paper-only build; the release copy has both forms. */
export const WIZARD_LIVE_TRADING_UNAVAILABLE = releaseCopy(true).wizardLiveChip;

const MEET_KRELL_LABEL = "Meet Krell (connect your AI)";
const MEET_KRELL_SENTENCE = "Connect your own AI model to meet Krell.";

/** A stop rule as `GET /api/v1/paper/assumptions` serves it. */
export type PaperAssumptionsStop =
  | { type: "pct"; pct: string }
  | { type: "atr"; len: number; mult: string };

/**
 * What the paper engine assumes for one venue and pair, as
 * `GET /api/v1/paper/assumptions` serves it. Decimal values stay exact
 * strings. `null` is a value the backend does not give.
 */
export type PaperAssumptions = {
  fee_model: string | null;
  fee_bps: number | null;
  slippage_bps: number | null;
  timeframe: string | null;
  stop: PaperAssumptionsStop | null;
  starting_cash: string | null;
  quote: string | null;
};

const DECIMAL_TEXT = /^\d+(\.\d+)?$/;
const ASSET_TEXT = /^[A-Za-z0-9]{1,12}$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function textOrNull(value: unknown, pattern?: RegExp): string | null {
  if (typeof value !== "string" || value.length === 0) {
    return null;
  }
  return pattern === undefined || pattern.test(value) ? value : null;
}

function bpsOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : null;
}

function stopOrNull(value: unknown): PaperAssumptionsStop | null {
  if (!isRecord(value)) {
    return null;
  }
  if (value.type === "pct") {
    const pct = textOrNull(value.pct, DECIMAL_TEXT);
    return pct === null ? null : { type: "pct", pct };
  }
  if (value.type === "atr") {
    const mult = textOrNull(value.mult, DECIMAL_TEXT);
    const len = value.len;
    return mult !== null &&
      typeof len === "number" &&
      Number.isSafeInteger(len) &&
      len > 0
      ? { type: "atr", len, mult }
      : null;
  }
  return null;
}

/** Keep only well-formed values; anything else becomes `null`. */
export function adaptPaperAssumptions(raw: unknown): PaperAssumptions {
  const body = isRecord(raw) ? raw : {};
  return {
    fee_model: textOrNull(body.fee_model),
    fee_bps: bpsOrNull(body.fee_bps),
    slippage_bps: bpsOrNull(body.slippage_bps),
    timeframe: textOrNull(body.timeframe),
    stop: stopOrNull(body.stop),
    starting_cash: textOrNull(body.starting_cash, DECIMAL_TEXT),
    quote: textOrNull(body.quote, ASSET_TEXT),
  };
}

/**
 * Read `GET /api/v1/paper/assumptions` for one venue and pair with the
 * loopback session (cookie + CSRF header). Throws on any non-2xx answer.
 */
export async function fetchPaperAssumptions(
  select: PaperStatusSelect,
): Promise<PaperAssumptions> {
  const params = new URLSearchParams({ venue: select.venue, pair: select.pair });
  const response = await fetch(`/api/v1/paper/assumptions?${params.toString()}`, {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    throw new Error(`paper assumptions failed: ${response.status}`);
  }
  return adaptPaperAssumptions(await response.json());
}

type WizardAssumptionsPhase =
  | { kind: "loading" }
  | { kind: "unavailable" }
  | { kind: "ready"; assumptions: PaperAssumptions };

const ASSUMPTION_UNAVAILABLE = "unavailable";

export const WIZARD_PAPER_HONESTY =
  "Paper results are not evidence of live returns.";

/** Where to go next. Each names a real workspace view or control. */
export const WIZARD_NEXT_ACTIONS: ReadonlyArray<string> = [
  "Open Run to see each market check and any simulated fill.",
  "Use Pause new buys in Run to stop new entries. Exits and the stop keep running.",
  "Try the strategy on past candles in Research.",
];

/** How often decisions are made, and the price bars they wait for. */
const DECISION_CADENCE: ReadonlyMap<string, { cadence: string; bars: string }> =
  new Map([
    ["1h", { cadence: "Hourly", bars: "hourly" }],
    ["4h", { cadence: "Every 4 hours", bars: "4-hour" }],
    ["1d", { cadence: "Daily", bars: "daily" }],
  ]);

const STOP_TAIL =
  "below the close of the candle that signals the buy, then only raised, never lowered";

/**
 * Whole basis points as an exact percent string, by integer division:
 * 40 → "0.40", 1234 → "12.34". No floating point touches the figure.
 */
function bpsPercent(bps: number): string {
  return `${Math.floor(bps / 100)}.${String(bps % 100).padStart(2, "0")}`;
}

/** Whole basis points as exact text, with the same figure in percent. */
function bpsText(bps: number): string {
  return `${bps} bps (${bpsPercent(bps)}%)`;
}

function groupedDecimal(text: string): string {
  const [whole = "", fraction] = text.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return fraction === undefined ? grouped : `${grouped}.${fraction}`;
}

type AssumptionRow = { id: string; label: string; value: string };

function assumptionRows(phase: WizardAssumptionsPhase): AssumptionRow[] {
  const labels: Array<[string, string]> = [
    ["fee", "Fee"],
    ["slippage", "Slippage"],
    ["decisions", "Decisions"],
    ["stop", "Stop"],
    ["balance", "Pretend balance"],
  ];
  if (phase.kind !== "ready") {
    const value = phase.kind === "loading" ? "Checking…" : ASSUMPTION_UNAVAILABLE;
    return labels.map(([id, label]) => ({ id, label, value }));
  }
  const a = phase.assumptions;
  const cadence = a.timeframe === null ? undefined : DECISION_CADENCE.get(a.timeframe);
  const values: Record<string, string> = {
    fee:
      a.fee_bps === null
        ? ASSUMPTION_UNAVAILABLE
        : `${bpsPercent(a.fee_bps)}% per trade`,
    slippage:
      a.slippage_bps === null
        ? ASSUMPTION_UNAVAILABLE
        : `${bpsText(a.slippage_bps)} against each simulated fill`,
    decisions:
      cadence === undefined
        ? ASSUMPTION_UNAVAILABLE
        : `${cadence.cadence}, on finished ${cadence.bars} price bars only`,
    stop:
      a.stop === null
        ? ASSUMPTION_UNAVAILABLE
        : a.stop.type === "pct"
          ? `${a.stop.pct}% ${STOP_TAIL}`
          : `${a.stop.mult} × the ${a.stop.len}-candle average true range ${STOP_TAIL}`,
    balance:
      a.starting_cash === null
        ? ASSUMPTION_UNAVAILABLE
        : a.quote === null
          ? groupedDecimal(a.starting_cash)
          : `${groupedDecimal(a.starting_cash)} ${a.quote}`,
  };
  return labels.map(([id, label]) => ({
    id,
    label,
    value: values[id] ?? ASSUMPTION_UNAVAILABLE,
  }));
}

/**
 * The exact values behind the plain words, for the card's Details: the fee
 * in basis points with the research fee-model label, and the timeframe as
 * the backend serves it.
 */
function assumptionDetailRows(phase: WizardAssumptionsPhase): AssumptionRow[] {
  const labels: Array<[string, string]> = [
    ["fee", "Fee"],
    ["timeframe", "Timeframe"],
  ];
  if (phase.kind !== "ready") {
    const value = phase.kind === "loading" ? "Checking…" : ASSUMPTION_UNAVAILABLE;
    return labels.map(([id, label]) => ({ id, label, value }));
  }
  const a = phase.assumptions;
  const values: Record<string, string> = {
    fee:
      a.fee_bps === null
        ? ASSUMPTION_UNAVAILABLE
        : a.fee_model === null
          ? `${a.fee_bps} bps`
          : `${a.fee_bps} bps · ${a.fee_model}`,
    timeframe: a.timeframe ?? ASSUMPTION_UNAVAILABLE,
  };
  return labels.map(([id, label]) => ({
    id,
    label,
    value: values[id] ?? ASSUMPTION_UNAVAILABLE,
  }));
}

export type WizardStatusPhase =
  | { kind: "loading" }
  | { kind: "unavailable" }
  | { kind: "ready"; status: PaperStatus };

export type WizardStatusChipKind =
  | "checking"
  | "running"
  | "waiting"
  | "not-running"
  | "unavailable"
  | "live-blocked";

export type FirstRunWizardProps = {
  storageKey?: string;
  steps?: ReadonlyArray<FirstRunWizardStep>;
  /**
   * When true, show even if persisted as skipped (tests / explicit resume).
   * Completed stays hidden unless forceShow is set.
   */
  forceShow?: boolean;
  onStepChange?: (stepId: FirstRunWizardStepId) => void;
  onSkip?: () => void;
  onComplete?: () => void;
  /**
   * Fired, in place of `onComplete`, when the win step's "Show me around"
   * completes the wizard. The App gate arms the setup tour.
   */
  onShowMeAround?: () => void;
  /**
   * Fired after Meet Krell connected a usable, active model and the wizard
   * was marked complete. The App gate opens the Krell tab.
   */
  onMeetKrell?: () => void;
  /**
   * Fired when the step primary is pressed. Return false to keep the step.
   */
  onPrimaryAction?: (stepId: FirstRunWizardStepId) => boolean | void;
  /**
   * Fired when a starter tile's "Try <starter>" button is pressed on the
   * choose step.
   * Return false to keep the choose step.
   */
  onSelectStarter?: (starterId: string) => boolean | void;
  /**
   * When this value changes, re-read persisted wizard state.
   */
  syncKey?: number | string;
  /** Existing strategy draft client. Omit to keep the choose step local. */
  strategyClient?: StrategyClient;
  /** Catalogue loader. Defaults to the session starter fetch when saving. */
  loadStarters?: () => Promise<StarterCatalogue>;
  /** Existing paper client. Omit to advance Start paper run without arming. */
  paperClient?: PaperClient;
  /**
   * The scheduler routes Start uses to turn on the hourly check. Defaults to
   * `/api/v1/scheduler*` when a paper client is passed.
   */
  schedulerClient?: HourlyCheckClient;
  /**
   * Loopback session started by App. Real starter and paper calls wait
   * for it so a fast Try click is not refused with 403.
   */
  sessionReady?: Promise<boolean>;
  /**
   * Starts the loopback session again after `sessionReady` resolved
   * false. The next action calls it before any request, keeping the
   * chosen starter and venue. Omit to keep the reopen instruction.
   */
  retrySession?: () => Promise<boolean>;
  /**
   * Reads what the paper run assumes for the chosen venue and pair.
   * Defaults to `GET /api/v1/paper/assumptions` when a paper client is
   * passed.
   */
  loadPaperAssumptions?: (select: PaperStatusSelect) => Promise<PaperAssumptions>;
};

function stepIndexOf(
  steps: ReadonlyArray<FirstRunWizardStep>,
  stepId: FirstRunWizardStepId,
): number {
  const index = steps.findIndex((step) => step.id === stepId);
  return index < 0 ? 0 : index;
}

function persisted(
  status: FirstRunWizardPersisted["status"],
  stepId: FirstRunWizardStepId,
  selectedStarterId: string | null,
  revisionId?: string,
): FirstRunWizardPersisted {
  const next: FirstRunWizardPersisted = {
    status,
    stepId,
    selectedStarterId,
  };
  if (typeof revisionId === "string" && revisionId.length > 0) {
    next.revisionId = revisionId;
  }
  return next;
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/**
 * One honest sentence from a real paper status read. Never invents P&L
 * and never calls an unconfirmed or non-paper arm "running". What it says
 * about a non-paper arm follows the release (paper-only unless told).
 */
export function honestWizardStatusSentence(
  phase: WizardStatusPhase,
  paperOnly = true,
): string {
  if (phase.kind === "loading") {
    return "Checking this computer…";
  }
  if (phase.kind === "unavailable") {
    return "Paper status unavailable.";
  }
  const status = phase.status;
  if (status.armed === true && status.mode === "paper") {
    if (status.entries_paused === true) {
      return "Waiting on this computer (paper only — not live trading).";
    }
    return "It’s running on this computer (paper only — not live trading).";
  }
  if (status.armed === true) {
    return releaseCopy(paperOnly).wizardNotPaperSentence;
  }
  return "Not running on this computer yet.";
}

export function wizardStatusChipKind(
  phase: WizardStatusPhase,
): WizardStatusChipKind {
  if (phase.kind === "loading") {
    return "checking";
  }
  if (phase.kind === "unavailable") {
    return "unavailable";
  }
  const status = phase.status;
  if (status.armed === true && status.mode === "paper") {
    return status.entries_paused === true ? "waiting" : "running";
  }
  if (status.armed === true) {
    return "live-blocked";
  }
  return "not-running";
}

async function validateStarter(
  strategyClient: StrategyClient,
  loadStarters: () => Promise<StarterCatalogue>,
  starterId: string,
  venue: keyof typeof WIZARD_MARKETS,
): Promise<{ revisionId: string } | { message: string }> {
  let catalogue: StarterCatalogue;
  try {
    catalogue = await loadStarters();
  } catch (error) {
    return { message: `Could not save that strategy: ${errorText(error)}` };
  }
  const example: StarterExample | undefined = catalogue.examples.find(
    (row) => row.id === starterId,
  );
  if (!example) {
    return { message: "That free strategy is not available." };
  }
  try {
    const created = await strategyClient.create({
      ...example.pack,
      markets: [{ venue, pair: WIZARD_MARKETS[venue] }],
    });
    const validated = await strategyClient.validate(created.revision_id);
    if (validated.state !== "validated" && validated.state !== "deployed") {
      const detail =
        validated.errors
          .map((error) => error.message)
          .filter((message) => message.length > 0)
          .join("; ") || `validation left state ${validated.state}`;
      return { message: `Could not save that strategy: ${detail}` };
    }
    return { revisionId: validated.revision_id };
  } catch (error) {
    return { message: `Could not save that strategy: ${errorText(error)}` };
  }
}

function armRefusal(result: PaperCommandResult | null | undefined): string {
  const message = result?.message;
  if (typeof message === "string" && message.length > 0) {
    return message;
  }
  return "Start paper run refused";
}

type WizardVenue = keyof typeof WIZARD_MARKETS;

const WIZARD_VENUE_LABELS: Record<WizardVenue, string> = {
  kraken: "Kraken",
  coinbase: "Coinbase",
};

/** Both wizard markets are BTC/USD; each venue has its own symbol for it. */
const WIZARD_PAIR_LABEL = "BTC/USD";

function marketLabel(venue: WizardVenue): string {
  return `${WIZARD_VENUE_LABELS[venue]} · ${WIZARD_PAIR_LABEL}`;
}

/** The starter the choose step recommends for a first run. */
const RECOMMENDED_STARTER_ID = "starter-dual-ma-crossover";
const RECOMMENDED_LABEL = "Recommended for a first run";
const RECOMMENDED_NOTE_ID = "kbot-first-run-wizard-recommended";

function starterTitle(packId: string | undefined): string | null {
  if (
    typeof packId !== "string" ||
    !Object.prototype.hasOwnProperty.call(CONSUMER_STARTER_CARDS, packId)
  ) {
    return null;
  }
  return CONSUMER_STARTER_CARDS[packId]?.title ?? null;
}

/** What the win step's paper status read confirms is armed. */
type WinRecapRun = {
  title: string;
  venue: WizardVenue;
  entriesPaused: boolean;
};

/**
 * The win step's run, from a paper status read for the chosen market: a
 * paper arm of a known starter on exactly that venue and pair. Anything
 * else is null, and the recap then claims nothing.
 */
function winRecapRun(status: PaperStatus, venue: WizardVenue): WinRecapRun | null {
  if (
    status.armed !== true ||
    status.mode !== "paper" ||
    status.venue !== venue ||
    status.pair !== WIZARD_MARKETS[venue]
  ) {
    return null;
  }
  const title = starterTitle(status.pack_id);
  if (title === null) {
    return null;
  }
  return { title, venue, entriesPaused: status.entries_paused === true };
}

/**
 * The win step's recap: the run is armed on paper, never "trading". It says
 * how the run will be checked only when paper health for that market shows
 * it: nothing checks it (the hourly check is off), or the hourly check is on
 * and the run waits for its first check. Without such a read it claims no
 * check and no trade. Never a figure.
 */
function winRecapSentence(run: WinRecapRun, health: PaperHealth | null): string {
  const armed = `${run.title} is armed on paper for ${WIZARD_PAIR_LABEL} on ${WIZARD_VENUE_LABELS[run.venue]}`;
  const checks = nothingChecksRun(health)
    ? "not checking automatically"
    : health?.armed === true &&
        health.state === "waiting" &&
        health.scheduler_installed === true &&
        health.scheduler_enabled === true
      ? "waiting for the first market check"
      : null;
  if (checks === null) {
    return run.entriesPaused ? `${armed}, with new buys paused.` : `${armed}.`;
  }
  return run.entriesPaused
    ? `${armed}, ${checks}. New buys are paused.`
    : `${armed}, ${checks}.`;
}

/**
 * Refusals a repeat Start of an armed revision gets: the reservation check
 * runs first (`over_reserved`), the engine's duplicate check second.
 */
const REPEAT_ARM_CODES: ReadonlySet<string> = new Set([
  "over_reserved",
  "already_armed",
]);

/**
 * Reads only. True when paper status for the wizard's venue and pair is a
 * paper arm of this revision's strategy (its draft `strategy_id` is the
 * armed `pack_id`). Throws when either read fails, so a caller never
 * mistakes an unknown answer for "not armed".
 */
async function wizardArmExists(
  paperClient: PaperClient,
  revisionId: string | undefined,
  venue: WizardVenue,
): Promise<boolean> {
  const pair = WIZARD_MARKETS[venue];
  if (!revisionId || paperClient.listOwnedDrafts === undefined) {
    throw new Error("paper status unavailable");
  }
  const status = await paperClient.getStatus({ venue, pair });
  if (
    status.armed !== true ||
    status.mode !== "paper" ||
    status.venue !== venue ||
    status.pair !== pair ||
    typeof status.pack_id !== "string" ||
    status.pack_id.length === 0
  ) {
    return false;
  }
  const drafts = await paperClient.listOwnedDrafts();
  const draft = drafts.find((row) => row.revision_id === revisionId);
  return draft !== undefined && draft.strategy_id === status.pack_id;
}

export function FirstRunWizard({
  storageKey = FIRST_RUN_WIZARD_STORAGE_KEY,
  steps = DEFAULT_FIRST_RUN_WIZARD_STEPS,
  forceShow = false,
  onStepChange,
  onSkip,
  onComplete,
  onShowMeAround,
  onMeetKrell,
  onPrimaryAction,
  onSelectStarter,
  syncKey = 0,
  strategyClient,
  loadStarters,
  paperClient,
  schedulerClient,
  sessionReady,
  retrySession,
  loadPaperAssumptions,
}: FirstRunWizardProps): JSX.Element | null {
  const { paperOnly, unverified } = useReleasePolicy();
  const releaseText = releaseCopy(paperOnly, unverified);
  const [state, setState] = useState<FirstRunWizardPersisted>(() =>
    readFirstRunWizardState(storageKey),
  );
  const [enterKey, setEnterKey] = useState(0);
  const [chooseBusyId, setChooseBusyId] = useState<string | null>(null);
  const [chooseError, setChooseError] = useState<string | null>(null);
  const [armBusy, setArmBusy] = useState(false);
  const [armError, setArmError] = useState<string | null>(null);
  // The last arm's outcome is unknown: offer Check status, and check
  // before any further arm.
  const [armUnknown, setArmUnknown] = useState(false);
  const [checkBusy, setCheckBusy] = useState(false);
  const [checkResult, setCheckResult] = useState<string | null>(null);
  const [alreadyRunning, setAlreadyRunning] = useState<string | null>(null);
  // The Start step's hourly check: ticked by default, and what turning it
  // on came to, for the status step to say when it failed or an install
  // reported an error.
  const [hourlyCheck, setHourlyCheck] = useState(true);
  const [hourlyCheckOutcome, setHourlyCheckOutcome] = useState<HourlyCheckOutcome | null>(null);
  const [statusPhase, setStatusPhase] = useState<WizardStatusPhase>({
    kind: "loading",
  });
  const [assumptionsPhase, setAssumptionsPhase] =
    useState<WizardAssumptionsPhase>({ kind: "loading" });
  // The win step's run; null until (and unless) paper status confirms it.
  const [winRun, setWinRun] = useState<WinRecapRun | null>(null);
  // Meet Krell's connect frame on the welcome step: the open's token, or
  // null when closed. Never persisted, so Cancel or Back leaves the wizard
  // exactly as it was.
  const [meetKrellGen, setMeetKrellGen] = useState<number | null>(null);
  const [meetKrellError, setMeetKrellError] = useState<string | null>(null);
  // Every open and close takes a new token. A connect answer counts only
  // while its own open is the current one, so one that arrives after Back
  // (even after Meet Krell is opened again) is ignored.
  const meetKrellOpenGen = useRef(0);
  const inFlight = useRef(false);
  const dialog = useRef<HTMLDivElement>(null);
  const stepPrompt = useRef<HTMLParagraphElement>(null);
  const session = useRef(sessionReady);
  const assumptionsLoader = useRef(loadPaperAssumptions ?? fetchPaperAssumptions);

  useEffect(() => {
    session.current = sessionReady;
  }, [sessionReady]);

  useEffect(() => {
    assumptionsLoader.current = loadPaperAssumptions ?? fetchPaperAssumptions;
  }, [loadPaperAssumptions]);

  useEffect(() => {
    setState(readFirstRunWizardState(storageKey));
  }, [storageKey, syncKey]);

  const persist = useCallback(
    (next: FirstRunWizardPersisted) => {
      const saved = { ...next, marketVenue: next.marketVenue ?? state.marketVenue };
      writeFirstRunWizardState(saved, storageKey);
      setState(saved);
      setEnterKey((key) => key + 1);
    },
    [storageKey, state.marketVenue],
  );

  const dismissed = isFirstRunWizardDismissed(state);
  const visible = forceShow || !dismissed;

  const activeStep = useMemo(() => {
    const index = stepIndexOf(steps, state.stepId);
    return steps[index] ?? steps[0]!;
  }, [steps, state.stepId]);
  const assumptionsVenue: WizardVenue = state.marketVenue ?? "kraken";
  // Paper health on the status step, and on the win step for the market the
  // wizard armed, so the recap says only what that run's read shows. Only
  // while the wizard is up: a completed wizard rests on the win step.
  const health = usePaperHealth(
    visible && (activeStep.id === "status" || activeStep.id === "win") ? paperClient : undefined,
    activeStep.id === "win"
      ? { venue: assumptionsVenue, pair: WIZARD_MARKETS[assumptionsVenue] }
      : undefined,
  );

  useEffect(() => {
    if (visible) stepPrompt.current?.focus({ preventScroll: true });
  }, [activeStep.id, visible, meetKrellGen]);

  // Tab stays inside the wizard while it is up. Listening on the document
  // also catches a Tab pressed after focus left it (a click on the canvas).
  useEffect(() => {
    if (!visible) {
      return;
    }
    const onKeyDown = (event: KeyboardEvent): void => {
      const root = dialog.current;
      if (root !== null) {
        keepTabInside(root, event, stepPrompt.current);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [visible]);

  useEffect(() => {
    if (!visible) {
      return;
    }
    onStepChange?.(activeStep.id);
  }, [activeStep.id, onStepChange, visible]);

  useEffect(() => {
    if (!visible || activeStep.id !== "status" || !paperClient) {
      return;
    }
    let cancelled = false;
    setStatusPhase({ kind: "loading" });
    paperClient
      .getStatus()
      .then((status) => {
        if (!cancelled) {
          setStatusPhase({ kind: "ready", status });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setStatusPhase({ kind: "unavailable" });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activeStep.id, paperClient, visible]);

  useEffect(() => {
    if (!visible || activeStep.id !== "status" || !paperClient) {
      return;
    }
    let cancelled = false;
    const load = assumptionsLoader.current;
    const select = {
      venue: assumptionsVenue,
      pair: WIZARD_MARKETS[assumptionsVenue],
    };
    setAssumptionsPhase({ kind: "loading" });
    void (async () => {
      try {
        // Wait for the loopback session so a reload here is not refused.
        if (session.current !== undefined) {
          await session.current;
        }
        const assumptions = adaptPaperAssumptions(await load(select));
        if (!cancelled) {
          setAssumptionsPhase({ kind: "ready", assumptions });
        }
      } catch {
        if (!cancelled) {
          setAssumptionsPhase({ kind: "unavailable" });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeStep.id, assumptionsVenue, paperClient, visible]);

  // Win: read paper status for the chosen market and name what it reports
  // armed. A failed or non-matching read leaves the recap empty.
  useEffect(() => {
    if (!visible || activeStep.id !== "win" || !paperClient) {
      return;
    }
    let cancelled = false;
    const venue = assumptionsVenue;
    setWinRun(null);
    void (async () => {
      try {
        if (session.current !== undefined) {
          await session.current;
        }
        const status = await paperClient.getStatus({
          venue,
          pair: WIZARD_MARKETS[venue],
        });
        if (!cancelled) {
          setWinRun(winRecapRun(status, venue));
        }
      } catch {
        if (!cancelled) {
          setWinRun(null);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeStep.id, assumptionsVenue, paperClient, visible]);

  if (!visible) {
    return null;
  }

  /** The open connect frame's token; the frame shows on the welcome step only. */
  const connectGen = activeStep.id === "welcome" ? meetKrellGen : null;
  const connecting = connectGen !== null;
  // Once the paper run has started (status) or setup is done (win), only
  // the way forward is offered.
  const pastStart = activeStep.id === "status" || activeStep.id === "win";
  const showSkip =
    !connecting &&
    !pastStart &&
    (state.status === "active" || activeStep.id !== "welcome");
  const visual = WIZARD_STEP_VISUALS[activeStep.id];
  const stepNumber = stepIndexOf(steps, activeStep.id) + 1;
  const isWin = activeStep.id === "win";
  const statusWired = activeStep.id === "status" && paperClient !== undefined;
  const sentence = connecting
    ? MEET_KRELL_SENTENCE
    : statusWired
      ? paperClient?.getHealth
        ? paperHealthSentence(health)
        : honestWizardStatusSentence(statusPhase, paperOnly)
      : activeStep.sentence;
  const statusLoading = statusWired && statusPhase.kind === "loading";
  const catalogueLoader = loadStarters ?? fetchStarters;

  function dismissedNow(): boolean {
    const latest = readFirstRunWizardState(storageKey);
    return latest.status === "skipped" || latest.status === "completed";
  }

  function advanceTo(nextId: FirstRunWizardStepId, revisionId?: string): void {
    persist(
      persisted(
        "active",
        nextId,
        state.selectedStarterId ?? null,
        revisionId ?? state.revisionId,
      ),
    );
  }

  async function requireSession(
    kind: "choose" | "arm" | "check" | "meet",
    starterId?: string,
  ): Promise<boolean> {
    const current = session.current;
    if (current === undefined) {
      return true;
    }
    if (await current) {
      return true;
    }
    if (retrySession !== undefined) {
      const retried = retrySession();
      session.current = retried;
      if (await retried) {
        return true;
      }
    }
    const chosenTitle = starterTitle(starterId);
    const control =
      kind === "choose"
        ? chosenTitle === null
          ? "the strategy's Try button"
          : `Try ${chosenTitle}`
        : kind === "arm"
          ? "Start paper run"
          : kind === "check"
            ? "Check status"
            : "Meet Krell";
    const message =
      retrySession === undefined
        ? "The local workstation session is unavailable. Reopen the workstation and try again."
        : `The local workstation session is unavailable. Press ${control} again to retry.`;
    if (kind === "choose") {
      setChooseError(`Could not save that strategy: ${message}`);
    } else if (kind === "meet") {
      setMeetKrellError(message);
    } else {
      setArmError(message);
    }
    return false;
  }

  /** Open the connect frame once the loopback session is ready. Persists nothing. */
  async function openMeetKrell(): Promise<void> {
    if (inFlight.current) {
      return;
    }
    inFlight.current = true;
    setMeetKrellError(null);
    try {
      if (!(await requireSession("meet"))) {
        return;
      }
      meetKrellOpenGen.current += 1;
      setMeetKrellGen(meetKrellOpenGen.current);
    } finally {
      inFlight.current = false;
    }
  }

  function closeMeetKrell(): void {
    meetKrellOpenGen.current += 1;
    setMeetKrellGen(null);
  }

  /**
   * A usable, active model from the open `gen`: complete the wizard and
   * hand over to Krell. An answer from an earlier open changes nothing.
   */
  function handleKrellConnected(gen: number): void {
    if (gen !== meetKrellOpenGen.current) {
      return;
    }
    closeMeetKrell();
    persist(
      persisted(
        "completed",
        "welcome",
        state.selectedStarterId ?? null,
        state.revisionId,
      ),
    );
    onMeetKrell?.();
  }

  async function saveStarter(starterId: string): Promise<void> {
    if (!strategyClient) {
      persist(persisted("active", "start_paper", starterId));
      return;
    }
    if (inFlight.current) {
      return;
    }
    inFlight.current = true;
    setChooseError(null);
    setChooseBusyId(starterId);
    try {
      if (!(await requireSession("choose", starterId))) {
        return;
      }
      const saved = await validateStarter(
        strategyClient,
        catalogueLoader,
        starterId,
        state.marketVenue ?? "kraken",
      );
      if (dismissedNow()) {
        return;
      }
      if ("message" in saved) {
        setChooseError(saved.message);
        return;
      }
      persist({ ...persisted("active", "start_paper", starterId, saved.revisionId), marketVenue: state.marketVenue ?? "kraken" });
    } finally {
      inFlight.current = false;
      setChooseBusyId(null);
    }
  }

  function advancePastStart(revisionId: string, recovered: boolean): void {
    const index = stepIndexOf(steps, "start_paper");
    const nextStep = steps[index + 1];
    if (!nextStep) {
      return;
    }
    const venue = state.marketVenue ?? "kraken";
    setArmUnknown(false);
    setCheckResult(null);
    setAlreadyRunning(
      recovered
        ? `Already running on ${marketLabel(venue)}. Nothing was started twice.`
        : null,
    );
    persist(
      persisted(
        "active",
        nextStep.id,
        state.selectedStarterId ?? null,
        revisionId,
      ),
    );
  }

  /**
   * The run is going: with the box ticked, turn on the hourly check first,
   * keeping what it came to for the status step, then show the run.
   */
  async function finishStart(revisionId: string, recovered: boolean): Promise<void> {
    setHourlyCheckOutcome(null);
    if (hourlyCheck && paperClient) {
      const client = schedulerClient ?? defaultHourlyCheckClient();
      const outcome: HourlyCheckOutcome = client
        ? await turnOnHourlyCheck(client)
        : hourlyCheckFailed(NO_SCHEDULER_ROUTES, null, null);
      if (dismissedNow()) {
        return;
      }
      setHourlyCheckOutcome(outcome);
    }
    advancePastStart(revisionId, recovered);
  }

  async function checkStatus(): Promise<void> {
    if (!paperClient || inFlight.current) {
      return;
    }
    inFlight.current = true;
    setArmError(null);
    setCheckResult(null);
    setCheckBusy(true);
    try {
      if (!(await requireSession("check"))) {
        return;
      }
      const venue = state.marketVenue ?? "kraken";
      let found: boolean;
      try {
        found = await wizardArmExists(paperClient, state.revisionId, venue);
      } catch (reason) {
        if (!dismissedNow()) {
          setArmError(
            `Could not check status: ${errorText(reason)}. Press Check status again.`,
          );
        }
        return;
      }
      if (dismissedNow()) {
        return;
      }
      if (found && state.revisionId) {
        await finishStart(state.revisionId, true);
        return;
      }
      // Confirmed absent: a new Start is a safe retry, not a duplicate.
      setArmUnknown(false);
      setCheckResult(
        `This strategy is not running on ${marketLabel(venue)} yet. Press Start paper run to try again.`,
      );
    } finally {
      inFlight.current = false;
      setCheckBusy(false);
    }
  }

  async function armAndAdvance(): Promise<void> {
    if (!paperClient || inFlight.current) {
      return;
    }
    inFlight.current = true;
    setArmError(null);
    setCheckResult(null);
    setArmBusy(true);
    try {
      if (!(await requireSession("arm"))) {
        return;
      }
      let revisionId = state.revisionId;
      if (!revisionId) {
        const starterId = state.selectedStarterId;
        if (!starterId || !strategyClient) {
          setArmError("Pick a strategy first.");
          return;
        }
        const saved = await validateStarter(
          strategyClient,
          catalogueLoader,
          starterId,
          state.marketVenue ?? "kraken",
        );
        if (dismissedNow()) {
          return;
        }
        if ("message" in saved) {
          setArmError(saved.message);
          return;
        }
        revisionId = saved.revisionId;
        persist(
          persisted(
            "active",
            "start_paper",
            starterId,
            revisionId,
          ),
        );
      }
      const arm = paperClient.arm;
      if (arm === undefined) {
        setArmError("Could not start the simulation. Reopen the workstation and try again.");
        return;
      }
      const venue = state.marketVenue ?? "kraken";
      if (armUnknown) {
        // The last arm may have landed: never send another until a read
        // says this revision is not armed on the chosen market.
        let found: boolean;
        try {
          found = await wizardArmExists(paperClient, revisionId, venue);
        } catch (reason) {
          if (!dismissedNow()) {
            setArmError(
              `Could not check status: ${errorText(reason)}. Press Check status again.`,
            );
          }
          return;
        }
        if (dismissedNow()) {
          return;
        }
        if (found) {
          await finishStart(revisionId, true);
          return;
        }
        setArmUnknown(false);
      }
      let result: PaperCommandResult;
      try {
        result = await arm.call(paperClient, {
          revision_id: revisionId,
          venue,
          mode: "paper",
          paper_balance: WIZARD_PAPER_BALANCE,
        });
      } catch (reason) {
        if (!dismissedNow()) {
          setArmUnknown(true);
          setArmError(
            `Start paper run outcome unknown: ${errorText(reason)}. Check status to see whether it started before trying again.`,
          );
        }
        return;
      }
      if (dismissedNow()) {
        return;
      }
      if (result?.ok !== true) {
        if (typeof result?.code === "string" && REPEAT_ARM_CODES.has(result.code)) {
          // A refused repeat of this revision means its earlier Start went
          // through. Any other arm on the market keeps the refusal.
          let found = false;
          try {
            found = await wizardArmExists(paperClient, revisionId, venue);
          } catch {
            found = false;
          }
          if (dismissedNow()) {
            return;
          }
          if (found) {
            await finishStart(revisionId, true);
            return;
          }
        }
        setArmError(armRefusal(result));
        return;
      }
      await finishStart(revisionId, false);
    } finally {
      inFlight.current = false;
      setArmBusy(false);
    }
  }

  function handlePrimary(): void {
    const gate = onPrimaryAction?.(activeStep.id);
    if (gate === false) {
      return;
    }
    if (activeStep.id === "welcome") {
      persist(persisted("active", "choose", null));
      return;
    }
    if (activeStep.id === "win") {
      completeWin();
      onComplete?.();
      return;
    }
    if (activeStep.id === "choose") {
      return;
    }
    if (activeStep.id === "start_paper" && paperClient) {
      void armAndAdvance();
      return;
    }
    if (statusLoading) {
      return;
    }
    const index = stepIndexOf(steps, activeStep.id);
    const nextStep = steps[index + 1];
    if (!nextStep) {
      markFirstWinCelebrateShown();
      persist(
        persisted(
          "completed",
          "win",
          state.selectedStarterId ?? null,
          state.revisionId,
        ),
      );
      onComplete?.();
      return;
    }
    advanceTo(nextStep.id);
  }

  /** Win screen already said "you're set". Do not toast again in the shell. */
  function completeWin(): void {
    markFirstWinCelebrateShown();
    persist(
      persisted(
        "completed",
        "win",
        state.selectedStarterId ?? null,
        state.revisionId,
      ),
    );
  }

  function handleShowMeAround(): void {
    completeWin();
    onShowMeAround?.();
  }

  function handleSelectStarter(starterId: string): void {
    const gate = onSelectStarter?.(starterId);
    if (gate === false) {
      return;
    }
    void saveStarter(starterId);
  }

  function handleSkip(): void {
    persist(
      persisted(
        "skipped",
        activeStep.id,
        state.selectedStarterId ?? null,
        state.revisionId,
      ),
    );
    onSkip?.();
  }

  const primaryLabel =
    activeStep.id === "start_paper" && armBusy
      ? "Starting…"
      : activeStep.primaryLabel;

  const isChoose = activeStep.id === "choose";
  const wizardClassName = isWin
    ? "kbot-first-run-wizard kbot-first-run-wizard--win"
    : isChoose
      ? "kbot-first-run-wizard kbot-first-run-wizard--choose"
      : connecting
        ? "kbot-first-run-wizard kbot-first-run-wizard--connect"
        : "kbot-first-run-wizard";

  const primaryButton = (
    <button
      type="button"
      className="kbot-first-run-wizard__primary"
      data-testid="first-run-wizard-primary"
      disabled={armBusy || checkBusy || statusLoading}
      onClick={handlePrimary}
    >
      {primaryLabel}
    </button>
  );

  return (
    <div
      ref={dialog}
      className={wizardClassName}
      data-testid="first-run-wizard"
      data-wizard-status={state.status}
      data-wizard-step={activeStep.id}
      role="dialog"
      aria-modal="true"
      aria-labelledby="kbot-first-run-wizard-sentence"
    >
      <div className="kbot-first-run-wizard__chrome" data-testid="first-run-wizard-card">
        <div
          className="kbot-first-run-wizard__progress"
          data-testid="first-run-wizard-progress"
          aria-hidden="true"
        >
          {steps.map((step, index) => (
            <span
              key={step.id}
              className={
                index < stepNumber
                  ? "kbot-first-run-wizard__dot kbot-first-run-wizard__dot--on"
                  : "kbot-first-run-wizard__dot"
              }
              data-testid={`first-run-wizard-dot-${step.id}`}
            />
          ))}
        </div>

        <div
          className="kbot-first-run-wizard__stage"
          key={`${activeStep.id}-${connecting ? "connect-" : ""}${enterKey}`}
          data-testid="first-run-wizard-stage"
        >
          <WizardScrollBody>
            <img
              className="kbot-first-run-wizard__visual"
              data-testid="first-run-wizard-visual"
              data-wizard-visual={visual.name}
              src={visual.src}
              alt=""
            />

            <p
              id="kbot-first-run-wizard-sentence"
              ref={stepPrompt}
              tabIndex={-1}
              className="kbot-first-run-wizard__sentence"
              data-testid="first-run-wizard-sentence"
            >
              {sentence}
            </p>

            {isWin && paperClient ? (
              <p
                className="kbot-first-run-wizard__recap"
                data-testid="first-run-wizard-recap"
                role="status"
              >
                {winRun !== null ? winRecapSentence(winRun, health) : ""}
              </p>
            ) : null}

            {isWin && paperClient ? (
              <FirstRunSchedulerNote health={health} storageKey={storageKey} />
            ) : null}

            {statusWired ? (
              <p
                className="kbot-first-run-wizard__chip"
                data-testid="first-run-wizard-status-chip"
                data-paper-status={paperClient?.getHealth ? (health?.state === "checked" || health?.state === "filled" ? "running" : "waiting") : wizardStatusChipKind(statusPhase)}
              >
                {releaseText.wizardLiveChip}
              </p>
            ) : null}

            {activeStep.id === "status" && alreadyRunning !== null ? (
              <p data-testid="first-run-wizard-already-running" role="status">
                {alreadyRunning}
              </p>
            ) : null}

            {statusWired ? (
              <FirstRunSchedulerNote
                health={health}
                storageKey={storageKey}
                hourlyCheckError={
                  hourlyCheckOutcome?.kind === "failed" ? hourlyCheckOutcome.failure : null
                }
                hourlyCheckInstallError={hourlyCheckOutcome?.installError ?? null}
              />
            ) : null}

            {statusWired ? (
              <section
                className="kbot-first-run-wizard__assumptions"
                data-testid="first-run-wizard-assumptions"
                aria-labelledby="kbot-first-run-wizard-assumptions-title"
                aria-busy={assumptionsPhase.kind === "loading"}
              >
                <h2
                  className="kbot-first-run-wizard__assumptions-title"
                  id="kbot-first-run-wizard-assumptions-title"
                >
                  What this paper run assumes
                </h2>
                {/* Ahead of every figure, so it is on screen without
                    scrolling while Looks good is pressable. */}
                <p
                  className="kbot-first-run-wizard__assumptions-honesty"
                  data-testid="first-run-wizard-assumptions-honesty"
                >
                  {WIZARD_PAPER_HONESTY}
                </p>
                <dl className="kbot-first-run-wizard__assumptions-list">
                  {assumptionRows(assumptionsPhase).map((row) => (
                    <div
                      key={row.id}
                      className="kbot-first-run-wizard__assumption"
                      data-testid={`first-run-wizard-assumption-${row.id}`}
                    >
                      <dt>{row.label}</dt>
                      <dd data-testid={`first-run-wizard-assumption-${row.id}-value`}>
                        {row.value}
                      </dd>
                    </div>
                  ))}
                </dl>
                <details
                  className="kbot-first-run-wizard__assumptions-details"
                  data-testid="first-run-wizard-assumptions-details"
                >
                  <summary>Details</summary>
                  <dl className="kbot-first-run-wizard__assumptions-list">
                    {assumptionDetailRows(assumptionsPhase).map((row) => (
                      <div
                        key={row.id}
                        className="kbot-first-run-wizard__assumption"
                        data-testid={`first-run-wizard-assumption-detail-${row.id}`}
                      >
                        <dt>{row.label}</dt>
                        <dd data-testid={`first-run-wizard-assumption-detail-${row.id}-value`}>
                          {row.value}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </details>
                <h3 className="kbot-first-run-wizard__assumptions-next">Next</h3>
                <ul
                  className="kbot-first-run-wizard__next-actions"
                  data-testid="first-run-wizard-next-actions"
                >
                  {WIZARD_NEXT_ACTIONS.map((action) => (
                    <li key={action}>{action}</li>
                  ))}
                </ul>
              </section>
            ) : null}

            {connectGen !== null ? (
              <div className="kbot-first-run-wizard__connect">
                <ConnectWizard
                  key={connectGen}
                  onConnected={() => handleKrellConnected(connectGen)}
                  onSkip={closeMeetKrell}
                />
              </div>
            ) : null}

            {isChoose ? (
              <>
                <label className="kbot-first-run-wizard__market" htmlFor="wizard-market">
                  Exchange for simulated BTC/USD trades
                  <select id="wizard-market" data-testid="first-run-wizard-market"
                    value={state.marketVenue ?? "kraken"} disabled={chooseBusyId !== null}
                    onChange={(event) => {
                      const marketVenue = event.target.value === "coinbase" ? "coinbase" : "kraken";
                      const next: FirstRunWizardPersisted = { ...state, marketVenue };
                      writeFirstRunWizardState(next, storageKey);
                      setState(next);
                    }}>
                    <option value="kraken">Kraken · BTC/USD</option>
                    <option value="coinbase">Coinbase · BTC/USD</option>
                  </select>
                </label>
                <ul
                  className="kbot-first-run-wizard__tiles"
                  data-testid="first-run-wizard-tiles"
                >
                  {CONSUMER_STARTER_CARD_ORDER.map((id) => {
                    const card = CONSUMER_STARTER_CARDS[id]!;
                    const busy = chooseBusyId === id;
                    const recommended = id === RECOMMENDED_STARTER_ID;
                    return (
                      <li
                        key={id}
                        className={
                          recommended
                            ? "kbot-first-run-wizard__tile kbot-first-run-wizard__tile--recommended"
                            : "kbot-first-run-wizard__tile"
                        }
                        data-testid={`first-run-wizard-tile-${id}`}
                      >
                        <div className="kbot-first-run-wizard__tile-copy">
                          {recommended ? (
                            <p
                              className="kbot-first-run-wizard__tile-badge"
                              id={RECOMMENDED_NOTE_ID}
                            >
                              {RECOMMENDED_LABEL}
                            </p>
                          ) : null}
                          <p className="kbot-first-run-wizard__tile-title">
                            {card.title}
                          </p>
                          <p
                            className="kbot-first-run-wizard__tile-blurb"
                            data-testid={`first-run-wizard-blurb-${id}`}
                          >
                            {card.description}
                          </p>
                        </div>
                        <button
                          type="button"
                          className={
                            recommended
                              ? "kbot-first-run-wizard__primary"
                              : "kbot-first-run-wizard__secondary"
                          }
                          data-testid={`first-run-wizard-use-${id}`}
                          aria-describedby={recommended ? RECOMMENDED_NOTE_ID : undefined}
                          disabled={chooseBusyId !== null}
                          onClick={() => handleSelectStarter(id)}
                        >
                          {busy ? "Saving…" : `Try ${card.title}`}
                        </button>
                      </li>
                    );
                  })}
                </ul>
                {chooseError !== null ? (
                  <p
                    className="kbot-first-run-wizard__alert"
                    data-testid="first-run-wizard-choose-error"
                    role="alert"
                  >
                    {chooseError}
                  </p>
                ) : null}
              </>
            ) : null}

            {activeStep.id === "start_paper" && state.marketVenue ? (
              <p data-testid="first-run-wizard-market-summary">
                {state.marketVenue === "kraken" ? "Kraken" : "Coinbase"} · BTC/USD · 1 hour · 1,000 USD paper balance.
                {" "}{paperMarketAvailability(state.marketVenue, WIZARD_MARKETS[state.marketVenue], "1h")}
              </p>
            ) : null}

            {activeStep.id === "start_paper" && paperClient ? (
              <label
                className="kbot-first-run-wizard__hourly-check"
                data-testid="first-run-wizard-hourly-check"
              >
                <input
                  type="checkbox"
                  data-testid="first-run-wizard-hourly-check-box"
                  checked={hourlyCheck}
                  disabled={armBusy || checkBusy}
                  onChange={(event) => setHourlyCheck(event.target.checked)}
                />
                <span>{HOURLY_CHECK_LABEL}</span>
              </label>
            ) : null}
          </WizardScrollBody>

          <div className="kbot-first-run-wizard__actions" data-testid="first-run-wizard-actions">
            {activeStep.id === "welcome" && !connecting && meetKrellError !== null ? (
              <p
                className="kbot-first-run-wizard__alert"
                data-testid="first-run-wizard-meet-krell-error"
                role="alert"
              >
                {meetKrellError}
              </p>
            ) : null}
            {activeStep.id === "start_paper" && armError !== null ? (
              <p
                className="kbot-first-run-wizard__alert"
                data-testid="first-run-wizard-arm-error"
                role="alert"
              >
                {armError}
              </p>
            ) : null}
            {activeStep.id === "start_paper" && checkResult !== null ? (
              <p data-testid="first-run-wizard-check-result" role="status">
                {checkResult}
              </p>
            ) : null}

            {connecting ? (
              <button
                type="button"
                className="kbot-first-run-wizard__skip"
                data-testid="first-run-wizard-meet-krell-back"
                onClick={closeMeetKrell}
              >
                Back to welcome
              </button>
            ) : isChoose ? null : (
              primaryButton
            )}

            {activeStep.id === "win" && onShowMeAround ? (
              <button
                type="button"
                className="kbot-first-run-wizard__secondary"
                data-testid="first-run-wizard-show-me-around"
                onClick={handleShowMeAround}
              >
                Show me around
              </button>
            ) : null}

            {activeStep.id === "welcome" && !connecting ? (
              <button
                type="button"
                className="kbot-first-run-wizard__secondary"
                data-testid="first-run-wizard-meet-krell"
                onClick={() => void openMeetKrell()}
              >
                {MEET_KRELL_LABEL}
              </button>
            ) : null}

            {activeStep.id === "start_paper" && armUnknown && paperClient ? (
              <button
                type="button"
                className="kbot-first-run-wizard__skip"
                data-testid="first-run-wizard-check-status"
                disabled={armBusy || checkBusy}
                onClick={() => void checkStatus()}
              >
                {checkBusy ? "Checking…" : "Check status"}
              </button>
            ) : null}
            {activeStep.id === "start_paper" && !armBusy && !checkBusy ? (
              <button type="button" className="kbot-first-run-wizard__skip"
                onClick={() => {
                  setArmError(null);
                  setCheckResult(null);
                  persist(persisted("active", "choose", state.selectedStarterId ?? null));
                }}>Back to strategies</button>
            ) : null}

            {showSkip ? (
              <button
                type="button"
                className="kbot-first-run-wizard__skip"
                data-testid="first-run-wizard-skip"
                disabled={chooseBusyId !== null || armBusy || checkBusy}
                onClick={handleSkip}
              >
                Skip setup
              </button>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}

export {
  DEFAULT_FIRST_RUN_WIZARD_STATE,
  FIRST_RUN_WIZARD_STORAGE_KEY,
  isFirstRunWizardDismissed,
  readFirstRunWizardState,
  writeFirstRunWizardState,
} from "./firstRunWizardPersistence";
