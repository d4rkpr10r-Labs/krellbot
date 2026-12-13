import { SpotStartContract } from "./PaperContract";
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useReducer, useRef, useState, useSyncExternalStore, type JSX } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { formatMarket, formatVenueName } from "../../components/format/marketName";
import { SavedRunSummary } from "./RunSummary";
import { formatStrategyName } from "../../components/format/strategyName";
import {
  exactTitle,
  formatMoney,
  formatPrice,
  formatQuantity,
  formatWholeOrCents,
} from "../../components/format/decimalFormat";
import { DiagnosticReport } from "../diagnostics/DiagnosticReport";
import { getCsrf } from "../../session";
import { EXTRA_VENUES, paperMarketAvailability, publicVenue } from "./marketAvailability";
import type {
  PaperArmDraftSummary,
  PaperClient,
  PaperCommandResult,
  PaperDailyLossLimitClient,
  PaperPosition,
  PaperStatus,
  PaperStatusSelect,
} from "./client";
import { StrategyReviewCard } from "./StrategyReviewCard";
import { ReplayComparePanel } from "./ReplayComparePanel";
import { PaperStatusCsvExport } from "./PaperStatusCsvExport";
import { PaperPnlPositionChart } from "./PaperPnlPositionChart";
import { PaperPnlLedger, hasPnlLedger } from "./PaperPnlLedger";
import { RehearsalPanel } from "./RehearsalPanel";
import { TradingViewAlertPreview } from "./TradingViewAlertPreview";
import { PaperHealthDetails, usePaperHealth } from "./paperHealth";
import { entriesStatusText, useLossLimitHold } from "./entriesHold";
import type { RehearsalClient } from "./rehearsalClient";
import { summarizePaperCommandRefusal } from "./paperCommandRefusalSummary";
import { leftInPlaceSentence, leftInPlaceTitle } from "./leftInPlace";
import { refusalSentence } from "./refusalWords";
import {
  CLOSE_POSITION_DISCLOSURE,
  LIVE_CLOSE_POSITION_DISCLOSURE,
  PAUSE_NEW_BUYS_DISCLOSURE,
  STOP_RUN_DISCLOSURE,
} from "./stopRunDisclosure";
import { liveSectionPosture } from "../operations/LiveSection";
import { useReleasePolicy } from "../../release/ReleasePolicyProvider";
import "./StatusPanel.position.css";
import "./StatusPanel.signal.css";
// M30.5: next-entry size preview.
import { plainTime } from "../../components/format/timeFormat";
import type { PaperSizePreview, PaperSizePreviewRequest } from "./client";
import "./StatusPanel.sizePreview.css";
// M31.1: show the diff before arming a different revision.
import {
  ArmDiffBeforeArmView,
  ArmDiffNoticeView,
  replaceNotStartedNotice,
  useArmDiffBeforeArm,
  type ArmCapitalReader,
  type ArmDiffNotice,
  type ArmRevisionReader,
} from "./ArmedRecordsList";
// M31.12: how long the paper position has been held.
import type { PlainTime, TimeOptions } from "../../components/format/timeFormat";
import type { PaperPositionAge } from "./client";

export type {
  PaperArmDraftSummary,
  PaperClient,
  PaperCommandResult,
  PaperPosition,
  PaperStatus,
  PaperStatusSelect,
} from "./client";

export type StatusPanelProps = {
  client: PaperClient;
  /** Open the isolated rehearsal for this visit when chosen in Guided. */
  openRehearsal?: boolean;
  onOpenStrategies?: () => void;
  /** Reports a position click to the shell inspector (toggle). */
  onPositionSelect?: (position: PaperPosition | null) => void;
  /** When true, the owned-position control shows as the inspector subject. */
  positionSelected?: boolean;
  /** Optional market selector from a fleet deep link. */
  select?: PaperStatusSelect | null;
  /**
   * Bumped by the shell on every explicit request for `select` (a link, Back
   * or Forward to one, the fleet's Open detail). A request shows that market
   * even when it is the one already selected and the panel had followed
   * another run after an arm or a stop.
   */
  selectRequest?: number;
  /** Prefer this runnable revision in the arm form (home starter handoff). */
  preferredRevisionId?: string | null;
  /** Fired after a backend-confirmed paper arm. */
  onPaperArmed?: () => void;
  /** Fired after any backend-confirmed paper state mutation (arm, pause, resume, stop). */
  onStatusMutated?: () => void;
  /** Reports confirmed armed/unarmed so the shell can celebrate a first win. */
  onArmedChange?: (armed: boolean) => void;
  /**
   * Incrementing this key re-reads paper status in place, and with it the
   * owned position, the resting stop and the P&L and position charts (for
   * example when the operator re-selects Run while it is already shown,
   * after a tick may have changed the persisted state). A bump that lands
   * while a command or an arm is in flight is skipped: that work ends with
   * its own read.
   */
  refreshKey?: number;
  /**
   * M31.1: reads the picked revision's pack, to compare it with the one
   * already running on its market before a start. Defaults to the
   * strategies library read.
   */
  armRevisionReader?: ArmRevisionReader;
  /**
   * M31.1: the paper capital read, for the running run's holds and starting
   * cash before a stop and start is offered. Defaults to the capital
   * commitments read.
   */
  armCapitalReader?: ArmCapitalReader;
};

type EntriesSentence = "Entries active" | "Entries paused";

type CommandName = "pause" | "resume" | "disarm" | "raise_stop" | "close" | "stop_live";

/** Arm venues offered by the paper surface (paper mode only). */
const ARM_VENUES: readonly string[] = ["kraken", "coinbase", "binance", "gate", "pionex", "okx", "bybit", "kucoin", "ourbit", "toobit", "xt", "mexc", "deepcoin", "lbank", "bitget", "htx", "btcc", "cryptocom", "binanceus", "phemex", "bingx", "coinex", "bitmart", "weex"];

const DEFAULT_PAPER_BALANCE = "1000";

/**
 * A plain decimal string, the shape the backend parses with ``Decimal``.
 * ``1``, ``1.5``, ``0.25`` — but not ``1e3``, ``.5`` or an empty string.
 */
const DECIMAL_PATTERN = /^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/;

export function isValidPaperBalance(value: string): boolean {
  return DECIMAL_PATTERN.test(value);
}

/** Remembers the last successfully armed balance across mounts. */
const LAST_ARMED_BALANCE_STORAGE_KEY = "krellbot.paper.lastArmedBalance";

function readLastArmedBalance(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    // Acquiring the storage capability itself may throw (e.g. a
    // SecurityError when browser policy denies storage access), so the
    // acquisition and the read are guarded together.
    return window.localStorage.getItem(LAST_ARMED_BALANCE_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeLastArmedBalance(value: string): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.setItem(LAST_ARMED_BALANCE_STORAGE_KEY, value);
  } catch {
    // Storage may be unavailable (denied access, quota, privacy mode):
    // the affordance is best-effort and never blocks arming.
  }
}

/** A stored value is offered again only as a usable decimal balance. */
function initialArmBalance(): string {
  const stored = readLastArmedBalance();
  if (
    stored !== null &&
    isValidPaperBalance(stored) &&
    Number(stored) > 0
  ) {
    return stored;
  }
  return DEFAULT_PAPER_BALANCE;
}

/**
 * The resting stop in force for one confirmed market, read from
 * `GET /api/v1/paper/details?venue=&pair=`. `stop` is the server's decimal
 * string or null when it could not read one; `readAtMs` is when this panel
 * received it, so a retained value always says how old it is.
 */
type RestingStopRead =
  | { kind: "read"; identity: string; stop: string | null; readAtMs: number }
  | { kind: "unavailable"; identity: string };

type PanelState = {
  status: PaperStatus | null;
  /**
   * When the status shown was read: `Date.now()` as that read was asked, so
   * a slow answer is never dated newer than it is. Only a status read this
   * panel accepted sets it, never a command, a position or stop read, or a
   * failed read. Null until one is accepted, and again once a read fails
   * with nothing left to show.
   */
  statusReadAtMs: number | null;
  /**
   * Why the panel can no longer vouch for the status shown, in words the
   * line shows (`OUT_OF_DATE`), until a status read succeeds; null while it
   * can. The line carries its own reason, so it never depends on an alert
   * that a later command clears. Age alone never sets it.
   */
  statusOutOfDate: string | null;
  sentence: EntriesSentence;
  errorMessage: string | null;
  unavailable: boolean;
  pending: CommandName | null;
  unknownOutcome: string | null;
  /** Backend-confirmed raise-stop echo, mirrored verbatim from `message`. */
  raiseStopEcho: string | null;
  /**
   * Backend-confirmed close echo, mirrored verbatim from `message`, with the
   * confirmed market, pack and paper arm it belongs to.
   */
  closeEcho: CloseEcho | null;
  /** Owned position read from `GET /api/v1/paper/position`; null = none read. */
  position: PaperPosition | null;
  /** Honest failure surface for a position read that did not decode. */
  positionError: string | null;
  /** Resting stop read for the confirmed market; null = none read yet. */
  restingStop: RestingStopRead | null;
};

type CloseEcho = {
  message: string;
  market: string | null;
  pack: string | undefined;
  arm: string | undefined;
};

const INITIAL_STATE: PanelState = {
  status: null,
  statusReadAtMs: null,
  statusOutOfDate: null,
  sentence: "Entries active",
  errorMessage: null,
  unavailable: false,
  pending: null,
  unknownOutcome: null,
  raiseStopEcho: null,
  closeEcho: null,
  position: null,
  positionError: null,
  restingStop: null,
};

type PanelAction =
  | { type: "status"; status: PaperStatus; askedAtMs: number }
  | { type: "unavailable" }
  | { type: "command-start"; command: CommandName }
  | { type: "live-stop-superseded" }
  | { type: "refusal-withdrawn" }
  | { type: "command-refused"; message: string; outOfDate: string | null }
  | { type: "unknown-outcome"; message: string; outOfDate: string }
  | { type: "position"; position: PaperPosition }
  | { type: "position-failed"; message: string }
  | { type: "resting-stop"; read: RestingStopRead }
  | {
      type: "command-ok";
      status: PaperStatus | null;
      sentence?: EntriesSentence;
      raiseStopEcho?: string | null;
      closeEcho?: string | null;
    };

function sentenceFor(entries_paused: boolean | undefined): EntriesSentence {
  return entries_paused ? "Entries paused" : "Entries active";
}

/**
 * Confirmed market identity for an armed status or position body.
 * Venue, pair and mode must all agree before a position may be shown
 * under a status heading — never another market's cached holdings.
 */
function marketIdentity(
  row: Pick<PaperStatus, "venue" | "pair" | "mode"> | Pick<PaperPosition, "venue" | "pair" | "mode"> | null | undefined,
): string | null {
  if (
    row === null ||
    row === undefined ||
    typeof row.venue !== "string" ||
    row.venue === "" ||
    typeof row.pair !== "string" ||
    row.pair === "" ||
    typeof row.mode !== "string" ||
    row.mode === ""
  ) {
    return null;
  }
  return `${row.venue}\0${row.pair}\0${row.mode}`;
}

function sameArmedMarket(
  status: PaperStatus | null | undefined,
  position: PaperPosition | null | undefined,
): boolean {
  if (status?.armed !== true || position?.armed !== true) {
    return false;
  }
  const left = marketIdentity(status);
  const right = marketIdentity(position);
  return left !== null && right !== null && left === right;
}

function commandLabel(command: CommandName | "arm"): string {
  if (command === "pause") return "Pause new buys";
  if (command === "resume") return "Resume";
  if (command === "arm") return "Start paper run";
  if (command === "raise_stop") return "Raise stop";
  if (command === "close") return "Close position";
  if (command === "stop_live") return "Stop live run";
  return "Stop paper run";
}

/**
 * Shown beside the new-stop input at all times. The backend refuses a stop at
 * or above the last closed bar's close only when it knows that close, and the
 * engine does not record one yet, so a stop above the price is applied and
 * the paper wallet sells on its next check, at that bar's open or lower.
 */
const RAISE_STOP_AT_PRICE_WARNING = "A stop at or above the current price sells on the next check.";

/**
 * The status read is closed-shape (no `stop` on status reads), so the
 * backend's success message is the immediate confirmation of a raised stop.
 * The backend reads it back from the paper wallet after the move: "Stop
 * raised to 170.00 (was 165.67)". The follow-up status read then re-reads
 * the stop in force from `GET /api/v1/paper/details`. A message in the
 * ``… -> <new>`` form reads "raised stop to <new>"; any other message is
 * shown verbatim (see runCommand), never recomputed.
 */
function raiseStopSentenceFromMessage(message: unknown): string | null {
  if (typeof message !== "string") {
    return null;
  }
  const arrow = message.lastIndexOf("-> ");
  if (arrow === -1) {
    return null;
  }
  const tail = message.slice(arrow + 3).trim();
  return tail.length > 0 ? `raised stop to ${tail}` : null;
}

function transportDetail(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason);
}

function isConfirmedOk(result: PaperCommandResult | null | undefined): boolean {
  // Only an explicit backend `ok: true` counts as success; a malformed or
  // flag-less response is interpreted conservatively as not confirmed.
  return result?.ok === true;
}

/** What a close refused because the run shown changed did: nothing. */
const CLOSE_SENT_NOTHING = "The close sent nothing.";

/** Why the status shown is out of date, as the line words it. */
const OUT_OF_DATE = {
  readFailed: "the last status read failed",
  outcomeUnknown: "a command's outcome is not known",
  mayHaveChanged: "a refused command may have changed it",
  runChanged: "the run shown has changed",
} as const;

/**
 * Refusals that say the run shown is no longer the one armed on its market:
 * nothing is armed there (`not_armed`), it was stopped or armed again
 * (`paper_run_changed`), or what is armed there is not a paper run
 * (`stored_mode_not_paper`). They change nothing, yet the status shown is
 * out of date. Other refusals (a freeze, a running tick, nothing to close,
 * no resting stop) say nothing the status shows, so it stays as it was.
 */
const RUN_GONE_REFUSALS: ReadonlySet<string> = new Set([
  "not_armed",
  "paper_run_changed",
  "stored_mode_not_paper",
]);

/** The same run: armed on the same venue, pair and mode, with the same pack and paper arm number. */
function sameRun(shown: PaperStatus, next: PaperStatus): boolean {
  return (
    shown.armed === true &&
    next.armed === true &&
    marketIdentity(shown) !== null &&
    marketIdentity(shown) === marketIdentity(next) &&
    shown.pack_id === next.pack_id &&
    shown.paperArmId === next.paperArmId
  );
}

function refusalMessage(
  command: CommandName | "arm",
  result: PaperCommandResult | null | undefined,
): string {
  return summarizePaperCommandRefusal(commandLabel(command), result).label;
}

function unknownMessage(command: CommandName, reason: unknown): string {
  return (
    `${commandLabel(command)} outcome unknown: ${transportDetail(reason)}. ` +
    "Refresh status to see the server state before retrying."
  );
}

/** Quote asset from a venue pair spelling (mirrors paper ``base_quote``). */
function quoteAssetFromPair(pair: string | undefined): string {
  if (pair === undefined || pair === "") {
    return "";
  }
  if (pair.includes("-")) {
    const parts = pair.split("-");
    if (parts.length === 2 && parts[0] !== "" && parts[1] !== "") {
      return parts[1];
    }
  }
  for (const quote of ["USDT", "USDC", "USD"] as const) {
    if (pair.endsWith(quote) && pair.length > quote.length) {
      return quote;
    }
  }
  return pair.length >= 3 ? pair.slice(-3) : "";
}

/**
 * The owned-position sentence the armed paper branch renders, from the
 * `GET /api/v1/paper/position` body, never computed. The screen rounds for
 * display only (M39.41): free cash to the quote's cents, and a held
 * quantity only past 8 places. With `exact` the sentence quotes the
 * persisted `paper-<venue>.json` strings digit for digit, for its `title`.
 */
function positionSentence(position: PaperPosition, exact = false): string {
  const parts = (position.holdings ?? []).map(
    (row) => `${exact ? row.qty : (formatQuantity(row.qty) ?? row.qty)} ${row.symbol}`,
  );
  const owned = parts.length > 0 ? parts.join(", ") : "no open position";
  const quote = quoteAssetFromPair(position.pair);
  const rounded =
    position.free_cash !== undefined && !exact ? formatMoney(position.free_cash, quote) : null;
  const cash =
    position.free_cash !== undefined
      ? (rounded ?? `${position.free_cash}${quote !== "" ? ` ${quote}` : ""}`)
      : "";
  return cash !== "" ? `Owned position: ${owned} — free cash ${cash}` : `Owned position: ${owned}`;
}

/** The exact position sentence for a `title`, when the rounded one differs. */
function positionTitle(position: PaperPosition): string | undefined {
  const exact = positionSentence(position, true);
  return exact === positionSentence(position) ? undefined : exact;
}

/**
 * A confirmed status for the same market keeps the last stop read (it still
 * says when it was read) until the re-read lands; any other market, or no
 * armed market, drops it at once.
 */
function keptRestingStop(
  next: PaperStatus | null,
  current: RestingStopRead | null,
): RestingStopRead | null {
  if (current === null || next?.armed !== true) {
    return null;
  }
  return marketIdentity(next) === current.identity ? current : null;
}

/**
 * The resting stop line beside the Owned position sentence. The stop is
 * the price `/api/v1/paper/details` serves, through the shared price rule
 * (M39.41: as sent up to 8 places), in the pair's quote asset, with the
 * time this panel read it. A rounded stop keeps its exact price in a
 * `title`. A missing value is 'unavailable'.
 */
