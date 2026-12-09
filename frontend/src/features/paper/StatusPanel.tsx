import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  type FocusEvent,
  type JSX,
} from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import {
  exactTitle,
  formatMoney,
  formatPrice,
  formatQuantity,
  formatWholeOrCents,
} from "../../components/format/decimalFormat";
import { DiagnosticReport } from "../diagnostics/DiagnosticReport";
import { getCsrf } from "../../session";
import { paperMarketAvailability } from "./marketAvailability";
import type {
  PaperArmDraftSummary,
  PaperClient,
  PaperCommandResult,
  PaperDailyLossLimitClient,
  PaperPosition,
  PaperStatus,
  PaperStatusSelect,
} from "./client";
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
  PAUSE_NEW_BUYS_DISCLOSURE,
  STOP_RUN_DISCLOSURE,
} from "./stopRunDisclosure";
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
   * while a command waits for its reply, or an arm is in flight, is skipped:
   * that work ends with its own read. One that lands while a status read is
   * out reads once that read ends.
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

type CommandName = "pause" | "resume" | "disarm" | "raise_stop" | "close";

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

/**
 * What keeps every command unavailable until a status read that started
 * after it has completed: a command whose outcome is unknown, or a reply the
 * panel did not show (or showed late) that a read must follow.
 */
type CommandLock = {
  command: CommandName;
  /** The run the command was sent for (``marketIdentity``), and its name in words. */
  about: string | null;
  run: string;
  /** Why the outcome is unknown, in plain words; null once only a read is awaited. */
  why: string | null;
  /** Why the last status read failed while the outcome is still unknown. */
  readFailed: string | null;
};

type PanelState = {
  status: PaperStatus | null;
  sentence: EntriesSentence;
  errorMessage: string | null;
  unavailable: boolean;
  pending: CommandName | null;
  /** The run the pending command was sent for (``marketIdentity``); its busy label shows only there. */
  pendingAbout: string | null;
  /** A status read failed; what the panel says about it. */
  unknownOutcome: string | null;
  /** The command ``unknownOutcome`` is about; null for a status read alone. */
  unknownFor: CommandName | null;
  /** The command ``errorMessage`` (a refusal) is about, and the run it was sent for. */
  refusalFor: CommandName | null;
  refusalAbout: string | null;
  /** While set, every command button stays unavailable (see ``CommandLock``). */
  lock: CommandLock | null;
  /** A confirmed reply that came after its command was shown as unknown, about the run it was sent for. */
  confirmedLate: { command: CommandName; text: string; about: string | null } | null;
  /** Backend-confirmed raise-stop echo, mirrored verbatim from `message`. */
  raiseStopEcho: string | null;
  /** Backend-confirmed close echo, mirrored verbatim from `message`. */
  closeEcho: string | null;
  /** Owned position read from `GET /api/v1/paper/position`; null = none read. */
  position: PaperPosition | null;
  /** Honest failure surface for a position read that did not decode. */
  positionError: string | null;
  /** Resting stop read for the confirmed market; null = none read yet. */
  restingStop: RestingStopRead | null;
};

const INITIAL_STATE: PanelState = {
  status: null,
  sentence: "Entries active",
  errorMessage: null,
  unavailable: false,
  pending: null,
  pendingAbout: null,
  unknownOutcome: null,
  unknownFor: null,
  refusalFor: null,
  refusalAbout: null,
  lock: null,
  confirmedLate: null,
  raiseStopEcho: null,
  closeEcho: null,
  position: null,
  positionError: null,
  restingStop: null,
};

type PanelAction =
  | { type: "status"; status: PaperStatus }
  | { type: "unavailable" }
  /** ``about``: the run the command is sent for. */
  | { type: "command-start"; command: CommandName; about: string | null }
  | { type: "command-refused"; command: CommandName; about: string | null; message: string }
  /** No reply in time, or none at all: the command may or may not have been applied. */
  | { type: "command-unknown"; command: CommandName; about: string | null; run: string; why: string }
  /**
   * The command is answered, but the commands wait for a status read that
   * starts now: the reply was not shown here, or was shown late.
   */
  | { type: "command-held"; command: CommandName; about: string | null; run: string }
  /**
   * A status read failed. ``reason`` is why, in plain words; ``message`` is
   * what to say unless a command's outcome is still unknown. ``command``
   * names the command it followed, if any.
   */
  | { type: "read-failed"; reason: string; message: string; command?: CommandName }
  /** A status read that started after the lock completed. */
  | { type: "commands-reopened" }
  /**
   * A read showed another run, and the run this panel's own Stop was sent
   * for still reads armed (or could not be read): its outcome, which went
   * unknown, is still unknown, and said as it was.
   */
  | { type: "stop-still-unknown"; about: string | null; run: string; why: string }
  | { type: "position"; position: PaperPosition }
  | { type: "position-failed"; message: string }
  | { type: "resting-stop"; read: RestingStopRead }
  | {
      type: "command-ok";
      command: CommandName;
      /** The run the command was sent for. */
      about: string | null;
      status: PaperStatus | null;
      sentence?: EntriesSentence;
      raiseStopEcho?: string | null;
      closeEcho?: string | null;
      /** The reply came after the command was shown as unknown. */
      late?: boolean;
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

function refusalMessage(
  command: CommandName | "arm",
  result: PaperCommandResult | null | undefined,
): string {
  return summarizePaperCommandRefusal(commandLabel(command), result).label;
}

/**
 * How long a command waits for its reply before the panel says its outcome
 * is unknown. The request itself is left alone: never aborted, never sent
 * again. Only a status read that starts after that reopens the commands.
 */
export const PAPER_COMMAND_REPLY_BOUND_MS = 10_000;
const NO_REPLY_REASON = "no reply after 10 seconds";

/**
 * A command sent from the panel, until it no longer holds the commands.
 * "pending": waiting for its reply. "unknown": no reply in time, or none at
 * all. "held": answered, and the commands wait for a status read that starts
 * after the answer (the reply was not shown here, or was shown late).
 */
type CommandFlight = {
  gen: number;
  command: CommandName;
  phase: "pending" | "unknown" | "held";
  /** The lock holding the commands; 0 while pending. */
  lock: number;
  /** Its confirmation already told the rest of the workstation (a reply not shown here). */
  told: boolean;
};

/**
 * What started a status read: Refresh status ("manual"), a refreshKey bump
 * ("auto"), a command's reply ("reply"), or the market asked for, or a
 * confirmed arm ("select").
 */
type ReadSource = "manual" | "auto" | "reply" | "select";

/**
 * A status read asked for while another was out, to start once that one
 * ends. ``focusFrom`` and ``stopped`` are ``refreshStatus``'s own.
 */
type QueuedRead = {
  source: "manual" | "auto" | "reply";
  focusFrom: StopFocus | null;
  stopped: PaperStatus | null;
};

/**
 * Pause, Resume or Stop, pressed: the run it was sent for, and what held
 * focus as it was pressed. ``settled`` once its reply lands, or once a read
 * finds the run a Stop was sent for no longer armed. ``why`` is why its
 * outcome went unknown, if it did.
 */
type RunControlPress = {
  gen: number;
  command: CommandName;
  run: PaperStatus;
  focus: StopFocus;
  settled: boolean;
  why: string | null;
};

/** Whether the market asked for is this run's own. */
function asksFor(select: PaperStatusSelect | undefined, run: PaperStatus): boolean {
  return select !== undefined && select.venue === run.venue && select.pair === run.pair;
}

/** Pause, Resume and Stop: the commands in the "Control the run" group. */
const RUN_CONTROL_COMMANDS: ReadonlySet<CommandName> = new Set(["pause", "resume", "disarm"]);

function isRunControl(command: CommandName | null): boolean {
  return command !== null && RUN_CONTROL_COMMANDS.has(command);
}

/**
 * Why an outcome or a read is unknown, in plain words. ``fetch`` rejects with
 * a TypeError when nothing answered ("Failed to fetch"); an HTTP error keeps
 * its status, which the server did send.
 */
function unknownReason(reason: unknown): string {
  return reason instanceof TypeError ? "Krellbot didn't answer" : transportDetail(reason);
}

/**
 * What the panel says while a command's outcome is unknown, or null while the
 * commands only wait for a read. It names the run the command was sent for
 * when the panel shows another (``shown``). A status read that failed since
 * is said in the same message: the outcome is still unknown.
 */
function lockMessage(lock: CommandLock, shown: string | null): string | null {
  if (lock.why === null) {
    return null;
  }
  const outcome = `${commandLabel(lock.command)} outcome`;
  const run = lock.about !== null && lock.about === shown ? "" : ` for ${lock.run}`;
  return lock.readFailed !== null
    ? `${outcome} still unknown${run}: status refresh failed (${lock.readFailed}). Refresh status before retrying.`
    : `${outcome} unknown${run}: ${lock.why}. Refresh status to see the server state before retrying.`;
}

/**
 * What the panel says while the commands wait for a status read after a
 * command's reply (the lock holds no unknown outcome): a read is in
 * progress, as a status. It names the run the command was sent for when the
 * panel shows another.
 */
function readingMessage(lock: CommandLock, shown: string | null): string {
  const run = lock.about !== null && lock.about === shown ? "" : ` for ${lock.run}`;
  return `Reading status after the reply to ${commandLabel(lock.command)}${run}…`;
}

/**
 * A run's message (a refusal, a late confirmation) is kept while the panel
 * shows that run, and goes once it shows another.
 */
function stillAbout(about: string | null, shown: PaperStatus | null): boolean {
  return about === null || about === marketIdentity(shown);
}

/** A reply that lands after its command was shown as unknown, and that is still the newest word on it. */
function confirmedLateMessage(command: CommandName): string {
  return `${commandLabel(command)} confirmed. The reply came late.`;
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
 */
async function postClosePosition(
  venue: string,
  pair: string,
  confirmation: string,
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
      payload: { venue, pair, confirmation },
    }),
  });
  if (!response.ok) {
    throw new Error(`positions.close failed: ${response.status}`);
  }
  return (await response.json()) as PaperCommandResult;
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
 * What held keyboard focus when one of the panel's own run controls (Pause,
 * Resume, Stop) was pressed, and whether focus has gone anywhere else since,
 * watched until the command is answered.
 */
type StopFocus = {
  /** What the press holds: the pressed control, or where the panel moved focus for it. */
  readonly owner: Element | null;
  /** Whether the last element to take focus since the press was something other than ``owner``. */
  readonly moved: () => boolean;
  /**
   * Whether the person scrolled the page since the press (a wheel, a touch,
   * or a key that scrolls): then the panel leaves the page where they put it.
   */
  readonly scrolled: () => boolean;
  /**
   * Move focus to ``target`` for the press (the pressed control was disabled,
   * or its outcome landed): the press then holds ``target``, so this move is
   * not the person moving on.
   */
  readonly handOff: (target: HTMLElement) => void;
  /** Stop watching; ``moved`` and ``scrolled`` keep their last answers. */
  readonly release: () => void;
};

/** Keys that scroll the page when focus is not in a field. */
const SCROLL_KEYS: ReadonlySet<string> = new Set(["PageUp", "PageDown", "Home", "End", "ArrowUp", "ArrowDown", " "]);

/** Whether this key press scrolls the page, as far as can be told before the browser acts on it. */
function scrollsThePage(event: KeyboardEvent): boolean {
  if (!SCROLL_KEYS.has(event.key) || event.altKey || event.ctrlKey || event.metaKey) {
    return false;
  }
  const target = event.target instanceof Element ? event.target : null;
  if (target?.closest("input, textarea, select, [contenteditable]") != null) {
    return false;
  }
  // Space presses a focused button or link rather than scrolling.
  return event.key !== " " || target?.closest("button, a[href], summary, [role='button']") == null;
}

/** Start watching focus, and scrolling, as one of the panel's run controls is pressed. */
function watchStopFocus(doc: Document): StopFocus {
  let owner = doc.activeElement;
  let moved = false;
  let scrolled = false;
  const watching = new AbortController();
  doc.addEventListener(
    "focusin",
    (event) => {
      moved = event.target !== owner;
    },
    { capture: true, signal: watching.signal },
  );
  const sawScroll = (): void => {
    scrolled = true;
  };
  doc.addEventListener("wheel", sawScroll, { capture: true, passive: true, signal: watching.signal });
  doc.addEventListener("touchmove", sawScroll, { capture: true, passive: true, signal: watching.signal });
  doc.addEventListener(
    "keydown",
    (event) => {
      if (scrollsThePage(event)) {
        scrolled = true;
      }
    },
    { capture: true, signal: watching.signal },
  );
  return {
    get owner() {
      return owner;
    },
    moved: () => moved,
    scrolled: () => scrolled,
    handOff: (target) => {
      owner = target;
      // The panel brings it into view itself, once what was said is shown,
      // unless the person scrolled away.
      target.focus({ preventScroll: true });
    },
    release: () => watching.abort(),
  };
}

/** Scroll ``element`` into view by the least distance, where the browser can. */
function bringIntoView(element: HTMLElement | null): void {
  if (element !== null && typeof element.scrollIntoView === "function") {
    element.scrollIntoView({ block: "nearest" });
  }
}

/**
 * Whether the press still holds keyboard focus: nothing else has taken focus
 * since the control was pressed, and focus is still on what had it, or on
 * nothing because that button was disabled or left the page with the run it
 * stopped. Focus that went anywhere else means the person moved on while the
 * command was answered (opened the header's More menu, or moved to another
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
 * opened, are left as they are, and the note is still announced. A person
 * who scrolled away meanwhile is not scrolled back to it. A stop made
 * elsewhere (the fleet, the armed records) leaves focus where it is.
 */
function StoppedNote({
  text,
  title,
  focusFrom,
}: {
  text: string;
  title?: string;
  focusFrom: StopFocus | null;
}): JSX.Element {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const note = ref.current;
    if (note !== null && focusFrom !== null && stopStillHoldsFocus(focusFrom, note.ownerDocument)) {
      note.focus(focusFrom.scrolled() ? { preventScroll: true } : undefined);
    }
  }, [text, focusFrom]);
  return (
    <div
      ref={ref}
      role="status"
      tabIndex={-1}
      className="kbot-paper-status__stopped-note"
      data-testid="paper-status-stopped-note"
    >
      <p title={title}>{text}</p>
    </div>
  );
}