function RestingStopLine({
  read,
  readable,
  pair,
}: {
  read: RestingStopRead | null;
  readable: boolean;
  pair: string | undefined;
}): JSX.Element {
  if (read === null && readable) {
    return (
      <p className="kbot-paper-status__empty" data-testid="paper-resting-stop">
        Reading resting stop…
      </p>
    );
  }
  if (read === null || read.kind === "unavailable") {
    return (
      <p className="kbot-paper-status__empty" data-testid="paper-resting-stop">
        Resting stop unavailable
      </p>
    );
  }
  const quote = quoteAssetFromPair(pair);
  const readAt = new Date(read.readAtMs);
  return (
    <p
      className={read.stop !== null ? "kbot-paper-status__pack" : "kbot-paper-status__empty"}
      data-testid="paper-resting-stop"
    >
      {read.stop !== null ? (
        <span title={exactTitle(read.stop, quote, formatPrice(read.stop, quote))}>
          Resting stop {formatPrice(read.stop, quote) ?? `${read.stop}${quote !== "" ? ` ${quote}` : ""}`}
        </span>
      ) : (
        "Resting stop unavailable"
      )}
      , as of <time dateTime={readAt.toISOString()}>{readAt.toLocaleTimeString()}</time>
    </p>
  );
}

/**
 * When this panel last read the status it shows, as a local date and time
 * with seconds and the exact time in `dateTime`, in the panel's ", as of"
 * form for read times. Worded apart from run health's "Last check", which is
 * the journal's latest market check. "Out of date", with its reason, leads
 * while the panel can no longer vouch for that status. Nothing shows until a
 * read is accepted.
 * Not a live region, so it never speaks on its own: the alerts beside it say
 * what failed.
 */
function StatusReadLine({
  atMs,
  outOfDate,
}: {
  atMs: number | null;
  outOfDate: string | null;
}): JSX.Element | null {
  const at = plainTime(atMs, { seconds: true });
  if (at.iso === null) {
    return null;
  }
  return (
    <p className="kbot-paper-status__pack" data-testid="paper-status-read">
      {outOfDate !== null ? <span className="kbot-paper-status__out-of-date">Out of date: {outOfDate}. </span> : null}
      Status read, as of <time dateTime={at.iso}>{at.text}</time>
    </p>
  );
}

/**
 * POST ``paper.raise_stop`` with the same command envelope the paper client
 * uses, dispatched directly from the panel: deliberately not a PaperClient
 * method so this slice touches no client surface. Refusals arrive as
 * HTTP 200 bodies with ``ok: false``; a non-2xx response is a transport
 * failure and maps to the unknown-outcome path, exactly like disarm.
 */
async function postRaiseStop(
  venue: string,
  pair: string,
  newStop: string,
): Promise<PaperCommandResult> {
  const response = await fetch("/api/v1/commands", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command: "paper.raise_stop",
      payload: { venue, pair, new_stop: newStop },
    }),
  });
  if (!response.ok) {
    throw new Error(`paper.raise_stop failed: ${response.status}`);
  }
  return (await response.json()) as PaperCommandResult;
}

/**
 * POST ``positions.close`` with the pair the operator typed back, the same
 * way as ``postRaiseStop`` (not a PaperClient method). The backend checks
 * the typed pair itself and refuses with HTTP 200 ``ok: false`` bodies; a
 * non-2xx response is a transport failure and maps to the unknown-outcome
 * path. Never retried: a close is never sent twice.
 *
 * ``armId`` is the paper arm number of the run the status showed, when it
 * showed one: the backend then refuses to close any other run
 * (``paper_run_changed``). Without it the body is unchanged.
 */
async function postClosePosition(
  venue: string,
  pair: string,
  confirmation: string,
  armId?: string,
): Promise<PaperCommandResult> {
  const response = await fetch("/api/v1/commands", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command: "positions.close",
      payload: {
        venue,
        pair,
        confirmation,
        ...(armId !== undefined ? { arm_id: armId } : {}),
      },
    }),
  });
  if (!response.ok) {
    throw new Error(`positions.close failed: ${response.status}`);
  }
  return (await response.json()) as PaperCommandResult;
}

const LIVE_CLOSE_UNKNOWN =
  "The workstation got no answer, so it is not known whether the close was sent, and this run's stop may already be cancelled. A close that was sent is never sent again: Krellbot settles it from the exchange's own record and refuses another Close on this exchange until then. More → Operations → Unresolved orders lists it.";

function liveCloseMessage(code: string, message: string): string {
  switch (code) {
    case "live_disabled":
      return "Live orders are turned off where this Krellbot runs, so nothing was cancelled or sent. The live trading guide, linked from Deploy, explains this setting.";
    case "live_not_authorized":
      return "This run's exchange and pair have no current live authorization, so nothing was cancelled or sent. Live authorization is in More → Operations.";
    case "venue_rejected":
    case "close_held":
      return message + " Until then this position has no stop at the exchange. Check that a replacement stop is in place.";
    case "outcome_unknown":
      return message + " Its stop was cancelled first, so if the sell did not go through, the position has no stop until the close is settled.";
    case "stop_cancel_failed":
    case "stop_cancel_unreconciled":
      return message + " Stop coverage is unknown. Check the exchange.";
    default:
      return message;
  }
}

// Navigation can unmount even StatusPanel. Keep only the last operation per
// market in this tab. A typed confirmation never leaves its session and run.
type CloseState = { pending: true } | { pending: false; text: string; ok: boolean; armRef?: string };
type EntryAnswer = { ok: boolean; text: string; check?: boolean };
const entryRequests = new Set<string>();
const liveCloses = new Map<string, CloseState>();
const liveListeners = new Set<() => void>();

function subscribeLive(listener: () => void) {
  liveListeners.add(listener);
  return () => { liveListeners.delete(listener); };
}

function publishClose(market: string, state: CloseState) {
  liveCloses.set(market, state);
  liveListeners.forEach((notify) => notify());
}

function markEntryRequest(ref: string, pending: boolean) {
  if (pending) entryRequests.add(ref);
  else entryRequests.delete(ref);
  liveListeners.forEach((notify) => notify());
}

function LiveClosePanel({
  venue, pair, pack, paused, armRef, runRef, operatorHeld, stale, onChanged, onRefresh, stopping, stopInFlight, renderStop,
}: {
  venue: string;
  pair: string;
  pack: string;
  paused?: boolean;
  armRef?: string;
  runRef?: string;
  operatorHeld?: boolean;
  stale: boolean;
  onChanged: () => void;
  onRefresh: (changed?: boolean) => Promise<void>;
  stopping: boolean;
  stopInFlight: () => boolean;
  renderStop: (venue: string, closing: boolean) => JSX.Element;
}) {
  const disclosure = useId();
  const entryDisclosure = useId();
  const [typed, setTyped] = useState("");
  const market = JSON.stringify([venue, pair]);
  const operation = useSyncExternalStore(subscribeLive, () => liveCloses.get(market));
  const pending = operation?.pending === true;
  const answer = operation && !operation.pending && operation.armRef === armRef ? operation : null;
  const changing = useSyncExternalStore(subscribeLive, () => !!armRef && entryRequests.has(armRef));
  const [entryAnswer, setEntryAnswer] = useState<EntryAnswer | null>(() => changing
    ? { ok: false, check: true, text: "A request was pending when you opened this run. Refresh status to check new buys." }
    : null);
  // A restore or other safety hold alone is never an invitation to resume.
  const action = armRef && runRef && /^[0-9a-f]{64}$/.test(runRef)
    ? paused === true && operatorHeld === true ? "resume"
      : paused === false && operatorHeld === false ? "pause" : null
    : null;
  const mounted = useRef(false);
  useLayoutEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  async function changeEntries() {
    if (!armRef || !runRef || !action || stale || entryAnswer?.check || stopInFlight() ||
        entryRequests.has(armRef) || liveCloses.get(market)?.pending) return;
    markEntryRequest(armRef, true);
    setTyped("");
    setEntryAnswer(null);
    try {
      const resume = action === "resume";
      const result = await postLiveControl(venue, pair, {
        command: resume ? "live.resume_entries" : "live.pause_entries", runRef,
      });
      if (!mounted.current) return;
      if (!result || typeof result.message !== "string" || !result.message.trim() ||
          typeof result.code !== "string" || !result.code.trim() ||
          (result.schema_version !== undefined && result.schema_version !== "1")) {
        throw new Error("Unrecognized answer");
      }
      if (result.ok === false && result.effect === "refused") {
        const check = ["armed_again", "not_armed", "stored_mode_not_live", "live_pause_unavailable"].includes(result.code);
        setEntryAnswer({ ok: false, text: result.message, check });
        return;
      }
      const changed = result.effect === "changed" && result.code === (resume ? "entries_resumed" : "entries_paused");
      const unchanged = result.effect === "unchanged" && result.code === (resume ? "already_resumed" : "already_paused");
      if (result.ok !== true || (!changed && !unchanged)) throw new Error("Unconfirmed change");
      // Only status decides which control to offer next, including after a Close.
      await onRefresh(changed);
      if (mounted.current) setEntryAnswer({ ok: true, text: result.message });
    } catch {
      if (mounted.current) setEntryAnswer({
        ok: false, check: true,
        text: "Live control outcome unknown. Refresh status before acting on new buys again.",
      });
    } finally {
      markEntryRequest(armRef, false);
    }
  }

  async function close() {
    if (stopInFlight() || liveCloses.get(market)?.pending || (armRef && entryRequests.has(armRef)) || typed !== pair) return;
    if (!entryAnswer?.check) setEntryAnswer(null);
    publishClose(market, { pending: true });
    let result: PaperCommandResult | null;
    try {
      result = await postClosePosition(venue, pair, typed);
    } catch {
      result = null;
    }

    if (
      typeof result?.ok !== "boolean" ||
      typeof result.code !== "string" || !result.code ||
      typeof result.message !== "string" || !result.message.trim() ||
      (result.effect !== "changed" && result.effect !== "refused") ||
      (result.ok && result.effect !== "changed")
    ) {
      if (mounted.current) setTyped("");
      publishClose(market, { pending: false, armRef, text: LIVE_CLOSE_UNKNOWN, ok: false });
      return;
    }
    publishClose(market, { pending: false, armRef, text: liveCloseMessage(result.code, result.message), ok: result.ok });
    if (mounted.current && result.effect === "changed") {
      setTyped("");
      onChanged();
    }
  }

  return (
    <>
      <section className="kbot-paper-status" aria-label="Live controls">
        <header className="kbot-paper-status__head">
          <h2 className="kbot-paper-status__title">Live status</h2>
          <p className="kbot-paper-status__next">{action
            ? "Manage new buys, close the position or stop this run."
            : "Next: close the position, or engage the kill switch in Operations"}</p>
        </header>
        <div className="kbot-paper-status__body">
          <p className="kbot-paper-status__identity">{pack} · {venue} · {pair}</p>
          {paused && !changing && !entryAnswer?.check && !stale && <p>New buys on this run are off.</p>}
          {action ? (
            <>
              <button
                key={action}
                type="button"
                className="kbot-paper-status__action kbot-paper-status__action--caution"
                aria-describedby={entryDisclosure}
                disabled={pending || stopping || changing || stale || entryAnswer?.check}
                onClick={() => void changeEntries()}
              >
                {action === "pause" ? "Pause new buys" : "Resume new buys"}
              </button>
              <p id={entryDisclosure}>{action === "pause"
                ? "Pause blocks new buys for this run only. Exits, stop repair, reconciliation and Close keep working."
                : "Resume lifts the Pause or Close hold. This run can buy real coins again only if every safety check passes."}</p>
            </>
          ) : (
            <p>{paused && operatorHeld === false
              ? "A separate safety hold keeps new buys off. Resume cannot lift it."
              : "Pause and Resume are unavailable for this run."}</p>
          )}
          <p>The kill switch in Operations stops new buys on every live run.</p>
          {entryAnswer && !changing && !stale && (
            <>
              <p role={entryAnswer.ok ? "status" : "alert"}>{entryAnswer.text}</p>
              {entryAnswer.check && (
                <button type="button" disabled={pending || stopping || changing} onClick={() => {
                  void onRefresh().then(() => { if (mounted.current) setEntryAnswer(null); });
                }}>Refresh status</button>
              )}
            </>
          )}
          <div className="kbot-paper-status__close">
            <label>
              Type {pair} to close the position
              <input
                type="text"
                autoComplete="off"
                spellCheck={false}
                disabled={pending || stopping || changing}
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
              />
            </label>
            <button
              type="button"
              className="kbot-paper-status__action kbot-paper-status__action--caution"
              disabled={pending || stopping || changing || typed !== pair}
              aria-describedby={disclosure}
              onClick={() => void close()}
            >
              {pending ? "Closing…" : "Close position"}
            </button>
            <p id={disclosure}>{LIVE_CLOSE_POSITION_DISCLOSURE} {runRef
              ? "After a close, new buys stay off until you choose Resume new buys and all safety checks pass."
              : "After a close this run buys nothing more until it is stopped and armed again."}</p>
          </div>
          {answer && <p role={answer.ok ? "status" : "alert"}>{answer.text}</p>}
        </div>
      </section>
      {renderStop(venue, pending || changing)}
    </>
  );
}

/**
 * POST one explicit live control, the same way as
 * ``postClosePosition`` (not a PaperClient method). The engine reads the
 * stored record, so only a live run is stopped; refusals arrive as HTTP 200
 * ``ok: false`` bodies. A non-2xx response is a transport failure and maps to
 * the unknown-outcome path. Never retried.
 */
async function postLiveControl(
  venue: string, pair: string,
  control: { command: "live.disarm" } | { command: "live.pause_entries" | "live.resume_entries"; runRef: string },
): Promise<PaperCommandResult> {
  const { command } = control;
  const response = await fetch("/api/v1/commands", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command,
      payload: control.command === "live.disarm" ? { venue, pair } : { venue, pair, live_run_ref: control.runRef },
    }),
  });
  if (!response.ok) {
    throw new Error(`${command} failed: ${response.status}`);
  }
  return (await response.json()) as PaperCommandResult;
}

/*
 * What Stop live run does, said beside the control, and what a live stop
 * left, said after it.
 *
 * Engine evidence: ``live.disarm`` is ``application.paper.stop_live_run``. It
 * removes the stored live record through ``run.remove_armed``, as
 * ``run.disarm_pack`` does, and sends nothing to the exchange: no order is
 * sent, cancelled or placed. ``run.tick`` evaluates armed records only, so
 * afterwards Krellbot no longer manages the position: nothing raises or
 * re-places a stop for it or acts on an exit signal for it, and Close
 * position has no arm to close. A stop resting at the exchange still sells
 * if the price reaches it. Neither this panel nor the engine reads whether
 * one rests (a Close cancels the stop before it sells, so a Close the
 * exchange refused or that was held leaves none, and a stop may have
 * executed or been cancelled by hand), so the words say "any stop".
 */

/** "trend-follow on Kraken · SUI/USD", or as much of it as the status names. */
function liveRunLabel(row: Pick<PaperStatus, "pack_id" | "venue" | "pair"> | null | undefined): string {
  const market = row?.venue && row.pair ? formatMarket({ venue: row.venue, pair: row.pair }) : "";
  return [row?.pack_id ?? "the live run", market].filter((part) => part !== "").join(" on ");
}

function liveStopDisclosure(venue: string): string {
  const where = formatVenueName(venue);
  return (
    `Stop live run removes the arm only and sends nothing to ${where}. Any position this run holds on ${where} ` +
    "stays open, and any stop resting there for it stays and can still sell. After the stop, Krellbot no longer " +
    "manages that position: it raises or re-places no stop for it and acts on no exit signal. To end it, close " +
    `the position and cancel any stop left for it on ${where}.`
  );
}

function liveStoppedNote(stopped: PaperStatus | null): string {
  const where = stopped?.venue ? formatVenueName(stopped.venue) : "the exchange";
  return (
    `Stopped ${liveRunLabel(stopped)}. Nothing was sent to ${where}: any position the run held there stays ` +
    "open, and any stop resting there for it stays and can still sell. Krellbot no longer manages that position " +
    `or re-places a stop for it. To end it, close the position and cancel any stop left for it on ${where}.`
  );
}

/**
 * ``GET /api/v1/paper/daily-loss-limit``: the run's daily loss limit and the
 * entry gate as of its last tick. Values are decimal strings from the run's
 * recorded fills, quoted, never recomputed.
 */
type DailyLossLimitRead = {
  armed?: boolean;
  daily_loss_limit_pct?: string | null;
  limit_amount?: string | null;
  code?: string | null;
  reason?: string | null;
};

const DAILY_LOSS_LIMIT_COMMAND = "risk.set_daily_loss_limit";

/** A plain decimal percent above 0 and at most 100; the backend re-checks it exactly. */
export function isValidLossLimitPct(value: string): boolean {
  return DECIMAL_PATTERN.test(value) && Number(value) > 0 && Number(value) <= 100;
}

async function readDailyLossLimit(venue: string, pair: string): Promise<DailyLossLimitRead> {
  const params = new URLSearchParams({ venue, pair });
  const response = await fetch(`/api/v1/paper/daily-loss-limit?${params.toString()}`, {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    throw new Error(`daily loss limit read failed: ${response.status}`);
  }
  return (await response.json()) as DailyLossLimitRead;
}

/** POST ``risk.set_daily_loss_limit``; ``pct: null`` turns the limit off. */
async function postDailyLossLimit(
  venue: string,
  pair: string,
  pct: string | null,
): Promise<PaperCommandResult> {
  const response = await fetch("/api/v1/commands", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command: DAILY_LOSS_LIMIT_COMMAND,
      payload: { venue, pair, pct },
    }),
  });
  if (!response.ok) {
    throw new Error(`${DAILY_LOSS_LIMIT_COMMAND} failed: ${response.status}`);
  }
  return (await response.json()) as PaperCommandResult;
}