/**
 * Whether a re-read says the run the panel showed is no longer armed: it was
 * armed, the read was for that same run, and the read finds nothing armed
 * there. A read for no run in particular gets the first run still going, so
 * it counts only when nothing is left; a switch to another run there shows
 * without a note.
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
      ? { text: leftInPlaceSentence(run.left_in_place), exact: leftInPlaceTitle(run.left_in_place) }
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
      const keepRefusal = state.errorMessage !== null && stillAbout(state.refusalAbout, next);
      return {
        ...state,
        status: next,
        unavailable: false,
        unknownOutcome: null,
        unknownFor: null,
        // A command whose outcome is still unknown stays said until a read
        // that started after it reopens the commands ("commands-reopened");
        // this read landed, so no read failure is said with it any more.
        lock: state.lock?.readFailed != null ? { ...state.lock, readFailed: null } : state.lock,
        // What was said about one run goes once the panel shows another.
        errorMessage: keepRefusal ? state.errorMessage : null,
        refusalFor: keepRefusal ? state.refusalFor : null,
        refusalAbout: keepRefusal ? state.refusalAbout : null,
        confirmedLate:
          state.confirmedLate !== null && stillAbout(state.confirmedLate.about, next) ? state.confirmedLate : null,
        sentence: next.armed ? sentenceFor(next.entries_paused) : state.sentence,
        position: keepPosition ? state.position : null,
        positionError: keepError ? state.positionError : null,
        restingStop: keptRestingStop(next, state.restingStop),
      };
    }
    case "commands-reopened": {
      return { ...state, lock: null };
    }
    case "stop-still-unknown": {
      // Said where an unknown Stop is said, beside the run controls, naming
      // the run it was sent for when the panel shows another.
      return {
        ...state,
        unknownOutcome: lockMessage(
          { command: "disarm", about: action.about, run: action.run, why: action.why, readFailed: null },
          marketIdentity(state.status),
        ),
        unknownFor: "disarm",
      };
    }
    case "command-held": {
      return {
        ...state,
        pending: null,
        lock: { command: action.command, about: action.about, run: action.run, why: null, readFailed: null },
      };
    }
    case "unavailable": {
      // Availability is unknown: drop the cached status rather than keep
      // acting on it, and never manufacture an unarmed response.
      return {
        ...state,
        status: null,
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
    case "command-start": {
      return {
        ...state,
        pending: action.command,
        pendingAbout: action.about,
        errorMessage: null,
        unknownOutcome: null,
        unknownFor: action.command,
        refusalFor: action.command,
        confirmedLate: null,
        raiseStopEcho: null,
        closeEcho: null,
      };
    }
    case "command-refused": {
      // A refusal is the command's own answer, even a late one: it replaces
      // the unknown outcome it answers.
      return {
        ...state,
        pending: null,
        errorMessage: action.message,
        refusalFor: action.command,
        refusalAbout: action.about,
        unknownOutcome: null,
        unknownFor: null,
        confirmedLate: null,
      };
    }
    case "command-unknown": {
      // No reply in time, or none at all: the command may or may not have
      // been applied. Keep the last confirmed state, never claim success or
      // disarm, never send the command again, and keep every command
      // unavailable until a fresh status read. One message says it.
      return {
        ...state,
        pending: null,
        lock: { command: action.command, about: action.about, run: action.run, why: action.why, readFailed: null },
        unknownOutcome: null,
        unknownFor: null,
      };
    }
    case "read-failed": {
      // While a command's outcome is unknown, a failed read leaves it
      // unknown: the one message says both.
      if (action.command === undefined && state.lock !== null && state.lock.why !== null) {
        return { ...state, unknownOutcome: null, lock: { ...state.lock, readFailed: action.reason } };
      }
      // Otherwise it is said where the command it follows is said: beside a
      // command still pending or waited on, else the panel's own place.
      const about = action.command ?? state.pending ?? state.lock?.command ?? null;
      return { ...state, unknownOutcome: action.message, unknownFor: about };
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
      // A read since the press may have brought newer facts about the same
      // run (Refresh status reads while a command waits); keep those.
      const sameRun =
        action.status?.armed === true &&
        state.status?.armed === true &&
        marketIdentity(action.status) !== null &&
        marketIdentity(action.status) === marketIdentity(state.status);
      const nextStatus = sameRun ? state.status : action.status;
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
        unknownFor: null,
        // A late Stop is said by the stopped note, about the run it stopped.
        confirmedLate:
          action.late === true && action.command !== "disarm"
            ? { command: action.command, text: confirmedLateMessage(action.command), about: action.about }
            : null,
        status: nextStatus,
        sentence: action.sentence ?? state.sentence,
        raiseStopEcho: action.raiseStopEcho ?? state.raiseStopEcho,
        closeEcho: action.closeEcho ?? state.closeEcho,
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
  useEffect(() => {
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
  const pairSuffix = row.pair !== "" ? ` (${row.pair})` : "";
  if (row.label !== "") {
    return `${row.label}${pairSuffix} — ${shortId}`;
  }
  return `${shortId}${pairSuffix}`;
}

/**
 * The paper arm form: pick an existing owned, runnable revision, enter a
 * paper balance and arm it through the authenticated ``paper.arm``
 * command. Only backend-confirmed outcomes change the visible state; a
 * refusal keeps the form, a transport failure is surfaced as unknown.
 */