function dailyLossLimitSentence(read: DailyLossLimitRead): string {
  const pct = read.daily_loss_limit_pct ?? null;
  if (pct === null) {
    return "Off. New buys are never held for a daily loss.";
  }
  // The amount is the typed percent of the typed starting cash: cents, without ".00".
  const limit =
    typeof read.limit_amount === "string" && read.limit_amount !== ""
      ? `${pct}% of starting cash (${formatWholeOrCents(read.limit_amount) ?? read.limit_amount})`
      : `${pct}% of starting cash`;
  if (read.code === "daily_loss_limit" || read.code === "loss_limit_unavailable") {
    return refusalSentence(read.code, { limit, reason: read.reason });
  }
  return `Limit: ${limit}. When today's loss reaches it, new buys stop until 00:00 UTC; exits and stops keep running.`;
}

/**
 * The run's optional daily loss limit, collapsed by default. It reads the
 * limit only when opened (one read per open or confirmed change, never
 * polling), and changes it only through the authenticated command; the
 * backend is the single validator and its refusal message is shown as-is.
 */
function DailyLossLimitControl({
  venue,
  pair,
  refreshKey = 0,
  client,
  onChanged,
}: {
  venue: string;
  pair: string;
  /** Bumped when the panel re-reads for Run: an open control reads once more. */
  refreshKey?: number;
  /** The panel's client: its validated `getDailyLossLimit` read, when it has one. */
  client?: Partial<PaperDailyLossLimitClient>;
  /** A backend-confirmed change, so every entries line re-reads the hold at once. */
  onChanged?: () => void;
}): JSX.Element {
  const bodyId = useId();
  const inputId = useId();
  const [open, setOpen] = useState(false);
  const [read, setRead] = useState<DailyLossLimitRead | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const [value, setValue] = useState("");
  const [pending, setPending] = useState(false);
  const [echo, setEcho] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [unknown, setUnknown] = useState<string | null>(null);
  const inFlightRef = useRef(false);
  // A late read for a superseded request or another market never lands.
  const readEpochRef = useRef(0);

  const load = useCallback(async (): Promise<void> => {
    const epoch = ++readEpochRef.current;
    setReadError(null);
    try {
      // One fetcher for the route: the client's validated read when present.
      const next: DailyLossLimitRead =
        typeof client?.getDailyLossLimit === "function"
          ? await client.getDailyLossLimit({ venue, pair })
          : await readDailyLossLimit(venue, pair);
      if (epoch !== readEpochRef.current) {
        return;
      }
      setRead(next);
      setValue(next.daily_loss_limit_pct ?? "");
    } catch (reason) {
      if (epoch !== readEpochRef.current) {
        return;
      }
      // A failed read is unknown, never an "off" claim.
      setRead(null);
      setReadError(transportDetail(reason));
    }
  }, [venue, pair, client]);

  useEffect(() => {
    if (open) {
      void load();
    }
    return () => {
      readEpochRef.current += 1;
    };
  }, [open, load]);

  // Mount is not a bump; a closed control reads when opened, and a change in
  // flight ends with its own read.
  const lastRefreshKeyRef = useRef(refreshKey);
  useEffect(() => {
    if (refreshKey === lastRefreshKeyRef.current) {
      return;
    }
    lastRefreshKeyRef.current = refreshKey;
    if (open && !inFlightRef.current) {
      void load();
    }
  }, [refreshKey]);

  const submit = async (pct: string | null): Promise<void> => {
    if (inFlightRef.current) {
      return;
    }
    inFlightRef.current = true;
    setPending(true);
    setEcho(null);
    setRefusal(null);
    setUnknown(null);
    try {
      let result: PaperCommandResult;
      try {
        result = await postDailyLossLimit(venue, pair, pct);
      } catch (reason) {
        // The command may or may not have been applied: no optimistic state, no retry.
        setUnknown(
          `Daily loss limit outcome unknown: ${transportDetail(reason)}. ` +
            "Read the limit again before retrying.",
        );
        return;
      }
      if (!isConfirmedOk(result)) {
        setRefusal(summarizePaperCommandRefusal("Daily loss limit", result).label);
        return;
      }
      setEcho(typeof result.message === "string" && result.message !== "" ? result.message : null);
      // The change may have lifted or set a hold: every entries line reads it again now.
      onChanged?.();
      await load();
    } finally {
      setPending(false);
      inFlightRef.current = false;
    }
  };

  const valid = isValidLossLimitPct(value);
  const limitSet = typeof read?.daily_loss_limit_pct === "string";

  return (
    <div className="kbot-paper-status__loss-limit" data-testid="paper-daily-loss-limit">
      <button
        type="button"
        className="kbot-paper-status__action"
        aria-expanded={open}
        aria-controls={bodyId}
        data-testid="paper-daily-loss-limit-toggle"
        onClick={() => {
          setOpen((current) => !current);
        }}
      >
        Daily loss limit
      </button>
      {open ? (
        <div id={bodyId} role="region" aria-label="Daily loss limit" data-testid="paper-daily-loss-limit-body">
          {readError !== null ? (
            <p
              className="kbot-paper-status__empty"
              role="alert"
              data-testid="paper-daily-loss-limit-unavailable"
            >
              Daily loss limit unavailable: {readError}
            </p>
          ) : read === null ? (
            <p className="kbot-paper-status__empty" data-testid="paper-daily-loss-limit-loading">
              Reading daily loss limit…
            </p>
          ) : (
            <p className="kbot-paper-status__empty" data-testid="paper-daily-loss-limit-state">
              {dailyLossLimitSentence(read)}
            </p>
          )}
          {/* The same inline field + action layout as the stop control. */}
          <div className="kbot-paper-status__raise-stop">
            <label className="kbot-paper-status__field" htmlFor={inputId}>
              Daily loss limit, % of starting cash
              <input
                id={inputId}
                className="kbot-paper-status__input"
                data-testid="paper-daily-loss-limit-input"
                type="text"
                inputMode="decimal"
                value={value}
                onChange={(event) => {
                  setValue(event.target.value);
                }}
                disabled={pending}
              />
            </label>
            <button
              type="button"
              className="kbot-paper-status__action"
              data-testid="paper-daily-loss-limit-apply"
              disabled={pending || !valid}
              onClick={() => {
                void submit(value);
              }}
            >
              {pending ? "Saving…" : "Set limit"}
            </button>
            {limitSet ? (
              <button
                type="button"
                className="kbot-paper-status__action"
                data-testid="paper-daily-loss-limit-off"
                disabled={pending}
                onClick={() => {
                  void submit(null);
                }}
              >
                Turn off
              </button>
            ) : null}
            {value !== "" && !valid ? (
              <p className="kbot-paper-status__error" data-testid="paper-daily-loss-limit-error">
                Enter a percent above 0 and at most 100, e.g. 5 or 2.5
              </p>
            ) : null}
          </div>
          {echo !== null ? <p data-testid="paper-daily-loss-limit-ok">{echo}</p> : null}
          {unknown !== null ? (
            <p className="kbot-paper-status__unknown" role="alert" data-testid="paper-daily-loss-limit-unknown">
              {unknown}
            </p>
          ) : null}
          {refusal !== null ? (
            <p className="kbot-paper-status__error" role="alert" data-testid="paper-daily-loss-limit-refused">
              {refusal}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/**
 * What held keyboard focus when the panel's own Stop was pressed, and whether
 * focus has gone anywhere else since, watched until the stop is answered.
 */
type StopFocus = {
  readonly owner: Element | null;
  /** Whether the last element to take focus since Stop was something other than ``owner``. */
  readonly moved: () => boolean;
  /** Stop watching; ``moved`` keeps its last answer. */
  readonly release: () => void;
};

/** Start watching focus as the panel's own Stop is pressed. */
function watchStopFocus(doc: Document): StopFocus {
  const owner = doc.activeElement;
  let moved = false;
  const watching = new AbortController();
  doc.addEventListener(
    "focusin",
    (event) => {
      moved = event.target !== owner;
    },
    { capture: true, signal: watching.signal },
  );
  return { owner, moved: () => moved, release: () => watching.abort() };
}

/**
 * Whether the Stop interaction still holds keyboard focus: nothing else has
 * taken focus since Stop was pressed, and focus is still on what had it, or
 * on nothing because that button was disabled or left the page with the run
 * it stopped. Focus that went anywhere else means the person moved on while
 * the stop was answered (opened the header's More menu, or moved to another
 * control), and it stays where they put it, even if they then left that
 * control for nothing focusable.
 */
function stopStillHoldsFocus(stop: StopFocus, doc: Document): boolean {
  if (stop.moved()) {
    return false;
  }
  const active = doc.activeElement;
  return active === stop.owner || active === null || active === doc.body || active === doc.documentElement;
}

/**
 * What a stop did, in a polite live region at the top of the panel. After the
 * panel's own Stop it takes focus, so a second press never lands on another
 * run's Stop button, but only if the Stop interaction still holds focus when
 * the note is shown: focus the person moved meanwhile, and a menu they
 * opened, are left as they are, and the note is still announced. A stop
 * made elsewhere (the fleet, the armed records) leaves focus where it is.
 */
function StoppedNote({
  text,
  title,
  focusFrom,
  beside,
}: {
  text: string;
  title?: string;
  focusFrom: StopFocus | null;
  /** A sentence shown just after the note and read with it as its description. */
  beside?: string;
}): JSX.Element {
  const ref = useRef<HTMLDivElement>(null);
  const besideId = useId();
  useLayoutEffect(() => {
    const note = ref.current;
    if (note !== null && focusFrom !== null && stopStillHoldsFocus(focusFrom, note.ownerDocument)) {
      note.focus();
    }
  }, [text, focusFrom]);
  return (
    <>
      <div
        ref={ref}
        role="status"
        tabIndex={-1}
        className="kbot-paper-status__stopped-note"
        data-testid="paper-status-stopped-note"
        aria-describedby={beside !== undefined ? besideId : undefined}
      >
        <p title={title}>{text}</p>
      </div>
      {beside !== undefined ? (
        <p id={besideId} data-testid="paper-status-stopped-note-beside">
          {beside}
        </p>
      ) : null}
    </>
  );
}

/**
 * Whether a re-read says the run the panel showed is no longer armed: it was
 * armed, the read was for that same run, and the read finds nothing armed
 * there. A read for no run in particular gets the first run still going, so
 * it counts only when nothing is left; a switch to another run there shows
 * without a note. After a close refused because the run shown changed, the
 * read decides by that run itself instead (`sameRun`).
 */
function stoppedSinceShown(
  shown: PaperStatus | null,
  next: PaperStatus,
  select: PaperStatusSelect | undefined,
): boolean {
  if (shown?.armed !== true || !shown.venue || !shown.pair || next.armed === true) {
    return false;
  }
  return select === undefined || (select.venue === shown.venue && select.pair === shown.pair);
}

function marketLabel(row: Pick<PaperStatus, "pack_id" | "venue" | "pair"> | null | undefined): string {
  return `${row?.pack_id ?? "paper run"} on ${row?.venue ?? ""} ${row?.pair ?? ""}`.replace(/ +/g, " ").trim();
}

/**
 * What a just-stopped run left in its paper wallet, as the stop note's
 * sentence and, when the sentence is rounded, its exact form for a `title`;
 * null when nothing is left or it cannot be read. Never throws.
 */
async function leftInPlaceNote(
  client: PaperClient,
  stopped: PaperStatus | null,
): Promise<{ text: string; exact: string | undefined } | null> {
  const read = client.getLeftInPlace;
  if (typeof read !== "function" || !stopped?.venue || !stopped.pair) {
    return null;
  }
  const { venue, pair, pack_id } = stopped;
  try {
    const runs = await read.call(client, { venue, pair });
    const run = runs.find(
      (row) =>
        row.venue === venue && row.pair === pair && (pack_id === undefined || row.pack_id === pack_id),
    );
    return run !== undefined
      ? {
          text: leftInPlaceSentence(run.left_in_place, false, "confirmed-stop"),
          exact: leftInPlaceTitle(run.left_in_place, "confirmed-stop"),
        }
      : null;
  } catch {
    return null;
  }
}

function reducer(state: PanelState, action: PanelAction): PanelState {
  switch (action.type) {
    case "status": {
      const next = action.status;
      // Keep a cached owned position only when the confirmed status still
      // names the same venue/pair/mode. A market change (or disarm)
      // invalidates the sentence immediately — never show another
      // market's holdings under the new heading while a fresh read is
      // in flight.
      const keepPosition =
        next.armed === true && sameArmedMarket(next, state.position);
      const keepError =
        next.armed === true &&
        state.positionError !== null &&
        marketIdentity(next) !== null &&
        marketIdentity(state.status) === marketIdentity(next);
      return {
        ...state,
        status: next,
        statusReadAtMs: action.askedAtMs,
        statusOutOfDate: null,
        // A Close receipt, and what its loss check found, stays only with
        // the same armed market, pack and paper arm.
        closeEcho:
          next.armed === true &&
          state.closeEcho !== null &&
          state.closeEcho.market !== null &&
          state.closeEcho.market === marketIdentity(next) &&
          state.closeEcho.pack === next.pack_id &&
          state.closeEcho.arm === next.paperArmId
            ? state.closeEcho
            : null,
        unavailable: false,
        unknownOutcome: null,
        sentence: next.armed ? sentenceFor(next.entries_paused) : state.sentence,
        position: keepPosition ? state.position : null,
        positionError: keepError ? state.positionError : null,
        // A refusal speaks of the market it was given on: it never stays
        // under another venue, pair or mode, or beside no run at all.
        errorMessage: marketIdentity(state.status) !== marketIdentity(next) ? null : state.errorMessage,
        restingStop: keptRestingStop(next, state.restingStop),
      };
    }
    case "unavailable": {
      // Availability is unknown: drop the cached status rather than keep
      // acting on it, and never manufacture an unarmed response.
      return {
        ...state,
        status: null,
        statusReadAtMs: null,
        statusOutOfDate: null,
        unavailable: true,
        unknownOutcome: null,
        position: null,
        positionError: null,
        restingStop: null,
      };
    }
    case "resting-stop": {
      // A read started for another market than the one now confirmed is
      // dropped: never another market's stop under this heading.
      if (marketIdentity(state.status) !== action.read.identity) {
        return state;
      }
      return { ...state, restingStop: action.read };
    }
    case "refusal-withdrawn":
      // The refusal spoke of a run that is gone: it is not left under
      // another run, or beside one its words are not true of.
      return { ...state, errorMessage: null };
    case "live-stop-superseded":
      return state.pending === "stop_live" ? { ...state, pending: null } : state;
    case "command-start": {
      return {
        ...state,
        pending: action.command,
        errorMessage: null,
        unknownOutcome: null,
        raiseStopEcho: null,
        closeEcho: null,
      };
    }
    case "command-refused": {
      return {
        ...state,
        pending: null,
        errorMessage: action.message,
        statusOutOfDate: action.outOfDate ?? state.statusOutOfDate,
      };
    }
    case "unknown-outcome": {
      // Transport threw: the command may or may not have been applied.
      // Keep the last confirmed state, never claim success or disarm, and
      // never retry the command automatically. A failed status read lands
      // here too. Either way the status shown is out of date.
      return { ...state, pending: null, unknownOutcome: action.message, statusOutOfDate: action.outOfDate };
    }
    case "position": {
      // An independent position read is accepted only when its
      // venue/pair/mode agrees with the current confirmed status.
      // Otherwise surface a mismatch — never another market's cash or
      // holdings, and never a manufactured zero position.
      if (!sameArmedMarket(state.status, action.position)) {
        return {
          ...state,
          position: null,
          positionError:
            "Owned position does not match the current armed market",
        };
      }
      return { ...state, position: action.position, positionError: null };
    }
    case "position-failed": {
      // A refused wire variant or a failed read is surfaced, never
      // rendered as a zero position.
      return { ...state, position: null, positionError: action.message };
    }
    case "command-ok": {
      const nextStatus = action.status;
      const keepPosition =
        nextStatus?.armed === true &&
        sameArmedMarket(nextStatus, state.position);
      const keepError =
        nextStatus?.armed === true &&
        state.positionError !== null &&
        marketIdentity(nextStatus) !== null &&
        marketIdentity(state.status) === marketIdentity(nextStatus);
      return {
        ...state,
        pending: null,
        errorMessage: null,
        unknownOutcome: null,
        status: nextStatus,
        sentence: action.sentence ?? state.sentence,
        raiseStopEcho: action.raiseStopEcho ?? state.raiseStopEcho,
        closeEcho: action.closeEcho
          ? {
              message: action.closeEcho,
              market: marketIdentity(nextStatus),
              pack: nextStatus?.pack_id,
              arm: nextStatus?.paperArmId,
            }
          : state.closeEcho,
        position: keepPosition ? state.position : null,
        positionError: keepError ? state.positionError : null,
        restingStop: keptRestingStop(nextStatus, state.restingStop),
      };
    }
  }
}

// ---- M30.5: next-entry size preview ------------------------------------------
//
// What the next paper tick would buy, read from `GET /api/v1/paper/size-preview`
// for the armed run (Paper status) or for the strategy and balance in the arm
// form. The engine sizes it exactly as the tick does; the screen only rounds,
// through the shared format helpers, and keeps the exact values in a `title`.
// Paper and derived: never a market result. The read never arms anything.

type SizePreviewRead =
  | { kind: "reading" }
  | { kind: "read"; preview: PaperSizePreview }
  | { kind: "unavailable" };

const SIZE_PREVIEW_LABEL = "Next paper buy (derived)";
const SIZE_PREVIEW_UNAVAILABLE = "Next paper buy size unavailable.";
// Typing a balance reads once the person pauses, not on every key.
const ARM_FORM_SIZE_PREVIEW_DELAY_MS = 250;
// A balance the preview route takes: a plain decimal, at most 18 digits each side.
const PREVIEW_BALANCE = /^(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,18})?$/;

function previewMoney(value: string, quote: string, exact: boolean): string {
  const unit = quote !== "" ? ` ${quote}` : "";
  return exact ? `${value}${unit}` : (formatMoney(value, quote) ?? `${value}${unit}`);
}

function previewQuantity(value: string, base: string, exact: boolean): string {
  const unit = base !== "" ? ` ${base}` : "";
  return exact ? `${value}${unit}` : (formatQuantity(value, base) ?? `${value}${unit}`);
}

function previewPrice(value: string, quote: string, exact: boolean): string {
  const unit = quote !== "" ? ` ${quote}` : "";
  return exact ? `${value}${unit}` : (formatPrice(value, quote) ?? `${value}${unit}`);
}

/** The run's risk cap, a typed percent: cents, without ".00" when whole. */
function previewPercent(value: string, exact: boolean): string {
  return exact ? `${value}%` : `${formatWholeOrCents(value) ?? value}%`;
}

/** Shown under the arm form's preview: it sizes the buy, it doesn't check the arm. */
export const SIZE_PREVIEW_NOT_AN_ARM_CHECK =
  "This is a size preview, not an arm check: starting the run can still be refused.";

/**
 * The preview's main sentence in plain words. With `exact` it quotes the
 * engine's strings digit for digit, for the `title`.
 */
export function sizePreviewSentence(preview: PaperSizePreview, exact = false, armForm = false): string {
  const { base, quote } = preview;
  switch (preview.state) {
    case "sized": {
      if (preview.would_skip === "insufficient_cash" && preview.budget !== null) {
        return `${SIZE_PREVIEW_LABEL}: skipped. The ${previewMoney(preview.budget, quote, exact)} budget is under this exchange's minimum order.`;
      }
      if (preview.qty === null || preview.notional === null) {
        return SIZE_PREVIEW_UNAVAILABLE;
      }
      const size = `${previewQuantity(preview.qty, base, exact)}, about ${previewMoney(preview.notional, quote, exact)}`;
      if (preview.would_skip === "minimum_not_met") {
        return `${SIZE_PREVIEW_LABEL}: skipped. ${size}, is under this exchange's minimum order.`;
      }
      return `${SIZE_PREVIEW_LABEL}: ${size} at the last saved close.`;
    }
    case "scheduled":
      return "Scheduled paper buys can add to an open position. Check Operations for each installment, skip and remaining budget.";
    case "holding":
      return armForm
        ? "This strategy's stopped run left a position on this market. Armed again, it holds that and buys nothing until it sells."
        : "No paper buy is sized while this run holds a position. Its next buy is sized after it sells, from the cash free then.";
    case "no_price":
      return "No price yet: no price is saved for this market. A backtest or a price import of this market saves one; paper runs don't save prices.";
    case "no_rules":
      return "Next paper buy size not known yet: this exchange's order minimums are not saved on this computer.";
    case "rules_stale":
      return "Next paper buy size not known yet: this exchange's saved order minimums are out of date. The next scheduled check refreshes them.";
    case "not_armed":
      return `${SIZE_PREVIEW_UNAVAILABLE.slice(0, -1)}: this run is no longer armed.`;
    case "already_armed":
      return "A paper run already trades this market. Start compares this revision with it first; another strategy can't start here.";
    case "wallet_unreadable":
      return `${SIZE_PREVIEW_UNAVAILABLE.slice(0, -1)}: the paper wallet couldn't be read.`;
  }
}

/**
 * What the size rests on: the budget, the exchange's minimums and steps, and
 * the close it was priced at. Null when nothing is known.
 */
export function sizePreviewTerms(preview: PaperSizePreview, exact = false): string | null {
  const { base, quote } = preview;
  const parts: string[] = [];
  if (preview.budget !== null) {
    const of =
      preview.cap_pct !== null && preview.free_cash !== null
        ? `: ${previewPercent(preview.cap_pct, exact)} of ${previewMoney(preview.free_cash, quote, exact)} free paper cash`
        : "";
    parts.push(`Budget ${previewMoney(preview.budget, quote, exact)}${of}.`);
  }
  if (preview.min_quantity !== null && preview.min_notional !== null) {
    parts.push(
      `Exchange minimum ${previewQuantity(preview.min_quantity, base, exact)} and ${previewMoney(preview.min_notional, quote, exact)}.`,
    );
  }
  if (preview.quantity_increment !== null && preview.price_increment !== null) {
    parts.push(
      `Sizes step by ${previewQuantity(preview.quantity_increment, base, exact)}, prices by ${previewPrice(preview.price_increment, quote, exact)}.`,
    );
  }
  if (preview.close !== null) {
    const bar = plainTime(preview.close_ts_ms);
    const opened = bar.iso !== null ? `, from the bar that opened ${bar.text}` : "";
    parts.push(`Last saved close ${previewPrice(preview.close, quote, exact)}${opened}.`);
  }
  return parts.length > 0 ? parts.join(" ") : null;
}

/** An earlier run that takes this run's cash first: it buys, or counts at its whole budget, and spends. */
function takesCashFirst(run: PaperSizePreview["earlier_runs"][number]): boolean {
  return (run.sizing === "buys" || run.sizing === "unpriced") && run.spend !== null && /[1-9]/.test(run.spend);
}

/**
 * Runs armed earlier on the exchange size first on each bar, so this run's
 * buy can be smaller: the ones that take its cash first, and this run's size
 * if they all buy first. Null when none takes its cash or nothing is sized.
 */
export function sizePreviewEarlier(preview: PaperSizePreview, exact = false): string | null {
  const runs = preview.earlier_runs.filter(takesCashFirst);
  const sizing = ["sized", "no_price", "no_rules", "rules_stale"].includes(preview.state);
  if (runs.length === 0 || !sizing) {
    return null;
  }
  const { base, quote } = preview;
  const names = runs.map((run) => `${run.pack_id ?? "a paper run"} on ${run.pair}`).join(", ");
  const parts = [`Runs armed earlier on this exchange size first (${names}), so this buy can be smaller.`];
  const after = preview.if_earlier_runs_buy;
  if (after !== null && after.would_skip === "insufficient_cash" && after.budget !== null) {
    parts.push(
      `If they all buy first, its ${previewMoney(after.budget, quote, exact)} budget is under this exchange's minimum order, so it's skipped.`,
    );
  } else if (after !== null && after.qty !== null && after.notional !== null) {
    const size = `${previewQuantity(after.qty, base, exact)}, about ${previewMoney(after.notional, quote, exact)}`;
    if (after.would_skip === "minimum_not_met") {
      parts.push(`If they all buy first, ${size} is under this exchange's minimum order, so it's skipped.`);
    } else {
      const from = after.budget !== null ? `, from a ${previewMoney(after.budget, quote, exact)} budget` : "";
      parts.push(`If they all buy first: ${size}${from}.`);
    }
  }
  if (runs.some((run) => run.sizing === "unpriced")) {
    parts.push("An earlier run with no saved price or order minimums counts at its whole budget.");
  }
  return parts.join(" ");
}

/**
 * One size preview read per `request` and `refresh` change; a late answer for
 * an earlier request never lands. Null when there is nothing to read or the
 * client has no size preview.
 */
function useSizePreview(
  client: PaperClient,
  request: PaperSizePreviewRequest | null,
  refresh: unknown,
  delayMs = 0,
): SizePreviewRead | null {
  const [read, setRead] = useState<SizePreviewRead | null>(null);
  const requestKey = request === null ? "" : JSON.stringify(request);
  const requestRef = useRef(request);
  requestRef.current = request;
  // The request the shown read answers: a re-read of the same one keeps it
  // in view until the new answer lands; another request hides it at once.
  const shownKeyRef = useRef("");
  useEffect(() => {
    const current = requestRef.current;
    const fetchPreview = client.getSizePreview;
    if (current === null || typeof fetchPreview !== "function") {
      shownKeyRef.current = "";
      setRead(null);
      return;
    }
    let cancelled = false;
    if (shownKeyRef.current !== requestKey) {
      shownKeyRef.current = requestKey;
      setRead({ kind: "reading" });
    }
    const start = (): void => {
      fetchPreview
        .call(client, current)
        .then((preview) => {
          if (!cancelled) {
            setRead({ kind: "read", preview });
          }
        })
        .catch(() => {
          // A failed or refused read says so; it never shows a guessed size.
          if (!cancelled) {
            setRead({ kind: "unavailable" });
          }
        });
    };
    const timer = delayMs > 0 ? setTimeout(start, delayMs) : null;
    if (timer === null) {
      start();
    }
    return () => {
      cancelled = true;
      if (timer !== null) {
        clearTimeout(timer);
      }
    };
  }, [client, requestKey, refresh, delayMs]);
  return read;
}

/** The size preview as one plain sentence and its terms; nothing while it reads. */
function SizePreviewNote({
  read,
  testId,
  armForm = false,
}: {
  read: SizePreviewRead | null;
  testId: string;
  /** In the arm form, say this sizes the buy and doesn't check the arm. */
  armForm?: boolean;
}): JSX.Element | null {
  if (read === null || read.kind === "reading") {
    return null;
  }
  if (read.kind === "unavailable") {
    return (
      <div className="kbot-paper-size-preview" data-testid={testId} data-state="unavailable">
        <p className="kbot-paper-size-preview__line" data-testid={`${testId}-sentence`}>
          {SIZE_PREVIEW_UNAVAILABLE}
        </p>
      </div>
    );
  }
  const { preview } = read;
  const sentence = sizePreviewSentence(preview, false, armForm);
  const exactSentence = sizePreviewSentence(preview, true, armForm);
  const terms = sizePreviewTerms(preview);
  const exactTerms = sizePreviewTerms(preview, true);
  const earlier = sizePreviewEarlier(preview);
  const exactEarlier = sizePreviewEarlier(preview, true);
  const skipped = preview.state === "sized" && preview.would_skip !== null;
  return (
    <div
      className={`kbot-paper-size-preview${skipped ? " kbot-paper-size-preview--skip" : ""}`}
      data-testid={testId}
      data-state={preview.state}
    >
      <p
        className="kbot-paper-size-preview__line"
        data-testid={`${testId}-sentence`}
        title={exactSentence !== sentence ? exactSentence : undefined}
      >
        {sentence}
      </p>
      {terms !== null ? (
        <p
          className="kbot-paper-size-preview__terms"
          data-testid={`${testId}-terms`}
          title={exactTerms !== null && exactTerms !== terms ? exactTerms : undefined}
        >
          {terms}
        </p>
      ) : null}
      {earlier !== null ? (
        <p
          className="kbot-paper-size-preview__terms"
          data-testid={`${testId}-earlier`}
          title={exactEarlier !== null && exactEarlier !== earlier ? exactEarlier : undefined}
        >
          {earlier}
        </p>
      ) : null}
      {armForm && preview.state !== "already_armed" ? (
        <p className="kbot-paper-size-preview__terms" data-testid={`${testId}-not-an-arm-check`}>
          {SIZE_PREVIEW_NOT_AN_ARM_CHECK}
        </p>
      ) : null}
    </div>
  );
}

// ---- M31.12: how long the paper position has been held -----------------------
//
// From `GET /api/v1/paper/position-age` for the armed paper run, read once per
// confirmed status like the size preview, never polling. The engine counts the
// age in closed bars of the pack's timeframe from the run's journal, and the
// time shown is the opening bar's own, so the line changes only with a new
// tick, never with the clock. A run that holds nothing shows no line; an age
// the journal can't give says "not known" and why. A paused run still holds,
// so it still shows its age.

type PositionAgeRead =
  | { kind: "read"; key: string; age: PaperPositionAge }
  | { kind: "unavailable"; key: string };

const POSITION_AGE_UNAVAILABLE = "Position age unavailable";

/** Why an age is not known, in plain words; never the engine's code. */
const POSITION_AGE_REASONS: ReadonlyMap<string, string> = new Map([
  ["ownership_ambiguous", "the journal can't show exactly what this strategy owns"],
  ["history_unclear", "the journal's buys and sells don't add up to what this strategy owns"],
  ["entry_bar_unknown", "the journal doesn't say which bar the position was bought on"],
  ["timeframe_unknown", "this strategy's timeframe can't be read"],
  ["bars_off_timeframe", "the journal's bar times don't line up with this strategy's timeframe"],
]);

function barsWord(count: number): string {
  return count === 1 ? "bar" : "bars";
}

/** A bar's length by timeframe, as the engine counts it (`krellbot.data.TF_MS`). */
const POSITION_AGE_BAR_MS: ReadonlyMap<string, number> = new Map([
  ["1h", 3_600_000],
  ["4h", 14_400_000],
  ["1d", 86_400_000],
]);

function positionAgeBarMs(age: PaperPositionAge): number | undefined {
  return age.timeframe !== null ? POSITION_AGE_BAR_MS.get(age.timeframe) : undefined;
}

/**
 * A held age as the words before a time. `opened_bar_ts` is the open of the
 * bar the buy was decided on, and the buy fills as that bar closes, so the
 * position is held "since" that close, and N counts the bars closed after it
 * (0 on the bar it was bought). A timeframe this screen doesn't know the
 * length of reads "bought on the bar that opened" its open instead. Null when
 * the age isn't held or has no bar time to show.
 */
function heldWords(age: PaperPositionAge, options: TimeOptions = {}): { lead: string; time: PlainTime } | null {
  if (age.state !== "held" || age.age_bars === null || age.opened_bar_ts === null) {
    return null;
  }
  const held = `Position held ${age.age_bars} ${barsWord(age.age_bars)}`;
  const barMs = positionAgeBarMs(age);
  const time = plainTime(barMs !== undefined ? age.opened_bar_ts + barMs : age.opened_bar_ts, options);
  if (time.iso === null) {
    return null;
  }
  return { lead: barMs !== undefined ? `${held} since` : `${held}, bought on the bar that opened`, time };
}

/**
 * The position age in plain words: "Position held N bars since <when the
 * buy's bar closed>", or "not known" with why. Null when there is nothing to
 * say: the run holds nothing, or no paper run is armed.
 */
export function positionAgeSentence(age: PaperPositionAge, options: TimeOptions = {}): string | null {
  if (age.state === "held") {
    const words = heldWords(age, options);
    return words !== null ? `${words.lead} ${words.time.text}` : POSITION_AGE_UNAVAILABLE;
  }
  if (age.state === "unknown") {
    const why = (age.reason !== null ? POSITION_AGE_REASONS.get(age.reason) : undefined) ?? "the journal can't say";
    return `Position age not known: ${why}`;
  }
  return null;
}

/** The exact bars behind a held age, for a `title`: the timeframe and the bar times in UTC. */
function positionAgeTitle(age: PaperPositionAge): string | undefined {
  const opened = plainTime(age.opened_bar_ts).iso;
  if (age.state !== "held" || age.age_bars === null || age.opened_bar_ts === null || opened === null) {
    return undefined;
  }
  const closedBars = `${age.age_bars} closed ${barsWord(age.age_bars)} since`;
  const barMs = positionAgeBarMs(age);
  if (barMs === undefined) {
    return `Bought on the bar that opened ${opened}; ${closedBars}. Paper, from the run's journal.`;
  }
  const bought = plainTime(age.opened_bar_ts + barMs).iso;
  const latest = age.latest_bar_ts !== null ? plainTime(age.latest_bar_ts + barMs).iso : null;
  const to = latest !== null ? `, to the latest bar the run's journal saw, which closed at ${latest}` : "";
  return `Bought as the ${age.timeframe} bar that opened ${opened} closed, at ${bought}. ${closedBars}${to}. Paper, from the run's journal.`;
}

/**
 * One position age read per confirmed armed paper status (each status read
 * is a new object), never on a timer. A late answer for an earlier market
 * never lands, and another run's answer is never shown under this one.
 */
function usePositionAge(client: PaperClient, status: PaperStatus | null): PositionAgeRead | null {
  const paper = status?.armed === true && status.mode === "paper";
  const venue = paper ? status.venue : undefined;
  const pair = paper ? status.pair : undefined;
  const packId = paper ? status.pack_id : undefined;
  const key = venue && pair ? `${venue}\0${pair}\0${packId ?? ""}` : "";
  const [read, setRead] = useState<PositionAgeRead | null>(null);
  // Start the async read before the confirmed heading paints. This also
  // retires the previous request before the new market becomes visible.
  useLayoutEffect(() => {
    const fetchAge = client.getPositionAge;
    if (!venue || !pair || typeof fetchAge !== "function") {
      setRead(null);
      return;
    }
    let cancelled = false;
    fetchAge
      .call(client, { venue, pair })
      .then((age) => {
        if (cancelled) {
          return;
        }
        const sameRun =
          age.venue === venue && age.pair === pair && (age.pack_id === null || packId === undefined || age.pack_id === packId);
        setRead(sameRun ? { kind: "read", key, age } : { kind: "unavailable", key });
      })
      .catch(() => {
        // A failed or refused read says so; it never shows a guessed age.
        if (!cancelled) {
          setRead({ kind: "unavailable", key });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [client, key, venue, pair, packId, status]);
  // A re-read of the same run keeps its line until the answer lands; another run's is hidden at once.
  return read !== null && read.key === key ? read : null;
}

/** The position age line beside the Owned position sentence; nothing while it reads or when nothing is held. */
function PositionAgeLine({ read }: { read: PositionAgeRead | null }): JSX.Element | null {
  if (read === null) {
    return null;
  }
  if (read.kind === "unavailable") {
    return (
      <p className="kbot-paper-status__empty" data-testid="paper-position-age" data-state="unavailable">
        {POSITION_AGE_UNAVAILABLE}
      </p>
    );
  }
  const { age } = read;
  const sentence = positionAgeSentence(age);
  if (sentence === null) {
    return null;
  }
  const words = heldWords(age);
  if (words !== null && words.time.iso !== null) {
    return (
      <p
        className="kbot-paper-status__pack"
        data-testid="paper-position-age"
        data-state="held"
        title={positionAgeTitle(age)}
      >
        {words.lead} <time dateTime={words.time.iso}>{words.time.text}</time>
      </p>
    );
  }
  return (
    <p className="kbot-paper-status__empty" data-testid="paper-position-age" data-state={age.state === "held" ? "unavailable" : age.state}>
      {sentence}
    </p>
  );
}

const SHORT_REVISION_MAX = 16;

function formatRevisionOptionLabel(row: PaperArmDraftSummary): string {
  const shortId =
    row.revision_id.length > SHORT_REVISION_MAX
      ? `${row.revision_id.slice(0, 12)}…`
      : row.revision_id;
  const pairSuffix = row.pair ? ` (${row.pair})` : "";
  if (row.label) {
    return `${row.label}${pairSuffix} — ${shortId}`;
  }
  return `${shortId}${pairSuffix}`;
}

type InitialDrafts = {
  request: Promise<PaperArmDraftSummary[]>;
  status: PaperStatus;
  rows?: PaperArmDraftSummary[];
};

function firstChoice(rows: PaperArmDraftSummary[], preferred: string | null) {
  const draft = rows.find(row => row.revision_id === preferred) ?? rows[0];
  const venue = draft?.markets?.[0]?.venue;
  return { revisionId: draft?.revision_id ?? "", venue: venue && (ARM_VENUES.includes(venue) || publicVenue(venue)) ? venue : undefined };
}

/**
 * The paper arm form: pick an existing owned, runnable revision, enter a
 * paper balance and arm it through the authenticated ``paper.arm``
 * command. Only backend-confirmed outcomes change the visible state; a
 * refusal keeps the form, a transport failure is surfaced as unknown.
 */
function ArmForm({
  client,
  initialDrafts,
  onOpenStrategies,
  onArmConfirmed,
  onPendingChange,
  preferredRevisionId = null,
  revisionReader,
  capitalReader,
  onReplaceNotStarted,
}: {
  client: PaperClient;
  initialDrafts?: InitialDrafts;
  onOpenStrategies?: () => void;
  /**
   * Fired exactly once per backend-confirmed arm (never on a refusal or an
   * unknown transport outcome), with the market it armed when the strategy
   * names one for the chosen venue: the panel shows that run and performs
   * one bounded status read so the armed controls appear immediately.
   */
  onArmConfirmed: (market: PaperStatusSelect | null) => void;
  /** Reports whether an arm is in flight, so the panel holds its automatic re-reads. */
  onPendingChange?: (pending: boolean) => void;
  preferredRevisionId?: string | null;
  /** M31.1: reads the picked revision's pack for the diff before a start. */
  revisionReader?: ArmRevisionReader;
  /** M31.1: the paper capital read, for the running run's holds and starting cash. */
  capitalReader?: ArmCapitalReader;
  /**
   * M31.1: a confirmed stop was followed by a start that was refused or
   * whose outcome is unknown. Paper status shows the notice and reads the
   * market again; without it the form shows the sentence itself.
   */
  onReplaceNotStarted?: (notice: ArmDiffNotice) => void;
}): JSX.Element | null {
  const canArm =
    typeof client === "object" &&
    client !== null &&
    typeof client.arm === "function" &&
    typeof client.listOwnedDrafts === "function";

  const initial = useRef(initialDrafts && { ...initialDrafts, preferredRevisionId });
  const [drafts, setDrafts] = useState<PaperArmDraftSummary[] | null>(() => initialDrafts?.rows ?? null);
  const [draftRetry, setDraftRetry] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [revisionId, setRevisionId] = useState(() => firstChoice(initialDrafts?.rows ?? [], preferredRevisionId).revisionId);
  const [chosenVenue, setVenue] = useState(() => firstChoice(initialDrafts?.rows ?? [], preferredRevisionId).venue ?? ARM_VENUES[0]);
  const [balance, setBalance] = useState(initialArmBalance);
  const [pending, setPending] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [unknownOutcome, setUnknownOutcome] = useState<string | null>(null);
  const inFlightRef = useRef(false);
  // A form that goes away mid-arm must not leave the panel holding its re-reads.
  const onPendingChangeRef = useRef(onPendingChange);
  onPendingChangeRef.current = onPendingChange;
  useEffect(
    () => () => {
      if (inFlightRef.current) {
        onPendingChangeRef.current?.(false);
      }
    },
    [],
  );

  useEffect(() => {
    if (!canArm) {
      return;
    }
    let cancelled = false;
    const list = client.listOwnedDrafts;
    if (list === undefined) {
      return;
    }
    if (initial.current?.preferredRevisionId !== preferredRevisionId || draftRetry) {
      initial.current = undefined;
    }
    if (initial.current?.rows) return;
    (initial.current?.request ?? list.call(client))
      .then((rows) => {
        if (cancelled) {
          return;
        }
        // Only runnable (validated/deployed) revisions may be armed;
        // the backend refuses the rest, so they are not offered.
        const armable = rows.filter((row) => row.runnable === true);
        setDrafts(armable);
        setLoadError(null);
        const first = firstChoice(armable, preferredRevisionId);
        if (first.venue) setVenue(first.venue);
        setRevisionId((current) => {
          if (
            preferredRevisionId &&
            armable.some((row) => row.revision_id === preferredRevisionId)
          ) {
            return preferredRevisionId;
          }
          return current === "" && armable.length > 0
            ? armable[0].revision_id
            : current;
        });
      })
      .catch((reason: unknown) => {
        if (cancelled) {
          return;
        }
        // A failed listing is unknown, never an empty-list claim.
        setDrafts(null);
        setLoadError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [client, canArm, preferredRevisionId, draftRetry]);

  // M30.5: what this strategy's first paper buy would take at the typed
  // balance, read without arming once the form names a strategy, a market
  // on the venue and a balance above zero.
  const previewDraft = drafts?.find((row) => row.revision_id === revisionId) ?? null;
  // Hyperliquid and HollaEx (registry v2) are offered only beside a draft
  // that names them. A choice the selector no longer offers shows and sends
  // the first original venue instead.
  const armVenues = [
    ...ARM_VENUES,
    ...EXTRA_VENUES.filter((name) => previewDraft?.markets?.some((market) => market.venue === name)),
  ];
  const venue = armVenues.includes(chosenVenue) ? chosenVenue : ARM_VENUES[0];
  const previewHasMarket =
    previewDraft !== null &&
    (previewDraft.markets === undefined || previewDraft.markets.some((market) => market.venue === venue));
  const sizePreviewRequest: PaperSizePreviewRequest | null =
    canArm && previewHasMarket && PREVIEW_BALANCE.test(balance) && !/^0(?:\.0+)?$/.test(balance)
      ? { venue, revision_id: revisionId, paper_balance: balance }
      : null;
  const sizePreview = useSizePreview(client, sizePreviewRequest, 0, ARM_FORM_SIZE_PREVIEW_DELAY_MS);

  // M31.1: compare with what already runs on the market before a start. A
  // shown diff belongs to this revision, venue and balance.
  const armDiff = useArmDiffBeforeArm(
    client,
    { revisions: revisionReader, capital: capitalReader },
    `${revisionId}\0${venue}\0${balance}`,
  );
  const submitRef = useRef<HTMLButtonElement>(null);
  const formTitleId = useId();
  const balanceErrorId = useId();
  const refocusSubmitRef = useRef(false);
  useEffect(() => {
    const submit = submitRef.current;
    if (refocusSubmitRef.current && armDiff.state.kind !== "confirm" && submit !== null && !submit.disabled) {
      refocusSubmitRef.current = false;
      submit.focus();
    }
  });

  if (!canArm) {
    // A legacy injected client without the arm surface: say so instead
    // of pretending arming is possible.
    return (
      <div
        className="kbot-paper-status__arm"
        data-testid="paper-arm-unavailable"
      >
        <h3 className="kbot-paper-status__arm-title">Start your paper run</h3>
        <p className="kbot-paper-status__empty">
          Start paper run controls unavailable
        </p>
      </div>
    );
  }

  const balanceValid = isValidPaperBalance(balance);
  const selectedDraft =
    drafts?.find((row) => row.revision_id === revisionId) ?? null;
  const selectedPair = selectedDraft?.markets?.find((market) => market.venue === venue)?.pair;
  const armDisabled = pending || !balanceValid || revisionId === "" ||
    (selectedDraft?.markets !== undefined && !selectedPair);

  const handleArm = async (): Promise<void> => {
    const arm = client.arm;
    if (arm === undefined || inFlightRef.current || revisionId === "") {
      return;
    }
    // The run this arm starts, as sent: a later choice in the form never renames it.
    const armedMarket: PaperStatusSelect | null =
      selectedPair !== undefined ? { venue, pair: selectedPair } : null;
    inFlightRef.current = true;
    setPending(true);
    onPendingChange?.(true);
    setErrorMessage(null);
    setUnknownOutcome(null);
    try {
      // M31.1: another revision of the strategy running on this market
      // waits for the diff's explicit confirm (handleReplace), and the same
      // rules or another strategy there are said plainly: send nothing.
      const check = await armDiff.checkBeforeArm({ market: armedMarket, revisionId, balance });
      if (check.kind === "hold") {
        return;
      }
      if (check.kind === "refuse") {
        setErrorMessage(check.message);
        return;
      }
      let result: PaperCommandResult;
      try {
        result = await arm.call(client, {
          revision_id: revisionId,
          venue,
          mode: "paper",
          paper_balance: balance,
        });
      } catch (reason) {
        // Transport threw or the backend refused with an HTTP error
        // whose body the client kept on a typed error: the command may
        // or may not have been applied. No optimistic state, no retry.
        setUnknownOutcome(
          reason instanceof Error ? reason.message : String(reason),
        );
        return;
      }
      if (!isConfirmedOk(result)) {
        setErrorMessage(refusalMessage("arm", result));
        return;
      }
      // The arm is confirmed by the backend. The visible armed state
      // itself comes from the panel's status refresh, never from here.
      setUnknownOutcome(null);
      setErrorMessage(null);
      // Offer this balance again on the next arm attempt in this session.
      writeLastArmedBalance(balance);
      // Signal the panel: its post-arm read makes the armed controls render
      // without a manual refresh, navigation or remount.
      onArmConfirmed(armedMarket);
    } finally {
      setPending(false);
      inFlightRef.current = false;
      onPendingChange?.(false);
    }
  };

  // ---- M31.1: the diff's confirm and cancel ---------------------------------
  // Confirm stops the run the diff compared (only while its bytes are still
  // the ones shown), then starts the picked revision on the same market.
  const reportNotStarted = (notice: ArmDiffNotice): void => {
    if (onReplaceNotStarted !== undefined) {
      onReplaceNotStarted(notice);
    } else {
      setErrorMessage(notice.text);
    }
  };
  const handleReplace = async (): Promise<void> => {
    const arm = client.arm;
    if (arm === undefined || inFlightRef.current) {
      return;
    }
    inFlightRef.current = true;
    setPending(true);
    onPendingChange?.(true);
    setErrorMessage(null);
    setUnknownOutcome(null);
    try {
      const plan = await armDiff.stopRunning();
      if (plan === null) {
        // Nothing was stopped; the diff gives way to why. Start is next.
        refocusSubmitRef.current = true;
        return;
      }
      let result: PaperCommandResult;
      try {
        result = await arm.call(client, {
          revision_id: plan.revisionId,
          venue: plan.market.venue,
          mode: "paper",
          paper_balance: plan.balance,
        });
      } catch (reason) {
        reportNotStarted(
          await replaceNotStartedNotice(client, plan, {
            kind: "unknown",
            detail: reason instanceof Error ? reason.message : String(reason),
          }),
        );
        return;
      }
      if (!isConfirmedOk(result)) {
        reportNotStarted(
          await replaceNotStartedNotice(client, plan, { kind: "refused", label: refusalMessage("arm", result) }),
        );
        return;
      }
      writeLastArmedBalance(plan.balance);
      onArmConfirmed(plan.market);
    } finally {
      setPending(false);
      inFlightRef.current = false;
      onPendingChange?.(false);
    }
  };
  const handleCancelReplace = (): void => {
    armDiff.cancel();
    refocusSubmitRef.current = true;
  };

  return (
    <div className="kbot-paper-status__arm" role="group" aria-labelledby={formTitleId} data-testid="paper-arm-form">
      <h3 className="kbot-paper-status__arm-title" id={formTitleId}>Start your paper run</h3>
      {loadError !== null && drafts === null ? (
        <>
          <p
            className="kbot-paper-status__empty"
            role="alert"
            data-testid="paper-arm-load-failed"
          >
            Saved revisions unavailable
          </p>
          <p className="kbot-paper-status__error" data-testid="paper-arm-error">
            {loadError}
          </p>
          <button
            type="button"
            className="kbot-paper-status__action"
            onClick={() => {
              // Follow the same selection and cancellation rules as the first read.
              if (inFlightRef.current) {
                return;
              }
              setLoadError(null);
              setDraftRetry((attempt) => attempt + 1);
            }}
          >
            Retry revisions
          </button>
        </>
      ) : drafts === null ? (
        <p className="kbot-paper-status__empty" role="status" data-testid="paper-arm-loading">
          Loading saved revisions…
        </p>
      ) : drafts.length === 0 ? (
        <>
          <p className="kbot-paper-status__empty" data-testid="paper-arm-empty">
            No strategy is ready yet. Open Strategies to pick a free starter or validate a saved draft.
          </p>
          {onOpenStrategies ? (
            <button type="button" className="kbot-paper-status__action" onClick={onOpenStrategies}>
              Open Strategies
            </button>
          ) : null}
        </>
      ) : (
        <>
          <label
            className="kbot-paper-status__field"
            htmlFor="paper-arm-revision"
          >
            <span className="kbot-paper-status__field-label">Saved revision</span>
            <select
              id="paper-arm-revision"
              className="kbot-paper-status__select"
              data-testid="paper-arm-revision"
              value={revisionId}
              title={selectedDraft?.revision_id}
              onChange={(event) => {
                const nextRevision = event.target.value;
                setRevisionId(nextRevision);
                const firstMarket = drafts.find((row) => row.revision_id === nextRevision)?.markets?.[0];
                if (firstMarket && (ARM_VENUES.includes(firstMarket.venue) || publicVenue(firstMarket.venue))) {
                  setVenue(firstMarket.venue);
                }
              }}
              disabled={pending}
            >
              {drafts.map((row) => (
                <option key={row.revision_id} value={row.revision_id}>
                  {formatRevisionOptionLabel(row)}
                </option>
              ))}
            </select>
            {selectedDraft && selectedDraft.revision_id.length > SHORT_REVISION_MAX ? (
              <span
                className="kbot-paper-status__revision-detail"
                data-testid="paper-arm-revision-id"
                title={selectedDraft.revision_id}
              >
                Revision {selectedDraft.revision_id}
              </span>
            ) : null}
          </label>
          <div className="kbot-paper-status__arm-row">
            <label className="kbot-paper-status__field" htmlFor="paper-arm-venue">
              <span className="kbot-paper-status__field-label">Venue</span>
              <select
                id="paper-arm-venue"
                className="kbot-paper-status__select"
                data-testid="paper-arm-venue"
                value={venue}
                onChange={(event) => {
                  setVenue(event.target.value);
                }}
                disabled={pending}
              >
                {armVenues.map((name) => {
                  const market = selectedDraft?.markets?.find((entry) => entry.venue === name);
                  return (
                    <option key={name} value={name} disabled={selectedDraft?.markets !== undefined && !market?.pair}>
                      {market?.pair ? formatMarket(market) : formatVenueName(name)}
                    </option>
                  );
                })}
              </select>
            </label>
            <label
              className="kbot-paper-status__field"
              htmlFor="paper-arm-balance"
            >
              <span className="kbot-paper-status__field-label">Paper balance</span>
              <input
                id="paper-arm-balance"
                className="kbot-paper-status__input"
                data-testid="paper-arm-balance"
                type="text"
                inputMode="decimal"
                aria-invalid={!balanceValid || undefined}
                aria-describedby={balanceValid ? undefined : balanceErrorId}
                value={balance}
                onChange={(event) => {
                  const next = event.target.value;
                  if (next === "") {
                    // An explicit clear is remembered: never silently refill
                    // the field with a stale balance next time.
                    writeLastArmedBalance("");
                  }
                  setBalance(next);
                }}
                disabled={pending}
              />
            </label>
          </div>
          {selectedDraft ? (
            <p className="kbot-paper-status__availability" data-testid="paper-market-availability">
              {selectedPair
                ? paperMarketAvailability(venue, selectedPair, selectedDraft.timeframe ?? "")
                : selectedDraft.markets
                  ? "This strategy has no market on the selected exchange. Choose an available venue or edit the strategy."
                  : "Check that the strategy has a market on the selected exchange."}
              {selectedPair && paperMarketAvailability(venue, selectedPair, selectedDraft.timeframe ?? "").includes("offline candle replay") ? (
                <> <a href="https://github.com/d4rkpr10r-Labs/krellbot/blob/main/docs/paper.md#run-a-tick" target="_blank" rel="noreferrer">Offline replay instructions</a></>
              ) : null}
            </p>
          ) : null}
          {selectedDraft && selectedPair && (
            <SpotStartContract venue={venue} pair={selectedPair} timeframe={selectedDraft.timeframe ?? ""} />
          )}
          <SizePreviewNote read={sizePreview} testId="paper-arm-size-preview" armForm />
          {!balanceValid ? (
            <p
              id={balanceErrorId}
              className="kbot-paper-status__error"
              data-testid="paper-arm-balance-error"
            >
              Enter the paper balance as a plain decimal, e.g. 1000 or 250.50
            </p>
          ) : null}
          {revisionId && client.readRunSummary && (
            <SavedRunSummary revisionId={revisionId} read={client.readRunSummary}
              market={{ venue, pair: selectedPair ?? "" }} balance={balanceValid ? balance : undefined} />
          )}
          <button
            ref={submitRef}
            type="button"
            className="kbot-paper-status__action"
            data-testid="paper-arm-submit"
            aria-busy={pending}
            disabled={armDisabled || armDiff.state.kind === "confirm"}
            onClick={() => {
              void handleArm();
            }}
          >
            {pending ? (armDiff.state.kind === "comparing" ? "Comparing…" : "Starting…") : "Start paper run"}
          </button>
          {/* M31.1: the diff before arming a different revision. */}
          <ArmDiffBeforeArmView
            state={armDiff.state}
            pending={pending}
            onConfirm={() => {
              void handleReplace();
            }}
            onCancel={handleCancelReplace}
          />
          {unknownOutcome !== null ? (
            <p
              className="kbot-paper-status__unknown"
              role="alert"
              data-testid="paper-arm-unknown"
            >
              Start paper run outcome unknown: {unknownOutcome}. Refresh status
              to see the server state before retrying.
            </p>
          ) : null}
          {errorMessage !== null ? (
            <p
              className="kbot-paper-status__error"
              role="alert"
              data-testid="paper-arm-error"
            >
              {errorMessage}
            </p>
          ) : null}
        </>
      )}
    </div>
  );
}

export function StatusPanel(props: StatusPanelProps): JSX.Element {
  // Client replacement starts a new session. Drop the old status, selection
  // and outstanding reads together, even when a refresh accompanies the switch.
  const [session, setSession] = useState({ client: props.client, visit: 0 });
  if (session.client !== props.client) {
    setSession({ client: props.client, visit: session.visit + 1 });
  }
  return <ClientStatusPanel key={session.visit} {...props} />;
}

function ClientStatusPanel({
  client,
  openRehearsal = false,
  onOpenStrategies,
  onPositionSelect,
  positionSelected = false,
  select = null,
  selectRequest = 0,
  preferredRevisionId = null,
  onPaperArmed,
  onStatusMutated,
  onArmedChange,
  refreshKey = 0,
  armRevisionReader,
  armCapitalReader,
}: StatusPanelProps): JSX.Element {
  const [state, dispatch] = useReducer(reducer, INITIAL_STATE);
  const [initialDrafts, setInitialDrafts] = useState<InitialDrafts>();
  // A direct handoff only affects this visit. The saved disclosure choice
  // for ordinary Advanced visits stays intact, even when it was closed.
  const [rehearsalFirst] = useState(openRehearsal);
  const rehearsalRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (rehearsalFirst) {
      rehearsalRef.current?.querySelector<HTMLButtonElement>(".kbot-disclosure__summary")?.focus();
    }
  }, [rehearsalFirst]);
  // Synchronous guard so a rapid double click cannot dispatch a duplicate
  // command before React re-renders the disabled buttons.
  const inFlightRef = useRef(false);
  // Bumped on every request start and on unmount so a late response from a
  // superseded request never updates the panel.
  const epochRef = useRef(0);
  // Same discipline for the owned-position read, which is a separate
  // request from the status read.
  const positionEpochRef = useRef(0);
  const propSelect =
    select !== null &&
    select !== undefined &&
    typeof select.venue === "string" &&
    select.venue !== "" &&
    typeof select.pair === "string" &&
    select.pair !== ""
      ? select
      : undefined;
  // After an arm or a stop, the panel follows another run. The pick holds
  // only while the shell's own selection is the one it replaced and nothing
  // has asked for a market since.
  const propKey = `${propSelect ? `${propSelect.venue}\0${propSelect.pair}` : ""}\0${selectRequest}`;
  const [followed, setFollowed] = useState<{ propKey: string; market: PaperStatusSelect } | null>(null);
  // The market a refused close's read has just shown, and that answer: the
  // follow it starts reads that market no second time (the mount read below).
  const followShownRef = useRef<{ market: PaperStatusSelect; status: PaperStatus } | null>(null);
  const [stoppedNote, setStoppedNote] = useState<{
    text: string;
    title?: string;
    focusFrom: StopFocus | null;
    beside?: string;
  } | null>(null);
  useEffect(() => {
    setStoppedNote(null);
  }, [propKey]);
  const statusSelect =
    followed !== null && followed.propKey === propKey ? followed.market : propSelect;
  const health = usePaperHealth(client, statusSelect, state.status);
  // Whether the daily loss limit holds new buys, read beside entries_paused
  // for the market the status shows, once per status read and once per
  // confirmed limit change (M39.36).
  const shownMarket =
    state.status?.armed === true && state.status.venue && state.status.pair
      ? { venue: state.status.venue, pair: state.status.pair }
      : null;
  const [lossLimitEpoch, setLossLimitEpoch] = useState(0);
  const holdRefresh = useMemo(() => [state.status, lossLimitEpoch], [state.status, lossLimitEpoch]);
  const lossLimitHold = useLossLimitHold(client, shownMarket, holdRefresh);
  // A confirmed limit change re-reads the hold here, and the shell's
  // mutation signal re-lists the fleet and the armed records, whose hold
  // reads follow each list read.
  const handleLossLimitChanged = useCallback((): void => {
    setLossLimitEpoch((epoch) => epoch + 1);
    onStatusMutated?.();
  }, [onStatusMutated]);

  // The rehearsal surface is a separate client behind the same paper
  // panel: a legacy injected client without the factory renders the
  // honest unavailable state instead of crashing.
  const canRehearse =
    typeof client === "object" &&
    client !== null &&
    typeof client.createRehearsalClient === "function";
  const [rehearsalClient] = useState<RehearsalClient | null>(() =>
    canRehearse
      ? (client.createRehearsalClient as () => RehearsalClient)()
      : null,
  );

  useEffect(() => {
    // Skipped once, only while that follow is the selection and its answer is
    // still the one shown; any other run of this effect reads.
    const shown = followShownRef.current;
    followShownRef.current = null;
    if (shown !== null && shown.market === statusSelect && shown.status === state.status) {
      return;
    }
    const epoch = ++epochRef.current;
    const askedAtMs = Date.now();
    client
      .getStatus(statusSelect)
      .then((next) => {
        if (epoch !== epochRef.current) {
          return;
        }
        // Start the initial revision read as soon as status confirms no run.
        // A ready list can join the same paint. A slower one stays visible as
        // pending and the form adopts that request instead of issuing another.
        if (state.status === null && next.armed === false && client.arm && client.listOwnedDrafts) {
          const list = client.listOwnedDrafts;
          const request = Promise.resolve().then(() => list.call(client));
          const first = { status: next, request };
          setInitialDrafts(first);
          void request.then((rows) => {
            if (epoch === epochRef.current) {
              const ready = rows.filter(row => row.runnable === true);
              setInitialDrafts(prior => prior === first ? { ...first, rows: ready } : prior);
            }
          }).catch(() => { /* The form reports a failed listing and offers retry. */ });
        }
        dispatch({ type: "status", status: next, askedAtMs });
      })
      .catch(() => {
        if (epoch !== epochRef.current) {
          return;
        }
        // A failed lookup means availability is unknown; never poll
        // automatically and never claim an unarmed state.
        dispatch({ type: "unavailable" });
      });
    return () => {
      epochRef.current += 1;
    };
  }, [client, statusSelect?.venue, statusSelect?.pair]);

  // Bumped exactly once per backend-confirmed arm (never on refusal or
  // unknown outcome): mirrors the epoch-guarded refreshSignal shape the
  // Editor inline control uses. Zero until the first confirmed arm.
  const [armEpoch, setArmEpoch] = useState(0);
  // The arm epoch this effect last read for: a selection change alone is
  // the mount read's job above, so it is never read twice.
  const armEpochReadRef = useRef(0);

  useEffect(() => {
    if (armEpoch === armEpochReadRef.current) {
      return;
    }
    armEpochReadRef.current = armEpoch;
    const epoch = ++epochRef.current;
    let cancelled = false;
    const askedAtMs = Date.now();
    client
      .getStatus(statusSelect)
      .then((next) => {
        if (cancelled || epoch !== epochRef.current) {
          return;
        }
        dispatch({ type: "status", status: next, askedAtMs });
      })
      .catch(() => {
        if (cancelled || epoch !== epochRef.current) {
          return;
        }
        // The post-arm read failed: availability is unknown, never an
        // unarmed claim and never a second automatic read.
        dispatch({ type: "unavailable" });
      });
    return () => {
      cancelled = true;
      epochRef.current += 1;
    };
    // `armEpoch` is the only automatic re-read trigger besides the client
    // itself: one bounded read per confirmed arm, no timer, no polling.
  }, [client, armEpoch, statusSelect?.venue, statusSelect?.pair]);

  const [lastArmedPreferredId, setLastArmedPreferredId] = useState<string | null>(
    null,
  );
  // Confirmed arms in this mount. Start another paper run folds back to how
  // the person left it after each one (a reload shows the same), rather than
  // staying open from the Library's Open in Run.
  const [armsConfirmed, setArmsConfirmed] = useState(0);
  // The form that had focus folds away (or gives way to the armed controls)
  // after a confirmed arm, so focus moves to the panel's title, just above
  // the run now shown.
  const titleRef = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => {
    if (armsConfirmed > 0) {
      titleRef.current?.focus();
    }
  }, [armsConfirmed]);
  // A confirmed arm shows the run it started, not the first one armed: the
  // panel follows that market the way it follows another run after a stop,
  // and the selection change makes the one follow-up read. An arm of the
  // market already shown, or of one the form can't name, re-reads in place.
  const handleArmConfirmed = useCallback(
    (armed: PaperStatusSelect | null): void => {
      setLastArmedPreferredId(preferredRevisionId ?? null);
      setArmsConfirmed((count) => count + 1);
      setStoppedNote(null);
      if (armed !== null && (armed.venue !== statusSelect?.venue || armed.pair !== statusSelect?.pair)) {
        setFollowed({ propKey, market: armed });
      } else {
        setArmEpoch((current) => current + 1);
      }
      onPaperArmed?.();
      onStatusMutated?.();
    },
    [onPaperArmed, onStatusMutated, preferredRevisionId, propKey, statusSelect?.venue, statusSelect?.pair],
  );

  useEffect(() => {
    if (state.status === null) {
      return;
    }
    onArmedChange?.(state.status.armed === true);
  }, [state.status, onArmedChange]);


  // The owned position is a separate read from the status: the status body
  // is closed-shape and never carries cash or quantity, so the armed branch
  // reconciles the position sentence from `GET /api/v1/paper/position`
  // whenever a confirmed status says a pack is armed. One read per confirmed
  // armed status, never polling; a legacy client without the method keeps
  // the honest unavailable line instead of a manufactured position.
  const positionReadable =
    typeof client === "object" &&
    client !== null &&
    typeof client.getPosition === "function";
  useEffect(() => {
    if (!positionReadable || state.status?.armed !== true) {
      return;
    }
    const epoch = ++positionEpochRef.current;
    const read = client.getPosition;
    if (read === undefined) {
      return;
    }
    // Capture the status identity this read was started for. A late
    // response that names a different market must not update the panel
    // even if the request epoch is still current.
    const expectedIdentity = marketIdentity(state.status);
    read
      .call(client, statusSelect)
      .then((position) => {
        if (epoch !== positionEpochRef.current) {
          return;
        }
        if (
          expectedIdentity === null ||
          marketIdentity(position) !== expectedIdentity
        ) {
          dispatch({
            type: "position-failed",
            message:
              "Owned position does not match the current armed market",
          });
          return;
        }
        dispatch({ type: "position", position });
      })
      .catch((reason: unknown) => {
        if (epoch !== positionEpochRef.current) {
          return;
        }
        // A refused wire variant or a failed transport is never rendered
        // as a zero position: say the position is unavailable.
        dispatch({
          type: "position-failed",
          message: transportDetail(reason),
        });
      });
    return () => {
      positionEpochRef.current += 1;
    };
  }, [client, positionReadable, state.status, statusSelect]);

  // The resting stop in force: one `GET /api/v1/paper/details` read for the
  // confirmed venue and pair per confirmed armed status, never polling. The
  // status and position bodies stay closed; a legacy client without the
  // method keeps the honest unavailable line.
  const detailsReadable =
    typeof client === "object" &&
    client !== null &&
    typeof client.getDetails === "function";
  const detailsEpochRef = useRef(0);
  useEffect(() => {
    const confirmed = state.status;
    const read = client.getDetails;
    if (!detailsReadable || read === undefined || confirmed?.armed !== true) {
      return;
    }
    const identity = marketIdentity(confirmed);
    const venue = confirmed.venue;
    const pair = confirmed.pair;
    if (identity === null || venue === undefined || pair === undefined) {
      return;
    }
    const epoch = ++detailsEpochRef.current;
    read
      .call(client, { venue, pair })
      .then((details) => {
        if (epoch !== detailsEpochRef.current) {
          return;
        }
        if (details.armed !== true || details.venue !== venue || details.pair !== pair) {
          dispatch({ type: "resting-stop", read: { kind: "unavailable", identity } });
          return;
        }
        dispatch({
          type: "resting-stop",
          read: {
            kind: "read",
            identity,
            stop: typeof details.resting_stop === "string" ? details.resting_stop : null,
            readAtMs: Date.now(),
          },
        });
      })
      .catch(() => {
        if (epoch !== detailsEpochRef.current) {
          return;
        }
        dispatch({ type: "resting-stop", read: { kind: "unavailable", identity } });
      });
    return () => {
      detailsEpochRef.current += 1;
    };
  }, [client, detailsReadable, state.status]);
  // M30.5: the armed paper run's next entry size, read once per confirmed
  // armed status like the resting stop, never polling.
  const sizePreviewRequest: PaperSizePreviewRequest | null =
    state.status?.armed === true && state.status.mode === "paper" && state.status.venue && state.status.pair
      ? { venue: state.status.venue, pair: state.status.pair }
      : null;
  const sizePreview = useSizePreview(client, sizePreviewRequest, state.status);
  // M31.12: how long the armed run has held its position, read once per
  // confirmed armed status like the size preview, never polling.
  const positionAge = usePositionAge(client, state.status);
  // An automatic re-read (a `refreshKey` bump) must never swallow the
  // operator's own Refresh: a click that lands while one is in flight runs
  // its own read as soon as that one ends. A second click during a manual
  // read or a command is still skipped, as before.
  const autoReadInFlightRef = useRef(false);
  const manualReadQueuedRef = useRef(false);

  /**
   * The run this panel showed has stopped, by its own Stop or elsewhere (the
   * fleet, the armed records). Show another running strategy when there is
   * one; the start form appears only when nothing is running. The note says
   * what stopped and what it left in its paper wallet, read once the stop is
   * known. "none" means nothing else runs (the note is set); "stale" means a
   * newer read took over and nothing was applied. ``focusFrom`` is what held
   * focus as this panel's own Stop was pressed (null for a stop made
   * elsewhere): the note takes focus only if that still holds it.
   * ``closeRefused``: the stop was found by a refused close, so the note
   * beside another run says that close sent nothing.
   */
  const followAfterStop = async (
    stopped: PaperStatus | null,
    epoch: number,
    focusFrom: StopFocus | null,
    closeRefused = false,
  ): Promise<"followed" | "none" | "stale"> => {
    // A live run left nothing in a paper wallet: its note says what stays at the exchange instead.
    const live = stopped?.mode === "live";
    const askedAtMs = Date.now();
    const [next, left] = await Promise.all([
      (async (): Promise<PaperStatus | null> => {
        try {
          return await client.getStatus(undefined);
        } catch {
          // The stop is known; Refresh status reconciles the rest.
          return null;
        }
      })(),
      live ? Promise.resolve(null) : leftInPlaceNote(client, stopped),
    ]);
    if (epoch !== epochRef.current) {
      return "stale";
    }
    const note = live
      ? liveStoppedNote(stopped)
      : left === null
        ? `Stopped ${marketLabel(stopped)}.`
        : `Stopped ${marketLabel(stopped)}. ${left.text}`;
    const exactNote = left?.exact !== undefined ? `Stopped ${marketLabel(stopped)}. ${left.exact}` : undefined;
    if (
      !next ||
      next.armed !== true ||
      !next.venue ||
      !next.pair ||
      (next.venue === stopped?.venue && next.pair === stopped?.pair)
    ) {
      setStoppedNote({ text: note, title: exactNote, focusFrom, beside: closeRefused ? CLOSE_SENT_NOTHING : undefined });
      return "none";
    }
    setFollowed({ propKey, market: { venue: next.venue, pair: next.pair } });
    dispatch({ type: "status", status: next, askedAtMs });
    const still = `${closeRefused ? ` ${CLOSE_SENT_NOTHING}` : ""} Showing ${marketLabel(next)}, still running.`;
    setStoppedNote({
      text: `${note}${still}`,
      title: exactNote !== undefined ? `${exactNote}${still}` : undefined,
      focusFrom,
    });
    return "followed";
  };

  // ``focusFrom``: a press that asked for this read, watched as the panel's
  // own Stop is, so a stop note it brings takes focus as after that Stop.
  // ``refusedClose``: the code of a close refused because the run shown was
  // stopped or armed again (`not_armed`, `paper_run_changed`).
  const refreshStatus = async (
    source: "manual" | "auto" = "manual",
    focusFrom: StopFocus | null = null,
    refusedClose: string | null = null,
  ): Promise<void> => {
    if (inFlightRef.current) {
      if (source === "manual" && autoReadInFlightRef.current) {
        manualReadQueuedRef.current = true;
      }
      return;
    }
    inFlightRef.current = true;
    autoReadInFlightRef.current = source === "auto";
    if (source === "manual") {
      setStoppedNote(null);
    }
    // The run shown when this read starts, to tell a stop made elsewhere.
    const shown = state.status;
    // After a close refused because that run changed, read its own market,
    // whatever is selected, to tell the same run, a run armed again there,
    // or nothing armed there.
    const reviewed =
      refusedClose !== null && shown?.armed === true && shown.venue && shown.pair
        ? { venue: shown.venue, pair: shown.pair }
        : undefined;
    const epoch = ++epochRef.current;
    const askedAtMs = Date.now();
    try {
      const next = await client.getStatus(reviewed ?? statusSelect);
      if (epoch !== epochRef.current) {
        return;
      }
      if (reviewed !== undefined && shown !== null) {
        if (!sameRun(shown, next)) {
          if (next.armed === true) {
            // Armed again on the reviewed market (a stop and an arm, or a
            // revision applied in place): stay there and show that run, as
            // the panel follows a run after a stop, so later reads and
            // commands stay on it. The refusal stays only where its words
            // hold: `paper_run_changed`.
            if (refusedClose !== "paper_run_changed") {
              dispatch({ type: "refusal-withdrawn" });
            }
            if (statusSelect?.venue !== reviewed.venue || statusSelect?.pair !== reviewed.pair) {
              followShownRef.current = { market: reviewed, status: next };
              setFollowed({ propKey, market: reviewed });
            }
            setStoppedNote({
              text: `The run you reviewed was replaced, so the close sent nothing. Showing ${marketLabel(next)}, armed there now.`,
              focusFrom,
            });
          } else {
            // Nothing is armed there: the run stopped. Follow another run, as
            // after this panel's own Stop; the refusal goes with the run.
            const followed = await followAfterStop(shown, epoch, focusFrom, true);
            if (followed === "stale") {
              return;
            }
            dispatch({ type: "refusal-withdrawn" });
            if (followed === "followed") {
              return;
            }
          }
        }
      } else if (stoppedSinceShown(shown, next, statusSelect)) {
        // Stopped from the fleet or the armed records: follow another
        // running strategy, as after this panel's own Stop.
        if ((await followAfterStop(shown, epoch, focusFrom)) !== "none") {
          return;
        }
      }
      dispatch({ type: "status", status: next, askedAtMs });
    } catch (reason) {
      if (epoch !== epochRef.current) {
        return;
      }
      // A read failure must be surfaced, never swallowed: the panel keeps
      // its last confirmed state and stays explicitly refreshable.
      dispatch({
        type: "unknown-outcome",
        message:
          `Status refresh failed: ${transportDetail(reason)}. ` +
          "The last confirmed state is shown; refresh to reconcile.",
        outOfDate: OUT_OF_DATE.readFailed,
      });
    } finally {
      inFlightRef.current = false;
      autoReadInFlightRef.current = false;
      if (manualReadQueuedRef.current) {
        manualReadQueuedRef.current = false;
        void refreshStatus("manual");
      }
    }
  };

  // ---- M31.1: a confirmed stop whose new revision then didn't start ---------
  // The start form may give way when the market is read again, so the
  // sentence lives here until the next confirmed arm or market request.
  const [replaceNotice, setReplaceNotice] = useState<ArmDiffNotice | null>(null);
  useEffect(() => {
    setReplaceNotice(null);
  }, [propKey, armsConfirmed]);
  const handleReplaceNotStarted = (notice: ArmDiffNotice): void => {
    setReplaceNotice(notice);
    onStatusMutated?.();
    // The stopped run may be the one shown: read again, as after a stop made elsewhere.
    void refreshStatus("auto");
  };

  // A tick (scheduler or offline CLI) changes the persisted position out of
  // band, after the panel's last read. A `refreshKey` bump is the shell
  // asking for current state: run the same read as Refresh status, whose
  // new status body re-reads the owned position. Mount is not a bump. While
  // a read or command is in flight the bump is skipped, as a second Refresh
  // click is: that work ends with its own status read, then position read.
  // The P&L and position charts and an open daily loss limit read once per
  // bump too (`runRereads` counts the bumps that ran); an arm in flight in
  // the arm form holds the bump like a command does.
  const lastRefreshKeyRef = useRef(refreshKey);
  const armPendingRef = useRef(false);
  const handleArmPending = useCallback((pending: boolean): void => {
    armPendingRef.current = pending;
  }, []);
  const [runRereads, setRunRereads] = useState(0);
  useEffect(() => {
    if (refreshKey === lastRefreshKeyRef.current) {
      return;
    }
    lastRefreshKeyRef.current = refreshKey;
    if (inFlightRef.current || armPendingRef.current) {
      return;
    }
    setRunRereads((count) => count + 1);
    void refreshStatus("auto");
  }, [refreshKey]);

  const liveStopInFlight = useRef(false);
  const runCommand = async (
    command: CommandName,
    action: () => Promise<PaperCommandResult>,
    onConfirmed: () => { status: PaperStatus | null; sentence?: EntriesSentence },
    focusFrom: StopFocus | null = null,
  ): Promise<void> => {
    if (inFlightRef.current) {
      return;
    }
    const current = state.status;
    if (!current?.armed || !current.venue || !current.pair) {
      return;
    }
    inFlightRef.current = true;
    const epoch = ++epochRef.current;
    // The code of a close refused because the run shown changed: the market
    // is read again once this command ends.
    let rereadRun: string | null = null;
    setStoppedNote(null);
    dispatch({ type: "command-start", command });
    try {
      let result: PaperCommandResult;
      try {
        result = await action();
      } catch (reason) {
        // Transport threw: the outcome is unknown. No optimistic state, no
        // automatic retry; the user reconciles with an explicit refresh.
        if (epoch === epochRef.current) {
          dispatch({
            type: "unknown-outcome",
            message: unknownMessage(command, reason),
            outOfDate: OUT_OF_DATE.outcomeUnknown,
          });
        }
        return;
      }
      if (epoch !== epochRef.current) {
        return;
      }
      if (!isConfirmedOk(result)) {
        // Refused, or the response was malformed/ambiguous: keep the
        // confirmed state and surface the backend's own refusal message.
        dispatch({
          type: "command-refused",
          message: refusalMessage(command, result),
          // Only a plain refusal leaves the status shown as it was. One that
          // says the run shown is gone proves it isn't; one that changed
          // something, or doesn't say, may not.
          outOfDate: RUN_GONE_REFUSALS.has(result?.code ?? "")
            ? OUT_OF_DATE.runChanged
            : result?.effect !== "refused"
              ? OUT_OF_DATE.mayHaveChanged
              : null,
        });
        if (
          command === "close" &&
          (result?.code === "paper_run_changed" || result?.code === "not_armed")
        ) {
          // The run shown was stopped or armed again, and nothing was sent.
          // Once this command ends, read the market again as Refresh status
          // does: the run there now shows, or the stop is said, and a new
          // run's pair must be typed again before it can be closed.
          rereadRun = result.code;
        } else if (command === "close" && result?.effect === "changed") {
          // The stop was cancelled and new buys held even though nothing
          // sold (or the outcome is not known yet): read the server state
          // once so the panel does not keep showing the stop and position.
          const askedAtMs = Date.now();
          try {
            const next = await client.getStatus(statusSelect);
            if (epoch === epochRef.current) {
              dispatch({ type: "status", status: next, askedAtMs });
            }
          } catch {
            // The refusal message stays, the status stays out of date and
            // the panel remains refreshable.
          }
        }
        return;
      }
      const applied = onConfirmed();
      dispatch({
        type: "command-ok",
        status: applied.status,
        sentence: applied.sentence,
        raiseStopEcho:
          command === "raise_stop"
            ? (raiseStopSentenceFromMessage(result.message) ??
              (typeof result.message === "string" && result.message.length > 0
                ? result.message
                : null))
            : undefined,
        closeEcho:
          command === "close" && typeof result.message === "string" && result.message.length > 0
            ? result.message
            : undefined,
      });
      onStatusMutated?.();
      if (command !== "disarm" && command !== "stop_live") {
        // Reconcile the sentence with the server after a confirmed command:
        // a single follow-up read, not polling.
        const askedAtMs = Date.now();
        try {
          const next = await client.getStatus(statusSelect);
          if (epoch === epochRef.current) {
            dispatch({ type: "status", status: next, askedAtMs });
          }
        } catch (reason) {
          // The sentence already reflects the backend-confirmed command;
          // only the reconciliation read failed, so say so truthfully.
          if (epoch === epochRef.current) {
            dispatch({
              type: "unknown-outcome",
              message:
                `Status refresh failed: ${transportDetail(reason)}. ` +
                "The command was confirmed; refresh to reconcile.",
              outOfDate: OUT_OF_DATE.readFailed,
            });
          }
        }
      }
    } finally {
      inFlightRef.current = false;
      if (command === "stop_live" && epoch !== epochRef.current) {
        dispatch({ type: "live-stop-superseded" });
      }
      if (rereadRun !== null && epoch === epochRef.current) {
        await refreshStatus("auto", focusFrom, rereadRun);
      }
    }
  };

  const handlePause = (): Promise<void> => {
    const current = state.status;
    return runCommand(
      "pause",
      () => client.pauseEntries(current?.venue ?? "", current?.pair ?? ""),
      () => ({ status: current, sentence: "Entries paused" as EntriesSentence }),
    );
  };

  const handleResume = (): Promise<void> => {
    const current = state.status;
    return runCommand(
      "resume",
      () => client.resumeEntries(current?.venue ?? "", current?.pair ?? ""),
      () => ({ status: current, sentence: "Entries active" as EntriesSentence }),
    );
  };

  const handleDisarm = async (): Promise<void> => {
    const current = state.status;
    const focusFrom = watchStopFocus(document);
    try {
      let confirmed = false;
      await runCommand(
        "disarm",
        () => client.disarm(current?.venue ?? "", current?.pair ?? ""),
        () => {
          confirmed = true;
          return {
            // The backend confirmed the disarm of this market.
            status: { schema_version: "1", armed: false },
            sentence: "Entries active" as EntriesSentence,
          };
        },
      );
      if (!confirmed) {
        return;
      }
      await followAfterStop(current, ++epochRef.current, focusFrom);
    } finally {
      // The stop is answered: what the person did with focus meanwhile is known.
      focusFrom.release();
    }
  };

  // Stop live run: the same flow as Stop paper run, through ``live.disarm``.
  const handleStopLive = async (): Promise<void> => {
    const current = state.status;
    if (
      !current?.armed || current.mode !== "live" || !current.venue || !current.pair ||
      (statusSelect && (current.venue !== statusSelect.venue || current.pair !== statusSelect.pair)) ||
      (current.live_arm_ref && entryRequests.has(current.live_arm_ref)) ||
      liveCloses.get(JSON.stringify([current.venue, current.pair]))?.pending
    ) return;
    if (inFlightRef.current || liveStopInFlight.current) return;
    const { venue, pair } = current;
    const focusFrom = watchStopFocus(document);
    liveStopInFlight.current = true;
    try {
      let confirmed = false;
      await runCommand(
        "stop_live",
        () => postLiveControl(venue, pair, { command: "live.disarm" }),
        () => {
          confirmed = true;
          // The backend confirmed the stop of this live run.
          return { status: { schema_version: "1", armed: false } };
        },
      );
      if (!confirmed) {
        return;
      }
      await followAfterStop(current, ++epochRef.current, focusFrom);
    } finally {
      liveStopInFlight.current = false;
      focusFrom.release();
    }
  };
  const liveStopTitleId = useId();
  const liveStopDisclosureId = useId();

  const [raiseStopValue, setRaiseStopValue] = useState("");
  // M41: the field's validation shows only once the person has typed in it.
  const [raiseStopTyped, setRaiseStopTyped] = useState(false);
  const raiseStopValid = isValidPaperBalance(raiseStopValue);
  const raiseStopWarningId = useId();
  const runControlsDisclosureId = useId();
  const runControlsTitleId = useId();

  const handleRaiseStop = (): Promise<void> => {
    const current = state.status;
    return runCommand(
      "raise_stop",
      () =>
        postRaiseStop(
          current?.venue ?? "",
          current?.pair ?? "",
          raiseStopValue,
        ),
      // The read surface never carries the stop, so the confirmed state
      // stays as-is; the visible truth is the backend echo (read back from
      // the wallet) plus the follow-up reconciliation read inside runCommand,
      // which re-reads the resting stop from paper details.
      () => ({ status: current }),
    );
  };

  // Close position: the operator types the pair back before the control
  // enables; the backend checks it again and refuses a mismatch.
  const [closeConfirmValue, setCloseConfirmValue] = useState("");
  const [closeFirst, setCloseFirst] = useState(false);
  const stopChoiceId = useId();
  const closeInput = useRef<HTMLInputElement>(null);
  // Clear old confirmations before controls for another strategy, or another
  // run of the same one, can be used.
  useLayoutEffect(() => {
    setCloseFirst(false);
    setCloseConfirmValue("");
  }, [
    state.status?.venue,
    state.status?.pair,
    state.status?.pack_id,
    state.status?.armed,
    state.status?.paperArmId,
  ]);
  const closeConfirmId = useId();
  const closeDisclosureId = useId();
  const closeConfirmed =
    closeFirst &&
    typeof state.status?.pair === "string" &&
    state.status.pair !== "" &&
    closeConfirmValue === state.status.pair;

  const handleClose = (): Promise<void> => {
    const current = state.status;
    const confirmation = closeConfirmValue;
    // A run found stopped takes Close away: its stop note takes focus, as
    // after the panel's own Stop.
    const focusFrom = watchStopFocus(document);
    return runCommand(
      "close",
      // The run the operator reviewed: the backend closes no other one.
      () =>
        postClosePosition(
          current?.venue ?? "",
          current?.pair ?? "",
          confirmation,
          current?.paperArmId,
        ),
      () => {
        setCloseConfirmValue("");
        setCloseFirst(false);
        // A close holds new buys; the follow-up status read reconciles it.
        return { status: current, sentence: "Entries paused" as EntriesSentence };
      },
      focusFrom,
    ).finally(() => focusFrom.release());
  };

  const release = useReleasePolicy();
  const live = state.status;


  const paperControls =
    state.status?.armed === true &&
    state.status.venue &&
    state.status.pair &&
    state.status.mode === "paper";
  // Close depends on release posture. Stop always checks the stored run.
  const liveStopMarket =
    live?.armed === true && live.mode === "live" && live.venue && live.pair &&
    (!statusSelect || (live.venue === statusSelect.venue && live.pair === statusSelect.pair))
      ? { venue: live.venue, pair: live.pair }
      : null;
  // The strategy this status shows, so its charts are its own.
  const chartMarket =
    state.status?.venue && state.status.pair
      ? { venue: state.status.venue, pair: state.status.pair }
      : undefined;

  const busy = state.pending !== null;
  const unknownAlert =
    state.unknownOutcome !== null ? (
      <p
        className="kbot-paper-status__unknown"
        role="alert"
        data-testid="paper-status-unknown"
      >
        {state.unknownOutcome}
      </p>
    ) : null;

  const liveStopControl = (venue: string, closing: boolean) => (
    <div
      className="kbot-paper-status__control"
      role="group"
      aria-labelledby={liveStopTitleId}
      data-testid="live-run-controls"
    >
      <h3 id={liveStopTitleId} className="kbot-paper-status__control-title">
        Control the run
      </h3>
      <div className="kbot-paper-status__control-buttons">
        <button
          type="button"
          className="kbot-paper-status__action kbot-paper-status__action--danger"
          disabled={busy || closing}
          aria-describedby={liveStopDisclosureId}
          onClick={() => {
            void handleStopLive();
          }}
        >
          {state.pending === "stop_live" ? "Stopping…" : "Stop live run"}
        </button>
      </div>
      <p
        className="kbot-paper-status__empty"
        id={liveStopDisclosureId}
        data-testid="live-stop-run-disclosure"
      >
        {liveStopDisclosure(venue)}
      </p>
    </div>
  );
  const liveStopError = state.errorMessage !== null ? (
    <div>
      <p className="kbot-paper-status__error" role="alert" data-testid="paper-status-error">
        {state.errorMessage}
      </p>
      <DiagnosticReport />
    </div>
  ) : null;

  const liveControls = (
    live?.armed && live.mode === "live" && live.venue && live.pair && live.pack_id &&
    (!statusSelect || (live.venue === statusSelect.venue && live.pair === statusSelect.pair)) &&
    liveSectionPosture(null, release) === "live_allowed"
  ) ? (
      <LiveClosePanel
        key={JSON.stringify([release.session, live.venue, live.pair, live.pack_id, live.live_arm_ref])}
        venue={live.venue}
        pair={live.pair}
        pack={live.pack_id}
        paused={live.entries_paused}
        armRef={live.live_arm_ref}
        runRef={live.live_run_ref}
        operatorHeld={live.live_operator_held}
        stale={state.statusOutOfDate !== null || state.unknownOutcome !== null}
        onRefresh={(changed) => {
          if (changed) onStatusMutated?.();
          // Queue the read if a pre-command status request is still outstanding.
          return refreshStatus("manual");
        }}
        stopping={busy}
        stopInFlight={() => liveStopInFlight.current}
        renderStop={(venue, closing) => (
          <>
            {liveStopControl(venue, closing)}
            {unknownAlert}
            {state.unknownOutcome !== null && (
              <button type="button" disabled={busy} onClick={() => void refreshStatus()}>
                Refresh status
              </button>
            )}
            {liveStopError}
          </>
        )}
        onChanged={() => {
          onStatusMutated?.();
          void refreshStatus("auto");
        }}
      />
  ) : null;

  const nextActionLabel = paperControls
    ? "Next: pause new buys, resume, or stop"
    : state.unavailable
      ? "Next: retry paper status"
      : state.status === null
        ? "Next: waiting for paper status"
        : state.status?.armed
          ? "Next: controls unavailable"
          : "Next: start your paper run";

  const rehearsal = (
    <div className="kbot-paper-status__rehearsal" ref={rehearsalRef}>
      <DisclosureSection
        bare
        title="Synthetic paper rehearsal"
        summary="Try simulated fills with sample prices and a separate balance."
        badge="Advanced"
        badgeTone="advanced"
        defaultOpen={rehearsalFirst}
        storageKey={rehearsalFirst ? undefined : "krellbot.disclosure.paper.rehearsal"}
        data-testid="paper-rehearsal-disclosure"
      >
        <RehearsalPanel client={rehearsalClient} />
      </DisclosureSection>
    </div>
  );

  return (
    <section
      className="kbot-paper-status"
      role="region"
      aria-label={liveControls ? "Run controls" : "Paper controls"}
      data-testid="paper-status-panel"
      data-pending={state.pending ?? ""}
    >
      {rehearsalFirst ? rehearsal : null}
      {!liveControls && (
      <header className="kbot-paper-status__head">
        <h2 ref={titleRef} tabIndex={-1} className="kbot-paper-status__title">
          Paper status
        </h2>
        <p
          className="kbot-paper-status__next"
          data-testid="paper-status-next-action"
        >
          {nextActionLabel}
        </p>
      </header>
      )}
      {stoppedNote !== null ? (
        <StoppedNote
          text={stoppedNote.text}
          title={stoppedNote.title}
          focusFrom={stoppedNote.focusFrom}
          beside={stoppedNote.beside}
        />
      ) : null}
      {/* M31.1: a confirmed stop whose new revision then didn't start. */}
      {replaceNotice !== null ? (
        <ArmDiffNoticeView notice={replaceNotice} testId="paper-arm-replace-not-started" />
      ) : null}
      <div className="kbot-paper-status__body">
        <div
          className="kbot-paper-status__first-viewport"
          data-testid="paper-workstation-first-viewport"
        >
        {liveControls ?? (paperControls ? (
          <>
            <div className="kbot-paper-status__identity" data-testid="paper-status-identity">
              <details>
                <summary title="Show the strategy ID and exchange symbol">
                  {formatStrategyName(state.status?.pack_id) || "Paper strategy"}
                  {chartMarket ? ` · ${formatMarket(chartMarket)}` : null}
                </summary>
                <p className="kbot-paper-status__pack" data-testid="paper-status-pack">
                  {state.status?.pack_id} on {state.status?.venue} {state.status?.pair}
                </p>
              </details>
              <p className="kbot-paper-status__entries" data-testid="paper-status-entries">
                {entriesStatusText(state.sentence === "Entries paused", lossLimitHold)}
              </p>
            </div>
            <StatusReadLine atMs={state.statusReadAtMs} outOfDate={state.statusOutOfDate} />
            {client.getHealth ? <PaperHealthDetails health={health} /> : null}
            {typeof state.status?.armed_count === "number" &&
            state.status.armed_count > 1 ? (
              <p
                className="kbot-paper-status__multi"
                data-testid="paper-status-multi-deploy"
              >
                Showing 1 of {state.status.armed_count} armed deployments —
                see Armed paper runs for the full list.
              </p>
            ) : null}
            {/* The owned position + free cash, read from the persisted
                paper state via `GET /api/v1/paper/position`; free cash is
                rounded for display only. Never computed: a refused wire variant or a failed
                read renders the honest unavailable line instead of a
                zero position. */}
            {state.positionError !== null ? (
              <p
                className="kbot-paper-status__empty"
                role="alert"
                data-testid="paper-position-unavailable"
              >
                Owned position unavailable: {state.positionError}
              </p>
            ) : state.position !== null ? (
              onPositionSelect ? (
                <button
                  type="button"
                  className={`kbot-paper-status__position${
                    positionSelected
                      ? " kbot-paper-status__position--selected"
                      : ""
                  }`}
                  data-testid="paper-position"
                  title={positionTitle(state.position)}
                  aria-pressed={positionSelected}
                  onClick={() => {
                    onPositionSelect(
                      positionSelected ? null : state.position,
                    );
                  }}
                >
                  {positionSentence(state.position)}
                </button>
              ) : (
                <p
                  className="kbot-paper-status__position"
                  data-testid="paper-position"
                  title={positionTitle(state.position)}
                >
                  {positionSentence(state.position)}
                </p>
              )
            ) : positionReadable ? (
              <p
                className="kbot-paper-status__empty"
                data-testid="paper-position-pending"
              >
                Reading owned position…
              </p>
            ) : (
              <p
                className="kbot-paper-status__empty"
                data-testid="paper-position-unavailable"
              >
                Owned position unavailable
              </p>
            )}
            {/* M31.12: how long the position has been held, in closed bars,
                beside (never inside) the Owned position sentence, from
                `GET /api/v1/paper/position-age`. */}
            <PositionAgeLine read={positionAge} />
            {/* The resting stop in force, beside (never inside) the Owned
                position sentence, read from `GET /api/v1/paper/details`. */}
            <RestingStopLine
              read={state.restingStop}
              readable={detailsReadable}
              pair={state.status?.pair}
            />
            {/* M30.1: the paper P&L ledger for this market, beside (never
                inside) the Owned position sentence, which stays as it is.
                Read through the client's `getPnlLedger`; a client without it
                shows no ledger. Re-read with the chart's counters. Its key
                is its own: a sibling key shared with the loss-limit control
                would make React duplicate it. */}
            {hasPnlLedger(client) && chartMarket !== undefined ? (
              <PaperPnlLedger
                key={`ledger ${chartMarket.venue} ${chartMarket.pair}`}
                client={client}
                venue={chartMarket.venue}
                pair={chartMarket.pair}
                packId={state.status?.pack_id}
                refreshKey={armEpoch + runRereads}
              />
            ) : null}
            {/* M30.5: the next entry's size, beside (never inside) the Owned
                position sentence, from `GET /api/v1/paper/size-preview`. */}
            <SizePreviewNote read={sizePreview} testId="paper-size-preview" />
            {paperControls && chartMarket && state.status?.pack_id && (
              <ReplayComparePanel
                key={JSON.stringify([chartMarket.venue, chartMarket.pair, state.status.pack_id, armEpoch, runRereads])}
                {...chartMarket}
                pack={state.status.pack_id}
              />
            )}
            {/* M35.5: the strategy review, beside Why different?. It reads
                nothing until asked. A new run, pair or venue remounts it,
                which drops a late answer; a refresh keeps a typed reason. */}
            {paperControls && chartMarket && state.status?.pack_id && (
              <StrategyReviewCard
                key={JSON.stringify([chartMarket.venue, chartMarket.pair, state.status.pack_id, armEpoch])}
                venue={chartMarket.venue}
                pair={chartMarket.pair}
              />
            )}
            {/* M41: the run's controls are one "Control the run" group, Stop
                in the destructive style, with what Pause and Stop do inside
                it. The panel's own tools (Export, Refresh status) sit apart,
                under a hairline. A sale always requires the typed pair. */}
            <div className="kbot-paper-status__actions kbot-paper-status__run-actions">
              <div
                className="kbot-paper-status__control"
                role="group"
                aria-labelledby={runControlsTitleId}
                data-testid="paper-run-controls"
              >
                <h3
                  id={runControlsTitleId}
                  className="kbot-paper-status__control-title"
                >
                  Control the run
                </h3>
                <div className="kbot-paper-status__control-buttons">
                  <button
                    type="button"
                    className="kbot-paper-status__action"
                    disabled={busy}
                    aria-describedby={runControlsDisclosureId}
                    onClick={() => {
                      void handlePause();
                    }}
                  >
                    {state.pending === "pause"
                      ? "Pausing…"
                      : "Pause new buys (doesn't sell)"}
                  </button>
                  <button
                    type="button"
                    className="kbot-paper-status__action"
                    disabled={busy}
                    onClick={() => {
                      void handleResume();
                    }}
                  >
                    {state.pending === "resume" ? "Resuming…" : "Resume new buys"}
                  </button>
                </div>
                <fieldset className="kbot-paper-status__stop-choice" disabled={busy}>
                  <legend>When stopping this run</legend>
                  <label>
                    <input
                      type="radio"
                      name={stopChoiceId}
                      checked={!closeFirst}
                      onChange={() => {
                        setCloseFirst(false);
                        setCloseConfirmValue("");
                      }}
                    />
                    Keep managed exits (default)
                  </label>
                  <label>
                    <input
                      type="radio"
                      name={stopChoiceId}
                      checked={closeFirst}
                      aria-controls={closeConfirmId}
                      onChange={() => {
                        setCloseFirst(true);
                        setCloseConfirmValue("");
                        closeInput.current?.focus();
                      }}
                    />
                    Close position now
                  </label>
                </fieldset>
                <div className="kbot-paper-status__control-buttons">
                  <button
                    type="button"
                    className="kbot-paper-status__action kbot-paper-status__action--danger"
                    disabled={busy || closeFirst}
                    aria-describedby={runControlsDisclosureId}
                    onClick={() => {
                      void handleDisarm();
                    }}
                  >
                    {state.pending === "disarm" ? "Stopping…" : "Stop paper run"}
                  </button>
                </div>
                <p
                  className="kbot-paper-status__empty"
                  id={runControlsDisclosureId}
                  data-testid="paper-stop-run-disclosure"
                >
                  {PAUSE_NEW_BUYS_DISCLOSURE} {STOP_RUN_DISCLOSURE}
                </p>
              </div>
              {/* Close position: sells only this strategy's own quantity after
                  the operator types the pair back. The input is never
                  prefilled; the backend's own check is the validator. */}
              <div
                className="kbot-paper-status__close"
                data-testid="paper-close-position"
              >
                <label
                  className="kbot-paper-status__field"
                  htmlFor={closeConfirmId}
                >
                  Type {state.status?.pair} to close the position
                  <input
                    id={closeConfirmId}
                    ref={closeInput}
                    className="kbot-paper-status__input"
                    data-testid="paper-close-position-confirm"
                    type="text"
                    autoComplete="off"
                    spellCheck={false}
                    value={closeConfirmValue}
                    onChange={(event) => {
                      if (event.target.value !== "") setCloseFirst(true);
                      setCloseConfirmValue(event.target.value);
                    }}
                    disabled={busy}
                  />
                </label>
                <button
                  type="button"
                  className="kbot-paper-status__action kbot-paper-status__action--caution"
                  data-testid="paper-close-position-apply"
                  aria-describedby={closeDisclosureId}
                  disabled={busy || !closeConfirmed}
                  onClick={() => {
                    void handleClose();
                  }}
                >
                  {state.pending === "close" ? "Closing…" : "Close position"}
                </button>
                <p
                  className="kbot-paper-status__empty"
                  id={closeDisclosureId}
                  data-testid="paper-close-position-disclosure"
                >
                  {CLOSE_POSITION_DISCLOSURE}
                </p>
              </div>
              {state.closeEcho !== null ? (
                <p role="status" data-testid="paper-close-position-ok">
                  {state.closeEcho.message}
                </p>
              ) : null}
              <div
                className="kbot-paper-status__tools"
                data-testid="paper-status-tools"
              >
                <PaperStatusCsvExport status={state.status} />
                <button
                  type="button"
                  className="kbot-paper-status__action"
                  disabled={busy}
                  onClick={() => {
                    void refreshStatus();
                  }}
                >
                  Refresh status
                </button>
              </div>
            </div>
            {/* P&L + position (or mark) series from journal/export APIs,
                for the strategy this status shows. One read per armed
                mount / armEpoch bump / refreshKey bump / market change
                (both counters only grow, so their sum changes with
                either); fakes in tests.
                Keyed on the market so a switch never shows the old
                strategy's chart while the new one is read. */}
            <PaperPnlPositionChart
              key={chartMarket ? `${chartMarket.venue} ${chartMarket.pair}` : "none"}
              client={client}
              armed={true}
              refreshKey={armEpoch + runRereads}
              market={chartMarket}
            />
            {/* Raise the resting stop. Mounted only in the armed paper
                branch. The current stop is shown read-only above
                (paper-resting-stop); the input is never prefilled and
                there is no below-current check client-side — the
                backend checks it against the wallet's own stop and its
                plain refusal sentence is shown as-is.
                Kept visible as contextual detail next to pause/disarm. */}
            <div
              className="kbot-paper-status__raise-stop"
              data-testid="paper-raise-stop"
            >
              <label
                className="kbot-paper-status__field"
                htmlFor="paper-raise-stop-input"
              >
                New resting stop
                <input
                  id="paper-raise-stop-input"
                  className="kbot-paper-status__input"
                  data-testid="paper-raise-stop-input"
                  type="text"
                  inputMode="decimal"
                  value={raiseStopValue}
                  onChange={(event) => {
                    setRaiseStopValue(event.target.value);
                    setRaiseStopTyped(true);
                  }}
                  disabled={busy}
                  aria-describedby={raiseStopWarningId}
                />
              </label>
              <button
                type="button"
                className="kbot-paper-status__action"
                data-testid="paper-raise-stop-apply"
                disabled={busy || !raiseStopValid}
                onClick={() => {
                  void handleRaiseStop();
                }}
              >
                {state.pending === "raise_stop"
                  ? "Raising…"
                  : "Apply new stop"}
              </button>
              {/* Always shown: the price check can't run until the engine
                  records each bar's close, so say what such a stop does. */}
              <p
                className="kbot-paper-status__empty"
                id={raiseStopWarningId}
                data-testid="paper-raise-stop-warning"
              >
                {RAISE_STOP_AT_PRICE_WARNING}
              </p>
              {raiseStopTyped && !raiseStopValid ? (
                <p
                  className="kbot-paper-status__error"
                  data-testid="paper-raise-stop-error"
                >
                  Enter the new stop as a plain decimal, e.g. 1050 or 250.50
                </p>
              ) : null}
            </div>
            {state.raiseStopEcho !== null ? (
              <p data-testid="paper-raise-stop-ok">{state.raiseStopEcho}</p>
            ) : null}
            <DailyLossLimitControl
              key={`${state.status?.venue ?? ""}\0${state.status?.pair ?? ""}`}
              venue={state.status?.venue ?? ""}
              pair={state.status?.pair ?? ""}
              refreshKey={runRereads}
              client={client}
              onChanged={handleLossLimitChanged}
            />
            {unknownAlert}
            {state.errorMessage !== null ? (
              <div>
              <p
                className="kbot-paper-status__error"
                role="alert"
                data-testid="paper-status-error"
              >
                {state.errorMessage}
              </p>
              <DiagnosticReport />
              </div>
            ) : null}
            <DisclosureSection
              bare
              key={`arm-another-${armsConfirmed}`}
              title="Start another paper run"
              summary="Arm another validated strategy on a different venue or pair"
              badge="Advanced"
              badgeTone="advanced"
              defaultOpen={false}
              forceOpen={
                preferredRevisionId !== null &&
                preferredRevisionId !== lastArmedPreferredId
              }
              storageKey="krellbot.disclosure.paper.arm-another"
              data-testid="paper-arm-another-disclosure"
            >
              <ArmForm
                client={client}
                onOpenStrategies={onOpenStrategies}
                onArmConfirmed={handleArmConfirmed}
                onPendingChange={handleArmPending}
                preferredRevisionId={preferredRevisionId}
                revisionReader={armRevisionReader}
                capitalReader={armCapitalReader}
                onReplaceNotStarted={handleReplaceNotStarted}
              />
            </DisclosureSection>
          </>
        ) : liveStopMarket !== null ? (
          <>
            <p className="kbot-paper-status__pack" data-testid="live-run-market">
              Live run: {liveRunLabel(state.status)}
            </p>
            <p className="kbot-paper-status__empty" data-testid="paper-status-empty">
              Controls unavailable for a live run, except Stop live run.
            </p>
            {/* Stop live run removes the arm only; what stays at the exchange
                is said beside it, before it is pressed. */}
            <div className="kbot-paper-status__actions kbot-paper-status__run-actions">
              {liveStopControl(liveStopMarket.venue, false)}
              <div className="kbot-paper-status__tools">
                <button
                  type="button"
                  className="kbot-paper-status__action"
                  disabled={busy}
                  onClick={() => {
                    void refreshStatus();
                  }}
                >
                  Refresh status
                </button>
              </div>
            </div>
            {unknownAlert}
            {liveStopError}
          </>
        ) : state.status?.armed ? (
          <p className="kbot-paper-status__empty" data-testid="paper-status-empty">
            Controls unavailable
          </p>
        ) : state.unavailable ? (
          <>
            <p
              className="kbot-paper-status__empty"
              role="alert"
              data-testid="paper-status-unavailable"
            >
              Paper status unavailable
            </p>
            <div className="kbot-paper-status__actions">
              <button
                type="button"
                className="kbot-paper-status__action"
                onClick={() => {
                  void refreshStatus();
                }}
              >
                Retry status
              </button>
            </div>
            {unknownAlert}
          </>
        ) : state.status === null ? (
          // No response yet: availability is unknown, so no unarmed claim
          // and no command controls until a real status arrives.
          <p className="kbot-paper-status__empty" data-testid="paper-status-loading">
            Checking paper status…
          </p>
        ) : (
          // Confirmed unarmed (first session): one job panel — prompt + arm.
          // Empty chart / rehearsal stay demoted until armed (M25.6).
          <div
            className="kbot-paper-status__first-session"
            data-testid="paper-first-session-arm"
          >
            <p
              className="kbot-paper-status__prompt"
              data-testid="paper-status-empty"
            >
              Start a paper run with the strategy you picked
            </p>
            <ArmForm
              client={client}
              initialDrafts={initialDrafts?.status === state.status ? initialDrafts : undefined}
              onOpenStrategies={onOpenStrategies}
              onArmConfirmed={handleArmConfirmed}
              onPendingChange={handleArmPending}
              preferredRevisionId={preferredRevisionId}
              revisionReader={armRevisionReader}
              capitalReader={armCapitalReader}
              onReplaceNotStarted={handleReplaceNotStarted}
            />
            <DisclosureSection
              bare
              title="Paper chart"
              summary="See profit, loss and position history once the run records data."
              badge="Advanced"
              badgeTone="advanced"
              defaultOpen={false}
              storageKey="krellbot.disclosure.paper.first-session-chart"
              data-testid="paper-first-session-chart-disclosure"
            >
              <div
                className="kbot-paper-chart kbot-paper-chart--honest-empty"
                data-testid="paper-chart-honest-empty"
                aria-label="Paper chart empty"
              >
                <p className="kbot-paper-chart__empty">
                  No journal series yet. Start a paper run to plot P&L from
                  recorded fills — never fabricated.
                </p>
              </div>
            </DisclosureSection>
          </div>
        ))}
        </div>
        {rehearsalFirst ? null : rehearsal}
        <DisclosureSection
          bare
          title="TradingView alert"
          summary="Preview only · No orders"
          badge="Advanced"
          badgeTone="advanced"
          defaultOpen={false}
          storageKey="krellbot.disclosure.paper.tradingview"
        >
          <TradingViewAlertPreview />
        </DisclosureSection>
      </div>
    </section>
  );
}