function ArmForm({
  client,
  onArmConfirmed,
  onPendingChange,
  preferredRevisionId = null,
  revisionReader,
  capitalReader,
  onReplaceNotStarted,
}: {
  client: PaperClient;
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

  const [drafts, setDrafts] = useState<PaperArmDraftSummary[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [revisionId, setRevisionId] = useState("");
  const [venue, setVenue] = useState(ARM_VENUES[0]);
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
    list
      .call(client)
      .then((rows) => {
        if (cancelled) {
          return;
        }
        // Only runnable (validated/deployed) revisions may be armed;
        // the backend refuses the rest, so they are not offered.
        const armable = rows.filter((row) => row.runnable === true);
        setDrafts(armable);
        setLoadError(null);
        const initialDraft = armable.find((row) => row.revision_id === preferredRevisionId) ?? armable[0];
        const firstVenue = initialDraft?.markets?.[0]?.venue;
        if (firstVenue && ARM_VENUES.includes(firstVenue)) {
          setVenue(firstVenue);
        }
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
  }, [client, canArm, preferredRevisionId]);

  // M30.5: what this strategy's first paper buy would take at the typed
  // balance, read without arming once the form names a strategy, a market
  // on the venue and a balance above zero.
  const previewDraft = drafts?.find((row) => row.revision_id === revisionId) ?? null;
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
    <div className="kbot-paper-status__arm" data-testid="paper-arm-form">
      <h3 className="kbot-paper-status__arm-title">Start your paper run</h3>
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
              // An explicit retry is a new user action: reload the list.
              const list = client.listOwnedDrafts;
              if (list === undefined || inFlightRef.current) {
                return;
              }
              setLoadError(null);
              list
                .call(client)
                .then((rows) => {
                  const armable = rows.filter((row) => row.runnable === true);
                  setDrafts(armable);
                  setRevisionId((current) =>
                    current === "" && armable.length > 0
                      ? armable[0].revision_id
                      : current,
                  );
                })
                .catch((reason: unknown) => {
                  setDrafts(null);
                  setLoadError(
                    reason instanceof Error ? reason.message : String(reason),
                  );
                });
            }}
          >
            Retry revisions
          </button>
        </>
      ) : drafts === null ? (
        <p className="kbot-paper-status__empty" data-testid="paper-arm-loading">
          Loading saved revisions…
        </p>
      ) : drafts.length === 0 ? (
        <p className="kbot-paper-status__empty" data-testid="paper-arm-empty">
          No runnable saved revisions. Open Strategies, save a draft, then validate it.
        </p>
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
                if (firstMarket && ARM_VENUES.includes(firstMarket.venue)) {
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
                {ARM_VENUES.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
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
            <p data-testid="paper-market-availability">
              {selectedPair
                ? paperMarketAvailability(venue, selectedPair, selectedDraft.timeframe ?? "")
                : selectedDraft.markets
                  ? "This strategy has no market on the selected exchange."
                  : "Check that the strategy has a market on the selected exchange."}
              {selectedPair && paperMarketAvailability(venue, selectedPair, selectedDraft.timeframe ?? "").includes("offline candle replay") ? (
                <> <a href="https://github.com/d4rkpr10r-Labs/krellbot/blob/main/docs/paper.md#run-a-tick" target="_blank" rel="noreferrer">Offline replay instructions</a></>
              ) : null}
            </p>
          ) : null}
          <SizePreviewNote read={sizePreview} testId="paper-arm-size-preview" armForm />
          {!balanceValid ? (
            <p
              className="kbot-paper-status__error"
              data-testid="paper-arm-balance-error"
            >
              Enter the paper balance as a plain decimal, e.g. 1000 or 250.50
            </p>
          ) : null}
          <button
            ref={submitRef}
            type="button"
            className="kbot-paper-status__action"
            data-testid="paper-arm-submit"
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

export function StatusPanel({
  client,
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
  // Synchronous guard so a rapid double click cannot dispatch a duplicate
  // command before React re-renders the disabled buttons. True from the
  // press until the reply is handled (with its own read), or until the
  // outcome is shown as unknown.
  const commandInFlightRef = useRef(false);
  // Bumped on every status read start and on unmount so a late response from
  // a superseded read never updates the panel: the latest read to start wins.
  const epochRef = useRef(0);
  // The status read the panel waits for, while it is still the latest to
  // start: what started it, and the lock it started under. Reads and
  // commands never wait for each other.
  const readingRef = useRef<{ epoch: number; source: ReadSource; lockAtStart: number } | null>(null);
  // A read asked for while another was out: it starts as soon as that one ends.
  const queuedReadRef = useRef<QueuedRead | null>(null);
  // Every press is one generation. A reply is shown only while its command
  // is still the one the panel waits on (``flightRef``), and the panel still
  // shows the run and the market it was sent for; any other reply only reads
  // status again.
  const commandGenRef = useRef(0);
  const flightRef = useRef<CommandFlight | null>(null);
  // Numbers each lock, so that only a read started under it reopens the commands.
  const lockCountRef = useRef(0);
  const replyTimerRef = useRef<{ gen: number; timer: ReturnType<typeof setTimeout> } | null>(null);
  // What held focus as a run control was pressed, kept until its reply lands.
  const pressRef = useRef<RunControlPress | null>(null);
  // The shell's handler as of the latest render, for reads and replies that land later.
  const onStatusMutatedRef = useRef(onStatusMutated);
  const refreshButtonRef = useRef<HTMLButtonElement>(null);
  // The run the panel shows, as of the latest status it was given (ahead of
  // the render that shows it), for replies and reads that land later.
  const statusRef = useRef(state.status);
  const mountedRef = useRef(false);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      flightRef.current = null;
      readingRef.current = null;
      queuedReadRef.current = null;
      if (replyTimerRef.current !== null) {
        clearTimeout(replyTimerRef.current.timer);
        replyTimerRef.current = null;
      }
      pressRef.current?.focus.release();
      pressRef.current = null;
    };
  }, []);
  /** The lock that holds the commands, or 0. */
  const lockedToken = (): number => flightRef.current?.lock ?? 0;
  /**
   * A status read that started under the lock ``lockAtStart`` has completed:
   * the commands open again, to what that read says. When that lock held a
   * command whose outcome was unknown, the read is the first word on what
   * the command did, so the rest of the workstation is told, once: not again
   * after a confirmation that already told it. True when it was told.
   */
  const reopenAfterRead = (lockAtStart: number): boolean => {
    if (lockAtStart === 0 || lockedToken() !== lockAtStart) {
      return false;
    }
    const tell = flightRef.current?.phase === "unknown" && !flightRef.current.told;
    flightRef.current = null;
    dispatch({ type: "commands-reopened" });
    if (tell) {
      onStatusMutatedRef.current?.();
    }
    return tell;
  };
  /** A status read starts: it supersedes any read still out. */
  const beginRead = (source: ReadSource): { epoch: number; lockAtStart: number } => {
    const epoch = ++epochRef.current;
    const lockAtStart = lockedToken();
    readingRef.current = { epoch, source, lockAtStart };
    return { epoch, lockAtStart };
  };
  /** The read the panel waits for, if it is still the latest to start. */
  const readingNow = (): { epoch: number; source: ReadSource; lockAtStart: number } | null =>
    readingRef.current !== null && readingRef.current.epoch === epochRef.current ? readingRef.current : null;
  /** The read ``epoch`` has ended, or given way to a newer one: a read asked for meanwhile starts now. */
  const endRead = (epoch: number): void => {
    if (readingRef.current?.epoch !== epoch) {
      return;
    }
    readingRef.current = null;
    const queued = queuedReadRef.current;
    if (queued !== null && mountedRef.current) {
      queuedReadRef.current = null;
      void refreshStatusRef.current(queued.source, queued.focusFrom, false, queued.stopped);
    }
  };
  /** Show a status read. Replies that land before the next render see it too. */
  const applyStatus = (next: PaperStatus): void => {
    statusRef.current = next;
    dispatch({ type: "status", status: next });
  };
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
  // The latest request, for a stop's read that starts from an older render.
  const propKeyRef = useRef(propKey);
  const [followed, setFollowed] = useState<{ propKey: string; market: PaperStatusSelect } | null>(null);
  const [stoppedNote, setStoppedNote] = useState<{
    text: string;
    title?: string;
    focusFrom: StopFocus | null;
  } | null>(null);
  useEffect(() => {
    setStoppedNote(null);
  }, [propKey]);
  const statusSelect =
    followed !== null && followed.propKey === propKey ? followed.market : propSelect;
  // The market the panel is asked for now, for replies and reads that land later.
  const statusSelectRef = useRef(statusSelect);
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

  // The market asked for is read as soon as it is asked for. A command's
  // reply that lands meanwhile waits for this read and reads after it.
  useEffect(() => {
    const { epoch, lockAtStart } = beginRead("select");
    client
      .getStatus(statusSelect)
      .then((next) => {
        if (epoch !== epochRef.current) {
          return;
        }
        applyStatus(next);
        reopenAfterRead(lockAtStart);
      })
      .catch(() => {
        if (epoch !== epochRef.current) {
          return;
        }
        // A failed lookup means availability is unknown; never poll
        // automatically and never claim an unarmed state.
        statusRef.current = null;
        dispatch({ type: "unavailable" });
      })
      .finally(() => {
        endRead(epoch);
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
    const { epoch, lockAtStart } = beginRead("select");
    let cancelled = false;
    client
      .getStatus(statusSelect)
      .then((next) => {
        if (cancelled || epoch !== epochRef.current) {
          return;
        }
        applyStatus(next);
        reopenAfterRead(lockAtStart);
      })
      .catch(() => {
        if (cancelled || epoch !== epochRef.current) {
          return;
        }
        // The post-arm read failed: availability is unknown, never an
        // unarmed claim and never a second automatic read.
        statusRef.current = null;
        dispatch({ type: "unavailable" });
      })
      .finally(() => {
        endRead(epoch);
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
  /**
   * The run this panel showed has stopped, by its own Stop or elsewhere (the
   * fleet, the armed records). Show another running strategy when there is
   * one; the start form appears only when nothing is running. The note says
   * what stopped and what it left in its paper wallet, read once the stop is
   * known. "none" means nothing else runs (the note is set); "stale" means a
   * newer read took over and nothing was applied. ``focusFrom`` is what held
   * focus as this panel's own Stop was pressed (null for a stop made
   * elsewhere): the note takes focus only if that still holds it. ``known``
   * is a read for no run in particular that has already landed, read again
   * otherwise; ``next`` is what that read said (null if it failed, and
   * ``failed`` says why). The run it follows is tied to the request the
   * panel had when this began, not to the one it had at the press.
   */
  const followAfterStop = async (
    stopped: PaperStatus | null,
    epoch: number,
    focusFrom: StopFocus | null,
    known?: PaperStatus,
  ): Promise<{ after: "followed" | "none" | "stale"; next: PaperStatus | null; failed: string | null }> => {
    const askedAt = propKeyRef.current;
    const [read, left] = await Promise.all([
      (async (): Promise<{ next: PaperStatus | null; failed: string | null }> => {
        if (known !== undefined) {
          return { next: known, failed: null };
        }
        try {
          return { next: await client.getStatus(undefined), failed: null };
        } catch (reason) {
          // The stop is known; Refresh status reconciles the rest.
          return { next: null, failed: unknownReason(reason) };
        }
      })(),
      leftInPlaceNote(client, stopped),
    ]);
    const { next, failed } = read;
    if (epoch !== epochRef.current) {
      return { after: "stale", next, failed };
    }
    const note = left === null ? `Stopped ${marketLabel(stopped)}.` : `Stopped ${marketLabel(stopped)}. ${left.text}`;
    const exactNote = left?.exact !== undefined ? `Stopped ${marketLabel(stopped)}. ${left.exact}` : undefined;
    if (
      !next ||
      next.armed !== true ||
      !next.venue ||
      !next.pair ||
      (next.venue === stopped?.venue && next.pair === stopped?.pair)
    ) {
      setStoppedNote({ text: note, title: exactNote, focusFrom });
      return { after: "none", next, failed };
    }
    setFollowed({ propKey: askedAt, market: { venue: next.venue, pair: next.pair } });
    applyStatus(next);
    const still = ` Showing ${marketLabel(next)}, still running.`;
    setStoppedNote({
      text: `${note}${still}`,
      title: exactNote !== undefined ? `${exactNote}${still}` : undefined,
      focusFrom,
    });
    return { after: "followed", next, failed: null };
  };

  /**
   * One status read, of the market the panel is asked for now. "manual" is
   * Refresh status, "auto" a refreshKey bump, "reply" the read a command's
   * reply asks for. It never waits for, cancels or depends on a command
   * request. A read that started under a command's lock (see
   * ``CommandLock``), and completes, reopens the commands.
   *
   * While another read is out, an automatic re-read must never swallow the
   * operator's own Refresh: a click that lands during one runs its own read
   * as soon as that one ends, and so do a reply's read (which also waits for
   * the read of a market just asked for) and a bump, which may come after a
   * change the read out began too early to see. A second click during a
   * manual read is still skipped, as before, unless a command's outcome went
   * unknown after that read began: the click then gets a read that starts
   * after it. With ``supersede`` the read starts at once and any read still
   * out is set aside. ``focusFrom`` is the panel's own unanswered Stop, if
   * any: when the read finds that run stopped, the note may take focus as
   * after Stop itself.
   *
   * ``stopped`` is the run a confirmed Stop was sent for, when its reply was
   * not news. While the panel still shows that run, or is asked for no run
   * in particular, the read is the one after a Stop: the stopped note, and
   * the run still going, if any. Otherwise, or once that run's market reads
   * armed again (it was started again since), it is a plain read of the
   * market asked for now, with nothing said about the stop.
   *
   * A read for no run in particular may show another run (or none) while
   * this panel's own Stop is unanswered: the Stop's own market is read too,
   * and the note says it stopped only once that market no longer reads
   * armed. While it does, its unknown outcome is said as it was. A read that
   * finds that Stop's run stopped tells the rest of the workstation, once.
   */
  const refreshStatus = async (
    source: "manual" | "auto" | "reply" = "manual",
    focusFrom: StopFocus | null = null,
    supersede = false,
    stopped: PaperStatus | null = null,
  ): Promise<void> => {
    if (!mountedRef.current) {
      return;
    }
    const reading = readingNow();
    // Refresh status and a bump read a market just asked for again at once,
    // as before; a reply's read waits for that read.
    if (reading !== null && !supersede && (source === "reply" || reading.source !== "select")) {
      const locked = lockedToken();
      if (
        source === "reply" ||
        source === "auto" ||
        reading.source === "auto" ||
        (locked !== 0 && reading.lockAtStart !== locked)
      ) {
        queueRead({ source, focusFrom, stopped });
      }
      return;
    }
    if (source === "manual") {
      setStoppedNote(null);
    }
    // The run shown, the market asked for, and this panel's own Stop still
    // unanswered (if any), when this read starts.
    const shown = statusRef.current;
    const select = statusSelectRef.current;
    const ownStop = unansweredStop();
    const { epoch, lockAtStart } = beginRead(source);
    const readFailed = (why: string): void => {
      dispatch({
        type: "read-failed",
        reason: why,
        message: `Status refresh failed: ${why}. The last confirmed state is shown; refresh to reconcile.`,
      });
    };
    try {
      // A confirmed Stop's run, while the panel still shows it or is asked
      // for no run in particular: this read is the one after a Stop.
      const stopHere =
        stopped !== null &&
        (select === undefined || (asksFor(select, stopped) && marketIdentity(shown) === marketIdentity(stopped)))
          ? stopped
          : null;
      // Its market may have started again since the Stop took effect: that
      // market is read first, and while it reads armed nothing is said about
      // the stop and this is a plain read (below).
      let startedAgain = false;
      if (stopHere !== null) {
        try {
          const again = await client.getStatus({ venue: stopHere.venue ?? "", pair: stopHere.pair ?? "" });
          startedAgain = again.armed === true && again.venue === stopHere.venue && again.pair === stopHere.pair;
        } catch {
          // Not known: the confirmation stands.
        }
        if (epoch !== epochRef.current) {
          return;
        }
      }
      if (stopHere !== null && !startedAgain) {
        const follow = await followAfterStop(stopHere, epoch, focusFrom);
        if (follow.after === "stale") {
          return;
        }
        if (follow.next === null) {
          // The Stop is confirmed, and the note says so; the read after it
          // failed. The run it stopped is not shown as still going.
          if (marketIdentity(shown) === marketIdentity(stopHere)) {
            applyStatus({ schema_version: "1", armed: false });
          }
          readFailed(follow.failed ?? "Krellbot didn't answer");
          return;
        }
        if (follow.after === "none") {
          applyStatus(follow.next);
        }
        reopenAfterRead(lockAtStart);
        return;
      }
      const next = await client.getStatus(select);
      if (epoch !== epochRef.current) {
        return;
      }
      // This panel's own Stop, while still unanswered: its reply did not
      // land, and nothing else was pressed, since this read began.
      const stillOwn = (): RunControlPress | null => (ownStop !== null && unansweredStop() === ownStop ? ownStop : null);
      const pending = stillOwn();
      // What the read says stopped since the press or since it was shown,
      // and whether that was this panel's own Stop.
      let stop: { run: PaperStatus; own: boolean; known?: PaperStatus } | null = null;
      let stillUnknown: RunControlPress | null = null;
      if (pending !== null && select === undefined && marketIdentity(next) !== marketIdentity(pending.run)) {
        // The first run still going is another one, or none: the Stop's own
        // run may have stopped, or only come later in the list.
        let mine: PaperStatus | null = null;
        if (next.armed === true) {
          try {
            mine = await client.getStatus({ venue: pending.run.venue ?? "", pair: pending.run.pair ?? "" });
          } catch {
            mine = null;
          }
          if (epoch !== epochRef.current) {
            return;
          }
        }
        if (stillOwn() === null) {
          // Answered meanwhile: its own reply says what became of it.
        } else if (next.armed !== true || (mine !== null && mine.armed !== true)) {
          stop = { run: pending.run, own: true, known: next };
        } else {
          stillUnknown = pending;
        }
      } else if (shown !== null && stoppedSinceShown(shown, next, select)) {
        // Stopped from the fleet or the armed records, or by this panel's
        // own Stop: follow another running strategy, as after Stop itself.
        stop = { run: shown, own: pending !== null && marketIdentity(shown) === marketIdentity(pending.run) };
      }
      if (stop !== null) {
        const follow = await followAfterStop(stop.run, epoch, focusFrom, stop.known);
        if (follow.after === "stale") {
          return;
        }
        const told = reopenAfterRead(lockAtStart);
        const own = stop.own ? stillOwn() : null;
        if (own !== null) {
          // The Stop's outcome is known now: a later read does not say it again.
          own.settled = true;
          if (!told) {
            onStatusMutatedRef.current?.();
          }
        }
        if (follow.after === "followed") {
          return;
        }
      }
      applyStatus(next);
      reopenAfterRead(lockAtStart);
      if (stillUnknown !== null && stillUnknown.why !== null && stillOwn() === stillUnknown) {
        // Its own run still reads armed: its outcome is still unknown.
        dispatch({
          type: "stop-still-unknown",
          about: marketIdentity(stillUnknown.run),
          run: marketLabel(stillUnknown.run),
          why: stillUnknown.why,
        });
      }
    } catch (reason) {
      if (epoch !== epochRef.current) {
        return;
      }
      // A read failure must be surfaced, never swallowed: the panel keeps
      // its last confirmed state and stays explicitly refreshable. Commands
      // waiting for a fresh read stay unavailable.
      readFailed(unknownReason(reason));
    } finally {
      endRead(epoch);
    }
  };
  /** One read runs next: Refresh status over a reply's read over a bump's, keeping what each carries. */
  const queueRead = (asked: QueuedRead): void => {
    const queued = queuedReadRef.current;
    const rank = { auto: 0, reply: 1, manual: 2 } as const;
    queuedReadRef.current =
      queued === null
        ? asked
        : {
            source: rank[queued.source] >= rank[asked.source] ? queued.source : asked.source,
            focusFrom: asked.focusFrom ?? queued.focusFrom,
            stopped: asked.stopped ?? queued.stopped,
          };
  };
  const refreshStatusRef = useRef(refreshStatus);
  // The latest render's view, for replies and queued reads that land later.
  useLayoutEffect(() => {
    refreshStatusRef.current = refreshStatus;
    statusRef.current = state.status;
    statusSelectRef.current = statusSelect;
    onStatusMutatedRef.current = onStatusMutated;
    propKeyRef.current = propKey;
  });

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
  // a command waits for its reply the bump is skipped: that work ends with
  // its own status read, which starts after the bump, then position read.
  // While a read is out (a reply's own included), that read may have begun
  // before the change the bump is for, so the bump's read runs once it ends.
  // A command whose outcome went unknown is no longer in flight: a bump then
  // reads, and may reopen the commands.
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
    if (armPendingRef.current || (commandInFlightRef.current && readingNow() === null)) {
      return;
    }
    setRunRereads((count) => count + 1);
    void refreshStatus("auto");
  }, [refreshKey]);

  /**
   * The panel's own Stop, pressed and not yet answered, nor found done by a
   * read since: a read may find its run stopped.
   */
  const unansweredStop = (): RunControlPress | null => {
    const press = pressRef.current;
    return press !== null && press.command === "disarm" && !press.settled ? press : null;
  };
  const unansweredStopFocus = (): StopFocus | null => unansweredStop()?.focus ?? null;

  /** The press ``gen`` is answered: stop watching what the person does with focus. */
  const releasePress = (gen: number): void => {
    if (pressRef.current?.gen === gen) {
      pressRef.current.focus.release();
      pressRef.current = null;
    }
  };

  /**
   * The press ``gen``'s outcome landed. Once it is on the page (the next
   * render), if the press still holds focus (the pressed control, or the
   * page because that control was disabled), focus goes to Refresh status,
   * the next thing to do; the outcome itself is announced once, by its own
   * alert. Focus the person moved stays put.
   */
  const landingRef = useRef<StopFocus | null>(null);
  const runControlsRef = useRef<HTMLDivElement>(null);
  const landPressFocus = (gen: number): void => {
    if (pressRef.current?.gen === gen) {
      landingRef.current = pressRef.current.focus;
    }
  };
  useLayoutEffect(() => {
    const press = landingRef.current;
    landingRef.current = null;
    const refresh = refreshButtonRef.current;
    if (press === null || refresh === null || !refresh.isConnected || !stopStillHoldsFocus(press, document)) {
      return;
    }
    if (document.activeElement !== refresh) {
      press.handOff(refresh);
    }
    if (press.scrolled()) {
      // The person scrolled away meanwhile: the page stays where they put it.
      return;
    }
    // What was said sits between the pressed control and Refresh status:
    // bring both into view, the least distance, the outcome first.
    bringIntoView(refresh);
    bringIntoView(
      runControlsRef.current?.querySelector<HTMLElement>(
        '[data-testid="paper-status-unknown"], [data-testid="paper-status-error"], [data-testid="paper-status-confirmed-late"]',
      ) ?? null,
    );
  });

  /**
   * Chromium moves focus to the page when the focused control is disabled.
   * When that happens to a run control just pressed, focus stays with the
   * press, on Refresh status, which a pending command never disables.
   */
  const keepPressFocus = (event: FocusEvent<HTMLDivElement>): void => {
    const left = event.target;
    const press = pressRef.current;
    if (event.relatedTarget !== null || press === null || !(left instanceof HTMLButtonElement) || !left.disabled) {
      return;
    }
    queueMicrotask(() => {
      const refresh = refreshButtonRef.current;
      if (
        pressRef.current === press &&
        refresh !== null &&
        refresh.isConnected &&
        stopStillHoldsFocus(press.focus, document)
      ) {
        press.focus.handOff(refresh);
        if (!press.focus.scrolled()) {
          bringIntoView(refresh);
        }
      }
    });
  };

  const stopReplyTimer = (gen: number): void => {
    if (replyTimerRef.current !== null && replyTimerRef.current.gen === gen) {
      clearTimeout(replyTimerRef.current.timer);
      replyTimerRef.current = null;
    }
  };

  /**
   * No reply within the bound, or no reply at all (the request failed): the
   * outcome is unknown. Said once; a lost reply after the bound has nothing
   * new to say. The commands stay unavailable until a fresh read. ``current``
   * is the run the command was sent for.
   */
  const commandUnknown = (gen: number, command: CommandName, current: PaperStatus, why: string): void => {
    const flight = flightRef.current;
    if (!mountedRef.current || flight?.gen !== gen || flight.phase !== "pending") {
      return;
    }
    flightRef.current = { ...flight, phase: "unknown", lock: ++lockCountRef.current };
    commandInFlightRef.current = false;
    if (pressRef.current?.gen === gen) {
      pressRef.current.why = why;
    }
    if (command === "close") {
      // The pair typed for that close is not kept for another try: Close
      // position is offered again only once it is typed again.
      setCloseConfirmValue("");
    }
    dispatch({ type: "command-unknown", command, about: marketIdentity(current), run: marketLabel(current), why });
    landPressFocus(gen);
  };

  /**
   * The press ``gen`` is answered, and the commands now wait for a status
   * read that starts after the answer: one that started before cannot say
   * what the command did.
   */
  const holdForRead = (gen: number, command: CommandName, current: PaperStatus): void => {
    const flight = flightRef.current;
    if (flight?.gen !== gen) {
      return;
    }
    flightRef.current = { ...flight, phase: "held", lock: ++lockCountRef.current };
    commandInFlightRef.current = false;
    dispatch({ type: "command-held", command, about: marketIdentity(current), run: marketLabel(current) });
  };

  /**
   * A late answer is shown. A read still out began before it and could undo
   * it, so it is set aside, and the commands wait for the read that starts
   * now.
   */
  const settleLateAnswer = async (gen: number, command: CommandName, current: PaperStatus): Promise<void> => {
    holdForRead(gen, command, current);
    await refreshStatusRef.current("reply", null, true);
  };

  /**
   * The reply to press ``gen``. It is news only while its command is still
   * the one the panel waits on, and the panel still shows the run it was
   * sent for, and is asked for that run's market or for no run in
   * particular. In time, news settles the command as before. After the
   * outcome was shown as unknown, news shows the confirmed result or the
   * refusal, then reads status, and only that read offers the commands
   * again. Any other reply only reads status again, of the market the panel
   * is asked for now and after its own read: never a stale message or
   * state, never the old market. A confirmation still tells the rest of the
   * workstation, and a confirmed Stop's read, while the panel shows its run
   * or no run in particular is asked for, is the one after a Stop: the
   * stopped note, and the run still going. A command still waiting when
   * such a reply lands is offered again only after that read.
   */
  const commandAnswered = async (
    gen: number,
    command: CommandName,
    current: PaperStatus,
    result: PaperCommandResult,
    onConfirmed: () => { status: PaperStatus | null; sentence?: EntriesSentence },
    afterConfirmed: ((focusFrom: StopFocus | null) => Promise<unknown>) | undefined,
  ): Promise<void> => {
    if (!mountedRef.current) {
      return;
    }
    const flight = flightRef.current?.gen === gen ? flightRef.current : null;
    const pressed = pressRef.current?.gen === gen ? pressRef.current : null;
    if (pressed !== null) {
      // Answered: a read from now on does not wait on it.
      pressed.settled = true;
    }
    const press = pressed?.focus ?? null;
    const about = marketIdentity(current);
    // Since the press, the panel may have been asked for another market (the
    // fleet's Open detail, a link, Back), or a read may show another run
    // (this one stopped elsewhere, or the panel followed another): the reply
    // is not news there. Asked for the same market again, it still is.
    const asked = statusSelectRef.current;
    const news =
      flight !== null &&
      flight.phase !== "held" &&
      (asked === undefined || asksFor(asked, current)) &&
      marketIdentity(statusRef.current) === about;
    if (!news) {
      if (flight?.phase === "pending") {
        holdForRead(gen, command, current);
      }
      if (command === "close" && flight !== null) {
        // The pair typed for that close is not kept for another try.
        setCloseConfirmValue("");
      }
      const confirmed = isConfirmedOk(result);
      if (confirmed) {
        // The Armed fleet table and the armed records read again, as after
        // any confirmed command; the read that offers the commands again
        // then has nothing more to tell.
        if (flightRef.current?.gen === gen) {
          flightRef.current = { ...flightRef.current, told: true };
        }
        onStatusMutatedRef.current?.();
      }
      try {
        await refreshStatusRef.current(
          "reply",
          command === "disarm" ? press : null,
          false,
          command === "disarm" && confirmed ? current : null,
        );
      } finally {
        releasePress(gen);
      }
      return;
    }
    const late = flight.phase === "unknown";
    if (!late) {
      flightRef.current = null;
    }
    if (!isConfirmedOk(result)) {
      // Refused, or the response was malformed/ambiguous: keep the
      // confirmed state and surface the backend's own refusal message.
      dispatch({ type: "command-refused", command, about, message: refusalMessage(command, result) });
      landPressFocus(gen);
      releasePress(gen);
      if (late) {
        await settleLateAnswer(gen, command, current);
        return;
      }
      try {
        if (command === "close" && result?.effect === "changed") {
          // The stop was cancelled and new buys held even though nothing
          // sold (or the outcome is not known yet): read the server state
          // once so the panel does not keep showing the stop and position.
          const { epoch } = beginRead("reply");
          try {
            const next = await client.getStatus(statusSelectRef.current);
            if (epoch === epochRef.current) {
              applyStatus(next);
            }
          } catch {
            // The refusal message stays; the panel remains refreshable.
          } finally {
            endRead(epoch);
          }
        }
      } finally {
        commandInFlightRef.current = false;
      }
      return;
    }
    const applied = onConfirmed();
    dispatch({
      type: "command-ok",
      command,
      about,
      late,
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
    if (afterConfirmed !== undefined) {
      // Stop: the run is gone, so nothing waits for a read to reopen it.
      if (late) {
        flightRef.current = null;
        dispatch({ type: "commands-reopened" });
      }
      commandInFlightRef.current = false;
      try {
        await afterConfirmed(press);
      } finally {
        // The stop is answered: what the person did with focus meanwhile is known.
        releasePress(gen);
      }
      return;
    }
    landPressFocus(gen);
    releasePress(gen);
    if (late) {
      // The confirmed result is shown; a fresh read reopens the commands.
      await settleLateAnswer(gen, command, current);
      return;
    }
    // Reconcile the sentence with the server after a confirmed command:
    // a single follow-up read, not polling.
    const { epoch } = beginRead("reply");
    try {
      const next = await client.getStatus(statusSelectRef.current);
      if (epoch === epochRef.current) {
        applyStatus(next);
      }
    } catch (reason) {
      // The sentence already reflects the backend-confirmed command;
      // only the reconciliation read failed, so say so truthfully.
      if (epoch === epochRef.current) {
        const why = unknownReason(reason);
        dispatch({
          type: "read-failed",
          command,
          reason: why,
          message: `Status refresh failed: ${why}. The command was confirmed; refresh to reconcile.`,
        });
      }
    } finally {
      endRead(epoch);
      commandInFlightRef.current = false;
    }
  };

  /**
   * Send one command, exactly once per press. Nothing here sends it again or
   * aborts it. If no reply has come within PAPER_COMMAND_REPLY_BOUND_MS, the
   * outcome is shown as unknown while the request is left to finish; its
   * reply, if it comes, is handled by ``commandAnswered``.
   */
  const runCommand = (
    command: CommandName,
    action: () => Promise<PaperCommandResult>,
    onConfirmed: () => { status: PaperStatus | null; sentence?: EntriesSentence },
    afterConfirmed?: (focusFrom: StopFocus | null) => Promise<unknown>,
  ): Promise<void> => {
    // Pending, or held until a fresh read: no second command.
    if (commandInFlightRef.current || flightRef.current !== null) {
      return Promise.resolve();
    }
    const current = state.status;
    if (!current?.armed || !current.venue || !current.pair) {
      return Promise.resolve();
    }
    commandInFlightRef.current = true;
    const gen = ++commandGenRef.current;
    flightRef.current = { gen, command, phase: "pending", lock: 0, told: false };
    // Read before anything moves focus: the press holds the control pressed.
    pressRef.current?.focus.release();
    pressRef.current = isRunControl(command)
      ? { gen, command, run: current, focus: watchStopFocus(document), settled: false, why: null }
      : null;
    setStoppedNote(null);
    dispatch({ type: "command-start", command, about: marketIdentity(current) });
    let reply: Promise<PaperCommandResult>;
    try {
      reply = action();
    } catch (reason) {
      reply = Promise.reject(reason);
    }
    replyTimerRef.current = {
      gen,
      timer: setTimeout(() => {
        replyTimerRef.current = null;
        commandUnknown(gen, command, current, NO_REPLY_REASON);
      }, PAPER_COMMAND_REPLY_BOUND_MS),
    };
    return reply.then(
      (result) => {
        stopReplyTimer(gen);
        return commandAnswered(gen, command, current, result, onConfirmed, afterConfirmed);
      },
      (reason: unknown) => {
        // The request failed: the outcome is unknown. No optimistic state,
        // no automatic retry; a fresh status read reconciles.
        stopReplyTimer(gen);
        commandUnknown(gen, command, current, unknownReason(reason));
      },
    );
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

  const handleDisarm = (): Promise<void> => {
    const current = state.status;
    return runCommand(
      "disarm",
      () => client.disarm(current?.venue ?? "", current?.pair ?? ""),
      () => ({
        // The backend confirmed the disarm of this market.
        status: { schema_version: "1", armed: false },
        sentence: "Entries active" as EntriesSentence,
      }),
      // The stop is known: what it left, and the run still going, if any.
      // That read sets aside any read still out, which began before the stop.
      async (focusFrom) => {
        const { epoch } = beginRead("reply");
        try {
          await followAfterStop(current, epoch, focusFrom);
        } finally {
          endRead(epoch);
        }
      },
    );
  };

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
  const closeConfirmId = useId();
  const closeDisclosureId = useId();
  const closeConfirmed =
    typeof state.status?.pair === "string" &&
    state.status.pair !== "" &&
    closeConfirmValue === state.status.pair;

  const handleClose = (): Promise<void> => {
    const current = state.status;
    const confirmation = closeConfirmValue;
    return runCommand(
      "close",
      () => postClosePosition(current?.venue ?? "", current?.pair ?? "", confirmation),
      () => {
        setCloseConfirmValue("");
        // A close holds new buys; the follow-up status read reconciles it.
        return { status: current, sentence: "Entries paused" as EntriesSentence };
      },
    );
  };

  const paperControls =
    state.status?.armed === true &&
    state.status.venue &&
    state.status.pair &&
    state.status.mode === "paper";
  // The strategy this status shows, so its charts are its own.
  const chartMarket =
    state.status?.venue && state.status.pair
      ? { venue: state.status.venue, pair: state.status.pair }
      : undefined;

  const busy = state.pending !== null;
  const shownIdentity = marketIdentity(state.status);
  // A pending command's busy label ("Pausing…") shows only on the run it was
  // sent for; another run shown meanwhile keeps its own labels.
  const pendingHere = busy && state.pendingAbout === shownIdentity ? state.pending : null;
  // A command waits for its reply, or the commands wait for a fresh read
  // (its outcome is unknown, or its reply was not shown here or came late):
  // the commands sent from here (Pause, Resume, Stop, Apply new stop, Close
  // position) are not offered meanwhile. Refresh status always is.
  const commandsUnavailable = busy || state.lock !== null;
  // One message at a time: a command's unknown outcome (with a failed read
  // since, if any), else a failed read.
  const lockSaid = state.lock !== null ? lockMessage(state.lock, shownIdentity) : null;
  // The commands wait only for a read after a reply, with nothing else said:
  // say that the read is in progress.
  const readingSaid =
    state.lock !== null && lockSaid === null && state.unknownOutcome === null
      ? readingMessage(state.lock, shownIdentity)
      : null;
  const readingNote =
    readingSaid !== null ? (
      <p className="kbot-paper-status__empty" role="status" data-testid="paper-status-reading">
        {readingSaid}
      </p>
    ) : null;
  const readingBesideControls = isRunControl(state.lock?.command ?? null);
  const unknownText = lockSaid ?? state.unknownOutcome;
  const unknownAbout = lockSaid !== null ? (state.lock?.command ?? null) : state.unknownFor;
  const unknownAlert =
    unknownText !== null ? (
      <p
        className="kbot-paper-status__unknown"
        role="alert"
        data-testid="paper-status-unknown"
      >
        {unknownText}
      </p>
    ) : null;
  const refusalAlert =
    state.errorMessage !== null ? (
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
    ) : null;
  const confirmedLateNote =
    state.confirmedLate !== null ? (
      <p
        className="kbot-paper-status__confirmed-late"
        role="status"
        data-testid="paper-status-confirmed-late"
      >
        {state.confirmedLate.text}
      </p>
    ) : null;
  // Pause, Resume and Stop say what became of them right under their
  // buttons, where the person who pressed one is looking. Other commands
  // and plain status reads keep the panel's own place, further down.
  const unknownBesideControls = isRunControl(unknownAbout);
  const refusalBesideControls = isRunControl(state.refusalFor);
  const lateBesideControls = isRunControl(state.confirmedLate?.command ?? null);

  const nextActionLabel = paperControls
    ? "Next: pause new buys, resume, or stop"
    : state.status === null
      ? "Next: waiting for paper status"
      : state.unavailable
        ? "Next: retry paper status"
        : state.status?.armed
          ? "Next: controls unavailable"
          : "Next: start your paper run";

  return (
    <section
      className="kbot-paper-status"
      role="region"
      aria-label="Paper controls"
      data-testid="paper-status-panel"
      data-pending={state.pending ?? ""}
    >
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
      {stoppedNote !== null ? (
        <StoppedNote text={stoppedNote.text} title={stoppedNote.title} focusFrom={stoppedNote.focusFrom} />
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
        {paperControls ? (
          <>
            {client.getHealth ? <PaperHealthDetails health={health} /> : null}
            <p
              className="kbot-paper-status__entries"
              data-testid="paper-status-entries"
            >
              {entriesStatusText(state.sentence === "Entries paused", lossLimitHold)}
            </p>
            <p
              className="kbot-paper-status__pack"
              data-testid="paper-status-pack"
            >
              {state.status?.pack_id} on {state.status?.venue}{" "}
              {state.status?.pair}
            </p>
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
            {/* M30.5: the next entry's size, beside (never inside) the Owned
                position sentence, from `GET /api/v1/paper/size-preview`. */}
            <SizePreviewNote read={sizePreview} testId="paper-size-preview" />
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
            {/* M41: the run's controls are one "Control the run" group, Stop
                in the destructive style, with what Pause and Stop do inside
                it. The panel's own tools (Export, Refresh status) sit apart,
                under a hairline. Labels, requests and disclosures are as
                before; only their placement changes. What became of a
                press is said right under the buttons. */}
            <div className="kbot-paper-status__actions kbot-paper-status__run-actions">
              <div
                ref={runControlsRef}
                className="kbot-paper-status__control"
                role="group"
                aria-labelledby={runControlsTitleId}
                data-testid="paper-run-controls"
                onBlur={keepPressFocus}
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
                    disabled={commandsUnavailable}
                    aria-describedby={runControlsDisclosureId}
                    onClick={() => {
                      void handlePause();
                    }}
                  >
                    {pendingHere === "pause"
                      ? "Pausing…"
                      : "Pause new buys (doesn't sell)"}
                  </button>
                  <button
                    type="button"
                    className="kbot-paper-status__action"
                    disabled={commandsUnavailable}
                    onClick={() => {
                      void handleResume();
                    }}
                  >
                    {pendingHere === "resume" ? "Resuming…" : "Resume new buys"}
                  </button>
                  <button
                    type="button"
                    className="kbot-paper-status__action kbot-paper-status__action--danger"
                    disabled={commandsUnavailable}
                    aria-describedby={runControlsDisclosureId}
                    onClick={() => {
                      void handleDisarm();
                    }}
                  >
                    {pendingHere === "disarm" ? "Stopping…" : "Stop paper run"}
                  </button>
                </div>
                {unknownBesideControls ? unknownAlert : null}
                {readingBesideControls ? readingNote : null}
                {refusalBesideControls ? refusalAlert : null}
                {lateBesideControls ? confirmedLateNote : null}
                <p
                  className="kbot-paper-status__empty"
                  id={runControlsDisclosureId}
                  data-testid="paper-stop-run-disclosure"
                >
                  {PAUSE_NEW_BUYS_DISCLOSURE} {STOP_RUN_DISCLOSURE}
                </p>
              </div>
              <div
                className="kbot-paper-status__tools"
                data-testid="paper-status-tools"
              >
                <PaperStatusCsvExport status={state.status} />
                {/* Never disabled: it reads on its own while a command waits
                    for its reply, and its read is what reopens the commands
                    after an unknown outcome. */}
                <button
                  ref={refreshButtonRef}
                  type="button"
                  className="kbot-paper-status__action"
                  onClick={() => {
                    void refreshStatus("manual", unansweredStopFocus());
                  }}
                >
                  Refresh status
                </button>
              </div>
            </div>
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
                disabled={commandsUnavailable || !raiseStopValid}
                onClick={() => {
                  void handleRaiseStop();
                }}
              >
                {pendingHere === "raise_stop"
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
                  className="kbot-paper-status__input"
                  data-testid="paper-close-position-confirm"
                  type="text"
                  autoComplete="off"
                  spellCheck={false}
                  value={closeConfirmValue}
                  onChange={(event) => {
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
                disabled={commandsUnavailable || !closeConfirmed}
                onClick={() => {
                  void handleClose();
                }}
              >
                {pendingHere === "close" ? "Closing…" : "Close position"}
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
                {state.closeEcho}
              </p>
            ) : null}
            {lateBesideControls ? null : confirmedLateNote}
            {unknownBesideControls ? null : unknownAlert}
            {readingBesideControls ? null : readingNote}
            {refusalBesideControls ? null : refusalAlert}
            <DisclosureSection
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
                onArmConfirmed={handleArmConfirmed}
                onPendingChange={handleArmPending}
                preferredRevisionId={preferredRevisionId}
                revisionReader={armRevisionReader}
                capitalReader={armCapitalReader}
                onReplaceNotStarted={handleReplaceNotStarted}
              />
            </DisclosureSection>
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
              onArmConfirmed={handleArmConfirmed}
              onPendingChange={handleArmPending}
              preferredRevisionId={preferredRevisionId}
              revisionReader={armRevisionReader}
              capitalReader={armCapitalReader}
              onReplaceNotStarted={handleReplaceNotStarted}
            />
            <DisclosureSection
              title="Paper chart"
              summary="Empty until a paper run records fills — never fabricated"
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
        )}
        </div>
        {/* Rehearsal stays collapsed behind Advanced even after arming so
            arming a paper run never opens a caution-badged fixture walkthrough. */}
        <DisclosureSection
          title="Synthetic paper rehearsal"
          summary="Fixture walkthrough — not market data"
          badge="Advanced"
          badgeTone="advanced"
          defaultOpen={false}
          storageKey="krellbot.disclosure.paper.rehearsal"
          data-testid="paper-rehearsal-disclosure"
        >
          <RehearsalPanel client={rehearsalClient} />
        </DisclosureSection>
        <DisclosureSection
          title="TradingView alert"
          summary="Validate an alert without placing an order"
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
