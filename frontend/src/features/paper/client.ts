import { getCsrf, recoverPaperStatusSession } from "../../session";
import { createLibraryClient, type OwnedRevisionBytes } from "../strategies/libraryClient";
import type { RehearsalClient } from "./rehearsalClient";
import type { PaperHealth } from "./paperHealth";
import { createRehearsalHttpClient } from "./rehearsalClient";
import { adaptLeftInPlaceRuns, type PaperLeftInPlaceRun } from "./leftInPlace";

export type PaperStatus = {
  schema_version: string;
  armed: boolean;
  venue?: string;
  pair?: string;
  entries_paused?: boolean;
  mode?: string;
  pack_id?: string;
  /** How many packs are armed; status projects one of them. */
  armed_count?: number;
  /**
   * The paper arm's number, from the `X-Krellbot-Paper-Arm` response header:
   * it keeps the Close receipt with its arm, and Close sends it back so the
   * backend never closes another run than the one shown.
   */
  paperArmId?: string;
  /** The arm owns receipts. The command reference also binds the current hold. */
  live_arm_ref?: string;
  live_run_ref?: string;
  live_operator_held?: boolean;
};

export type PaperCommandResult = {
  schema_version?: string;
  code?: string;
  ok?: boolean;
  message?: string;
  effect?: string;
  revision_before?: string | null;
  revision_after?: string | null;
};

export type PaperExportResult = {
  filename: string | null;
  bytes: string;
};

export class PaperCommandRefusalError extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.name = "PaperCommandRefusalError";
    this.code = code;
  }
}

/**
 * The payload the ``paper.arm`` handler reads: ``revision_id`` addressing a
 * saved draft, the venue, ``mode: "paper"`` and ``paper_balance`` as a
 * decimal string (the backend parses it with ``Decimal``).
 */
export type PaperArmInput = {
  revision_id: string;
  venue: string;
  mode: "paper";
  paper_balance: string;
};

export type PaperArmDraftSummary = {
  revision_id: string;
  strategy_id: string;
  state: string;
  runnable: boolean;
  label: string;
  pair: string;
  markets?: Array<{ venue: string; pair: string }>;
  timeframe?: string;
};

export type PaperPnlPoint = {
  ts_ms: number;
  value: string;
};

export type PaperPositionPoint = {
  ts_ms: number;
  qty: string;
};

export type PaperMarkPoint = {
  ts_ms: number;
  price: string;
};

/**
 * Closed-shape chart body from ``GET /api/v1/paper/chart``.
 * Series quote journal ticks and paper-state fills; empty when
 * evidence is missing.
 */
export type PaperChart = {
  schema_version: string;
  armed: boolean;
  venue?: string;
  pair?: string;
  mode?: string;
  pack_id?: string;
  starting_cash?: string;
  pnl: PaperPnlPoint[];
  position: PaperPositionPoint[];
  marks: PaperMarkPoint[];
};

/** Reads one armed strategy's chart; without a market, the first armed one's. */
export type PaperChartClient = {
  getChart(select?: PaperStatusSelect): Promise<PaperChart>;
};

export type PaperStatusSelect = {
  venue: string;
  pair: string;
};

/**
 * The configured limits served by ``GET /api/v1/paper/details`` for one
 * paper-mode armed record. ``risk_cap_pct`` is a percent, not a currency
 * amount; ``resting_stop`` is the durable stop on this pair. Each value is
 * the server's Decimal string, or ``null`` when the server (or this adapter)
 * could not read a finite decimal — never a repaired or guessed number.
 * The projection fields exist only when the backend reports ``armed: true``.
 */
export type PaperDetails = {
  schema_version: string;
  armed: boolean;
  venue?: string;
  pair?: string;
  pack_id?: string;
  starting_cash?: string | null;
  risk_cap_pct?: string | null;
  resting_stop?: string | null;
};

/** Reads one armed record's configured limits, selected by venue and pair. */
export type PaperDetailsClient = {
  getDetails(select?: PaperStatusSelect): Promise<PaperDetails>;
};

/**
 * One armed record's daily loss limit and the entry gate as of its last
 * tick, from ``GET /api/v1/paper/daily-loss-limit``. ``code`` is
 * ``daily_loss_limit`` or ``loss_limit_unavailable`` (with ``reason``)
 * while new buys are held, otherwise null. Values are the server's decimal
 * strings, quoted; the projection fields exist only when ``armed`` is true.
 */
export type PaperDailyLossLimit = {
  schema_version: string;
  armed: boolean;
  venue?: string;
  pair?: string;
  mode?: string;
  daily_loss_limit_pct?: string | null;
  limit_amount?: string | null;
  code?: string | null;
  reason?: string | null;
};

/** Reads one armed record's daily loss limit, selected by venue and pair. */
export type PaperDailyLossLimitClient = {
  getDailyLossLimit(select: PaperStatusSelect): Promise<PaperDailyLossLimit>;
};

export type PaperClient = {
  getStatus(select?: PaperStatusSelect): Promise<PaperStatus>;
  getHealth?(select?: PaperStatusSelect): Promise<PaperHealth>;
  getPosition?(select?: PaperStatusSelect): Promise<PaperPosition>;
  getDetails?(select?: PaperStatusSelect): Promise<PaperDetails>;
  getChart?(select?: PaperStatusSelect): Promise<PaperChart>;
  /** Whether the daily loss limit holds new buys; a client without it shows no hold. */
  getDailyLossLimit?(select: PaperStatusSelect): Promise<PaperDailyLossLimit>;
  pauseEntries(venue: string, pair: string): Promise<PaperCommandResult>;
  resumeEntries(venue: string, pair: string): Promise<PaperCommandResult>;
  disarm(venue: string, pair: string): Promise<PaperCommandResult>;
  raiseStop?(
    venue: string,
    pair: string,
    newStop: string,
  ): Promise<PaperCommandResult>;
  exportPaperPack?(venue: string, pair: string): Promise<PaperExportResult>;
  readRunSummary?(revisionId: string): Promise<OwnedRevisionBytes>;
  listOwnedDrafts?(): Promise<PaperArmDraftSummary[]>;
  arm?(input: PaperArmInput): Promise<PaperCommandResult>;
  createRehearsalClient?(): RehearsalClient;
  /** What the stopped runs on one market left in place; a client without it shows none. */
  getLeftInPlace?(select: PaperStatusSelect): Promise<PaperLeftInPlaceRun[]>;
  /** One market's paper P&L ledger (M30.1); a client without it shows no ledger. */
  getPnlLedger?(select: PaperStatusSelect): Promise<PaperPnlLedger>;
  /** M30.5: the next entry's size; a client without it shows no size preview. */
  getSizePreview?(request: PaperSizePreviewRequest): Promise<PaperSizePreview>;
  /** M31.12: how long the armed run has held its position; a client without it shows no age. */
  getPositionAge?(select: PaperStatusSelect): Promise<PaperPositionAge>;
};

export type PaperRunFill = {
  coid: string;
  side: string;
  ts_ms: number;
};

export type PaperRun = {
  venue: string;
  pair: string;
  pack_id: string;
  pack_version?: string;
  first_ts_ms: number;
  last_ts_ms: number;
  /** When a closed run was stopped (M39.37); absent while it runs or when no stop was recorded. */
  ended_ts_ms?: number;
  ticks_total: number;
  last_refusal_code: string | null;
  mode: string;
  status: string;
  summary: string;
  recent_fills: PaperRunFill[];
};

export type PaperHistory = {
  schema_version: string;
  runs: PaperRun[];
};

/** One fill from ``GET /api/v1/paper/fills``. Amounts are the engine's exact
 *  decimal strings, never parsed into numbers; ``null`` when it has none. */
export type PaperRunFillAmounts = {
  coid: string;
  side: string;
  /** ``"stop"`` for a resting stop that fired, ``"market"`` otherwise. */
  kind: string;
  qty: string | null;
  price: string | null;
  /** What the paper wallet charged, in ``fee_asset`` when it is set, else in the quote asset. */
  fee: string | null;
  /** The asset the fee was taken in, when the engine names one: the run's
   *  base or quote (a HollaEx buy pays in BTC). Absent means the quote. */
  fee_asset?: string;
  /** A stop fill's trigger price, when the engine recorded one. */
  trigger: string | null;
  ts_ms: number;
};

/** One paper run's fills with their amounts (paper evidence, not market results). */
export type PaperRunFills = {
  schema_version: string;
  venue: string;
  pair: string;
  base: string;
  quote: string;
  fills: PaperRunFillAmounts[];
};

export type PaperRunsClient = {
  listRuns(): Promise<PaperHistory>;
  /** Side, quantity, price and fee for one run's fills (by venue and pair). */
  listRunFills?(venue: string, pair: string): Promise<PaperRunFills>;
  /** What each stopped paper run left in place; a client without it shows none. */
  listLeftInPlace?(): Promise<PaperLeftInPlaceRun[]>;
};

// ---- M30.3: paper fills export (docs/export-schema.md) ----------------------

/** The paper fills CSV's columns, in file order, as docs/export-schema.md documents them. */
export const PAPER_FILLS_CSV_COLUMNS = [
  "row_type",
  "venue",
  "pair",
  "base_asset",
  "quote_asset",
  "side",
  "kind",
  "qty",
  "price",
  "fee",
  "fee_source",
  "fee_asset",
  "fee_asset_source",
  "ts_ms",
  "time_utc",
  "fill_id",
  "order_coid",
  "pack_id",
  "attribution",
  "mode",
  "amount",
  "note",
] as const;

/** Columns that hold a number: plain, non-negative decimal text, or empty. */
export const PAPER_FILLS_CSV_NUMBER_COLUMNS: ReadonlySet<string> = new Set([
  "qty",
  "price",
  "fee",
  "ts_ms",
  "amount",
]);

/** ``POST /api/v1/paper/fills/export``: the rows of exact strings the CSV is written from. */
export type PaperFillsExport = {
  columns: string[];
  rows: string[][];
  /** How many rows are fills. */
  fills: number;
  /** Fill records the engine couldn't read; they are not in the rows. */
  skippedFills: number;
};

/** M30.3: the paper fills export, its own client beside the Paper runs reads. */
export type PaperFillsExportClient = {
  /** Every paper fill as export rows (``POST /api/v1/paper/fills/export``). */
  exportPaperFills(): Promise<PaperFillsExport>;
};

/** Why the paper fills export failed: the engine's ``code``, or ``http_<status>``, ``network``, ``unexpected_format``. */
export class PaperFillsExportError extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.name = "PaperFillsExportError";
    this.code = code;
  }
}

/** The export's rows, only in the documented shape: anything else is refused, never written. */
export function adaptPaperFillsExport(raw: unknown): PaperFillsExport {
  const body = (typeof raw === "object" && raw !== null ? raw : {}) as Record<string, unknown>;
  const columns = body.columns;
  const documented =
    Array.isArray(columns) &&
    columns.length === PAPER_FILLS_CSV_COLUMNS.length &&
    columns.every((column, index) => column === PAPER_FILLS_CSV_COLUMNS[index]);
  const rows = body.rows;
  const rowsOk =
    Array.isArray(rows) &&
    rows.every(
      (row) =>
        Array.isArray(row) &&
        row.length === PAPER_FILLS_CSV_COLUMNS.length &&
        row.every((cell) => typeof cell === "string"),
    );
  if (body.mode !== "paper" || !documented || !rowsOk) {
    throw new PaperFillsExportError("unexpected_format", "paper fills export: not the documented format");
  }
  const typedRows = (rows as unknown[][]).map((row) => row.map((cell) => cell as string));
  const skipped = body.skipped_fills;
  return {
    columns: [...PAPER_FILLS_CSV_COLUMNS],
    rows: typedRows,
    fills: typedRows.filter((row) => row[0] === "fill").length,
    skippedFills: typeof skipped === "number" && Number.isInteger(skipped) && skipped > 0 ? skipped : 0,
  };
}

/** ``POST /api/v1/paper/fills/export``, with the state-change gate's CSRF header, as the home export posts. */
async function exportPaperFills(): Promise<PaperFillsExport> {
  let response: Response;
  try {
    response = await fetch("/api/v1/paper/fills/export", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "X-Krellbot-CSRF": getCsrf(),
      },
      body: "{}",
    });
  } catch {
    throw new PaperFillsExportError("network", "paper fills export: no answer");
  }
  if (!response.ok) {
    let code = "";
    try {
      const refusal = (await response.json()) as Record<string, unknown>;
      code = typeof refusal.code === "string" ? refusal.code : "";
    } catch {
      code = "";
    }
    throw new PaperFillsExportError(code || `http_${response.status}`, `paper fills export failed: ${response.status}`);
  }
  let raw: unknown;
  try {
    raw = await response.json();
  } catch {
    throw new PaperFillsExportError("unexpected_format", "paper fills export: not JSON");
  }
  return adaptPaperFillsExport(raw);
}

/** One projected event from ``GET /api/v1/paper/ledger``. */
export type ForwardPaperLedgerEvent = {
  ts: number;
  kind: string;
  venue: string;
  pack: string;
  pair: string | null;
  detail: Record<string, unknown>;
};

/** Closed-shape forward paper ledger body (oldest→newest evidence). */
export type ForwardPaperLedger = {
  schema_version: string;
  mode: string;
  order: string;
  presentation: string;
  disclaimer: string;
  events: ForwardPaperLedgerEvent[];
};

export type ForwardPaperLedgerClient = {
  listForwardLedger(): Promise<ForwardPaperLedger>;
};

export type PaperArmedRecord = {
  venue: string;
  pair: string;
  mode: string;
  pack_id: string;
  entries_paused: boolean;
};

export type PaperArmedView = {
  schema_version: string;
  armed: boolean;
  records: PaperArmedRecord[];
};

export type PaperArmedClient = {
  listArmed(): Promise<PaperArmedView>;
  /** Optional: a list-only client shows each row's risk cap as unavailable. */
  getDetails?(select?: PaperStatusSelect): Promise<PaperDetails>;
};

/** One armed fleet row from ``GET /api/v1/paper/fleet``. */
export type FleetArmedDeployment = {
  venue: string;
  pair: string;
  mode: string;
  pack_id: string;
  entries_paused: boolean;
  last_tick_ts_ms: number | null;
  last_tick_result: string;
  last_refusal_code: string | null;
  detail_href: string;
  /**
   * The saved library revision this run uses, by exact bytes; `null` when
   * that can't be verified. Absent when the response doesn't carry it.
   */
  revision_id?: string | null;
};

/** One ``(venue, pair)`` group from the multi-pair fleet API (M16.1). */
export type FleetArmedGroup = {
  venue: string;
  pair: string;
  deployments: FleetArmedDeployment[];
};

export type FleetArmedView = {
  schema_version: string;
  armed: boolean;
  /** Unfiltered armed total; present on M16.1+ wire. */
  armed_count?: number;
  deployments: FleetArmedDeployment[];
  /** Deployments keyed by ``(venue, pair)``; empty when none armed. */
  groups?: FleetArmedGroup[];
};

export type FleetArmedClient = {
  listFleet(select?: { venue?: string; pair?: string }): Promise<FleetArmedView>;
};

/**
 * Candle evidence for one armed feed from ``GET /api/v1/paper/fleet/freshness``,
 * read from the current arm's latest tick. Joined to a fleet row on
 * ``(venue, pack_id, pair)``; ``null`` means no evidence, never "fresh".
 */
export type FleetFeedFreshness = {
  venue: string;
  pack_id: string;
  pair: string;
  /** Open time of the candle the latest tick read. */
  last_bar_ts_ms: number | null;
  /** That candle's age when the tick read it. */
  candle_age_s: number | null;
  /** Older than two timeframes when read; null when it cannot be judged. */
  candle_stale: boolean | null;
};

export type FleetFreshnessView = {
  schema_version: string;
  feeds: FleetFeedFreshness[];
};

export type FleetFreshnessClient = {
  listFleetFreshness(): Promise<FleetFreshnessView>;
};

/** One owned holding from the persisted paper state file. */
export type PaperPositionHolding = {
  symbol: string;
  qty: string;
};

/**
 * The closed-shape owned-position projection served by
 * ``GET /api/v1/paper/position``. ``free_cash`` and ``qty`` are
 * Decimal-as-string values read verbatim from
 * ``<home>/run/paper-<venue>.json``; the projection fields exist only
 * when the backend reports ``armed: true``.
 */
export type PaperPosition = {
  schema_version: string;
  armed: boolean;
  venue?: string;
  pair?: string;
  mode?: string;
  free_cash?: string;
  holdings?: PaperPositionHolding[];
  as_of_run?: string | null;
  /** How many packs are armed; position projects one of them. */
  armed_count?: number;
};

function paperStatusUrl(select?: PaperStatusSelect): string {
  if (select === undefined) {
    return "/api/v1/paper/status";
  }
  const params = new URLSearchParams({
    venue: select.venue,
    pair: select.pair,
  });
  return `/api/v1/paper/status?${params.toString()}`;
}

function paperPositionUrl(select?: PaperStatusSelect): string {
  if (select === undefined) {
    return "/api/v1/paper/position";
  }
  const params = new URLSearchParams({
    venue: select.venue,
    pair: select.pair,
  });
  return `/api/v1/paper/position?${params.toString()}`;
}

function isPaperStatusUrl(url: string): boolean {
  return url === "/api/v1/paper/status" || url.startsWith("/api/v1/paper/status?");
}

async function getJson(url: string): Promise<PaperStatus> {
  const read = () => fetch(url, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  let response = await read();
  // Only this safe status read can recover and retry, once. Commands and
  // other client families deliberately retain their existing no-retry paths.
  if (
    isPaperStatusUrl(url) &&
    response.status === 403 &&
    await recoverPaperStatusSession()
  ) {
    response = await read();
  }
  if (!response.ok) {
    throw new Error(`paper status failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  const status = adaptStatus(raw);
  const arm = response.headers?.get?.("X-Krellbot-Paper-Arm");
  if (status.armed && status.mode === "paper" && arm && /^[1-9][0-9]{0,63}$/.test(arm)) {
    status.paperArmId = arm;
  }
  if (status.armed && status.mode === "live" && raw.schema_version === "1") {
    const liveArm = response.headers?.get?.("X-Krellbot-Live-Arm");
    const ref = response.headers?.get?.("X-Krellbot-Live-Run");
    const held = response.headers?.get?.("X-Krellbot-Live-Operator-Held");
    if (liveArm && /^[0-9a-f]{64}$/.test(liveArm)) status.live_arm_ref = liveArm;
    if (status.live_arm_ref && ref && /^[0-9a-f]{64}$/.test(ref) && (held === "1" || held === "0")) {
      status.live_run_ref = ref;
      status.live_operator_held = held === "1";
    }
  }
  return status;
}

async function postCommand(
  command: string,
  payload: { venue: string; pair: string },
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
      command,
      payload,
    }),
  });
  if (!response.ok) {
    throw new Error(`${command} failed: ${response.status}`);
  }
  return (await response.json()) as PaperCommandResult;
}

/**
 * POST a ``paper.raise_stop``: ``new_stop`` travels as a plain decimal
 * string (e.g. ``1``, ``1.5``, ``0.25``) because the backend parses the
 * payload with ``Decimal``. Below-or-equal stops are refused server-side
 * with ``CODE_INVALID_STOP``; the refusal body is still a
 * ``PaperCommandResult`` and is returned as-is so callers surface the
 * backend's own words. No retry.
 */
async function raiseStop(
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
 * POST a ``paper.arm`` addressed by revision. The handler can refuse with
 * an HTTP 404 (``draft_not_found``) or 403 (``draft_not_runnable``) whose
 * body is still a ``PaperCommandResult``: keep the refusal code/message on
 * a typed error so the panel surfaces the backend's own words instead of
 * a bare status line. No retry.
 */
async function armPaperPack(input: PaperArmInput): Promise<PaperCommandResult> {
  const response = await fetch("/api/v1/commands", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command: "paper.arm",
      payload: {
        revision_id: input.revision_id,
        venue: input.venue,
        mode: "paper",
        paper_balance: input.paper_balance,
      },
    }),
  });
  if (!response.ok) {
    let refusal: Record<string, unknown> = {};
    try {
      refusal = (await response.json()) as Record<string, unknown>;
    } catch {
      refusal = {};
    }
    const code = typeof refusal.code === "string" ? refusal.code : "http_error";
    const message =
      typeof refusal.message === "string"
        ? refusal.message
        : `paper.arm failed: ${response.status}`;
    throw new PaperCommandRefusalError(code, message);
  }
  return (await response.json()) as PaperCommandResult;
}

function adaptDraftSummary(raw: Record<string, unknown>): PaperArmDraftSummary {
  return {
    revision_id: str(raw.revision_id),
    strategy_id: str(raw.strategy_id),
    state: str(raw.state, "draft"),
    runnable: raw.runnable === true,
    label: str(raw.label),
    pair: str(raw.pair),
    timeframe: str(raw.timeframe),
    markets: Array.isArray(raw.markets)
      ? raw.markets.filter((market): market is {venue: string; pair: string} =>
          market !== null && typeof market === "object" &&
          typeof market.venue === "string" && typeof market.pair === "string")
      : undefined,
  };
}

async function listOwnedDrafts(): Promise<PaperArmDraftSummary[]> {
  const response = await fetch("/api/v1/strategies/drafts", {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`drafts list failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  const rows = Array.isArray(raw.drafts) ? raw.drafts : [];
  return rows.map((row) =>
    adaptDraftSummary((row ?? {}) as Record<string, unknown>),
  );
}

const EXPORT_NETWORK_FAILURE = "network_failure";

function decodePackBytes(b64: string): string {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new TextDecoder().decode(bytes);
}

async function exportPaperPack(
  venue: string,
  pair: string,
): Promise<PaperExportResult> {
  let response: Response;
  try {
    response = await fetch("/api/v1/commands", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "X-Krellbot-CSRF": getCsrf(),
      },
      body: JSON.stringify({
        schema_version: "1",
        command: "paper.export",
        payload: { venue, pair },
      }),
    });
  } catch {
    // No retry: a single transport failure is surfaced as-is.
    throw new PaperCommandRefusalError(
      EXPORT_NETWORK_FAILURE,
      "paper.export request failed",
    );
  }
  if (!response.ok) {
    throw new PaperCommandRefusalError(
      EXPORT_NETWORK_FAILURE,
      `paper.export failed: ${response.status}`,
    );
  }
  const raw = (await response.json()) as Record<string, unknown>;
  if (raw.ok === false || raw.effect === "refused") {
    const code = typeof raw.code === "string" ? raw.code : "unknown_refusal";
    const message =
      typeof raw.message === "string" ? raw.message : "paper export refused";
    throw new PaperCommandRefusalError(code, message);
  }
  // The wire shape carries base64 (`pack_bytes_b64`); decoding reproduces the
  // on-disk bytes the engine armed, byte for byte.
  const b64 = typeof raw.pack_bytes_b64 === "string" ? raw.pack_bytes_b64 : "";
  const filename = typeof raw.pack_id === "string" ? raw.pack_id : null;
  return { filename, bytes: decodePackBytes(b64) };
}

function adaptStatus(raw: Record<string, unknown>): PaperStatus {
  const armed = raw.armed === true;
  const venue = typeof raw.venue === "string" ? raw.venue : undefined;
  const pair = typeof raw.pair === "string" ? raw.pair : undefined;
  const entries_paused =
    typeof raw.entries_paused === "boolean" ? raw.entries_paused : undefined;
  const mode = typeof raw.mode === "string" ? raw.mode : undefined;
  const pack_id = typeof raw.pack_id === "string" ? raw.pack_id : undefined;
  const schema_version =
    typeof raw.schema_version === "string" ? raw.schema_version : "1";
  const armed_count =
    typeof raw.armed_count === "number" && Number.isFinite(raw.armed_count)
      ? raw.armed_count
      : undefined;
  const out: PaperStatus = { schema_version, armed };
  if (venue !== undefined) out.venue = venue;
  if (pair !== undefined) out.pair = pair;
  if (entries_paused !== undefined) out.entries_paused = entries_paused;
  if (mode !== undefined) out.mode = mode;
  if (pack_id !== undefined) out.pack_id = pack_id;
  if (armed_count !== undefined) out.armed_count = armed_count;
  return out;
}

function str(raw: unknown, fallback = ""): string {
  return typeof raw === "string" ? raw : fallback;
}

function num(raw: unknown): number {
  return typeof raw === "number" && Number.isFinite(raw) ? raw : 0;
}

function adaptHistory(raw: Record<string, unknown>): PaperHistory {
  const runsRaw = Array.isArray(raw.runs) ? raw.runs : [];
  const runs: PaperRun[] = runsRaw.map((item) => {
    const run = (item ?? {}) as Record<string, unknown>;
    const fillsRaw = Array.isArray(run.recent_fills) ? run.recent_fills : [];
    const adapted: PaperRun = {
      venue: str(run.venue),
      pair: str(run.pair),
      pack_id: str(run.pack_id),
      first_ts_ms: num(run.first_ts_ms),
      last_ts_ms: num(run.last_ts_ms),
      ticks_total: num(run.ticks_total),
      last_refusal_code:
        typeof run.last_refusal_code === "string" ? run.last_refusal_code : null,
      mode: str(run.mode, "paper"),
      status: str(run.status, "closed"),
      summary: str(run.summary),
      recent_fills: fillsRaw.map((fill) => {
        const f = (fill ?? {}) as Record<string, unknown>;
        return {
          coid: str(f.coid),
          side: str(f.side),
          ts_ms: num(f.ts_ms),
        };
      }),
    };
    if (typeof run.pack_version === "string") {
      adapted.pack_version = run.pack_version;
    }
    if (typeof run.ended_ts_ms === "number" && Number.isFinite(run.ended_ts_ms)) {
      adapted.ended_ts_ms = run.ended_ts_ms;
    }
    return adapted;
  });
  return { schema_version: str(raw.schema_version, "1"), runs };
}

async function listRuns(): Promise<PaperHistory> {
  const response = await fetch("/api/v1/paper/history", {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    // A refusal body is PaperCommandResult-flavoured: keep its code or
    // message in the thrown error so the panel can surface why the
    // read was refused rather than a bare status code.
    let refusal: Record<string, unknown> = {};
    try {
      refusal = (await response.json()) as Record<string, unknown>;
    } catch {
      refusal = {};
    }
    const code = typeof refusal.code === "string" ? refusal.code : "";
    const message =
      typeof refusal.message === "string" ? refusal.message : "";
    const reason = code || message || String(response.status);
    throw new Error(`paper history refused: ${reason}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptHistory(raw);
}

const EXACT_DECIMAL = /^-?\d+(?:\.\d+)?$/;

/** An engine amount kept as its exact string; anything else is no amount. */
function exactDecimal(raw: unknown): string | null {
  return typeof raw === "string" && EXACT_DECIMAL.test(raw) ? raw : null;
}

function adaptRunFills(raw: Record<string, unknown>): PaperRunFills {
  const fillsRaw = Array.isArray(raw.fills) ? raw.fills : [];
  const fills: PaperRunFillAmounts[] = [];
  const assets = [str(raw.base), str(raw.quote)].filter((asset) => asset !== "");
  for (const item of fillsRaw) {
    if (item === null || typeof item !== "object") {
      continue;
    }
    const fill = item as Record<string, unknown>;
    const named = fill.fee_asset !== undefined && fill.fee_asset !== null;
    // Only the run's own base or quote names a fee's asset; a fee in any other has no unit to show.
    const feeAsset = named && typeof fill.fee_asset === "string" && assets.includes(fill.fee_asset) ? fill.fee_asset : null;
    fills.push({
      coid: str(fill.coid),
      side: str(fill.side),
      kind: str(fill.kind, "market"),
      qty: exactDecimal(fill.qty),
      price: exactDecimal(fill.price),
      fee: named && feeAsset === null ? null : exactDecimal(fill.fee),
      ...(feeAsset === null ? {} : { fee_asset: feeAsset }),
      trigger: exactDecimal(fill.trigger),
      ts_ms: num(fill.ts_ms),
    });
  }
  return {
    schema_version: str(raw.schema_version, "1"),
    venue: str(raw.venue),
    pair: str(raw.pair),
    base: str(raw.base),
    quote: str(raw.quote),
    fills,
  };
}

async function listRunFills(venue: string, pair: string): Promise<PaperRunFills> {
  const query = `venue=${encodeURIComponent(venue)}&pair=${encodeURIComponent(pair)}`;
  const response = await fetch(`/api/v1/paper/fills?${query}`, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    let refusal: Record<string, unknown> = {};
    try {
      refusal = (await response.json()) as Record<string, unknown>;
    } catch {
      refusal = {};
    }
    const code = typeof refusal.code === "string" ? refusal.code : "";
    throw new Error(`fill prices unavailable: ${code || String(response.status)}`);
  }
  const fills = adaptRunFills((await response.json()) as Record<string, unknown>);
  // One run's detail must never show another market's fills.
  if (fills.venue !== venue || fills.pair !== pair) {
    throw new Error("fill prices unavailable: another market answered");
  }
  return fills;
}

/**
 * ``GET /api/v1/paper/left-in-place``: each stopped paper run that still
 * holds its position, with the quantity and resting stop as exact Decimal
 * strings. Malformed rows are dropped, never guessed.
 */
async function listLeftInPlace(): Promise<PaperLeftInPlaceRun[]> {
  const response = await fetch("/api/v1/paper/left-in-place", {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`paper left-in-place refused: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptLeftInPlaceRuns(raw.runs);
}

function adaptForwardLedger(raw: Record<string, unknown>): ForwardPaperLedger {
  const eventsRaw = Array.isArray(raw.events) ? raw.events : [];
  const events: ForwardPaperLedgerEvent[] = [];
  for (const item of eventsRaw) {
    if (item === null || typeof item !== "object") {
      continue;
    }
    const row = item as Record<string, unknown>;
    const detail =
      row.detail !== null && typeof row.detail === "object"
        ? (row.detail as Record<string, unknown>)
        : {};
    events.push({
      ts: typeof row.ts === "number" ? row.ts : Number(row.ts) || 0,
      kind: typeof row.kind === "string" ? row.kind : "",
      venue: typeof row.venue === "string" ? row.venue : "",
      pack: typeof row.pack === "string" ? row.pack : "",
      pair: typeof row.pair === "string" ? row.pair : null,
      detail,
    });
  }
  return {
    schema_version:
      typeof raw.schema_version === "string" ? raw.schema_version : "1",
    mode: typeof raw.mode === "string" ? raw.mode : "paper",
    order: typeof raw.order === "string" ? raw.order : "forward",
    presentation:
      typeof raw.presentation === "string"
        ? raw.presentation
        : "local_evidence",
    disclaimer:
      typeof raw.disclaimer === "string"
        ? raw.disclaimer
        : "Paper evidence — not live P&L",
    events,
  };
}

async function listForwardLedger(): Promise<ForwardPaperLedger> {
  const response = await fetch("/api/v1/paper/ledger", {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    let refusal: Record<string, unknown> = {};
    try {
      refusal = (await response.json()) as Record<string, unknown>;
    } catch {
      refusal = {};
    }
    const code = typeof refusal.code === "string" ? refusal.code : "";
    const message =
      typeof refusal.message === "string" ? refusal.message : "";
    const reason = code || message || String(response.status);
    throw new Error(`paper ledger refused: ${reason}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptForwardLedger(raw);
}

function adaptArmedView(raw: Record<string, unknown>): PaperArmedView {
  const schema_version =
    typeof raw.schema_version === "string" ? raw.schema_version : "1";
  const rawRecords = Array.isArray(raw.records) ? raw.records : [];
  const records: PaperArmedRecord[] = [];
  for (const entry of rawRecords) {
    if (entry === null || typeof entry !== "object") {
      continue;
    }
    const row = entry as Record<string, unknown>;
    if (
      typeof row.venue !== "string" ||
      typeof row.pair !== "string" ||
      typeof row.mode !== "string" ||
      typeof row.pack_id !== "string" ||
      typeof row.entries_paused !== "boolean"
    ) {
      continue;
    }
    records.push({
      venue: row.venue,
      pair: row.pair,
      mode: row.mode,
      pack_id: row.pack_id,
      entries_paused: row.entries_paused,
    });
  }
  return {
    schema_version,
    armed: records.length > 0,
    records,
  };
}

async function getArmedJson(url: string): Promise<PaperArmedView> {
  const response = await fetch(url, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`paper armed list failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptArmedView(raw);
}

function adaptFleetDeployment(row: Record<string, unknown>): FleetArmedDeployment | null {
  if (
    typeof row.venue !== "string" ||
    typeof row.pair !== "string" ||
    typeof row.mode !== "string" ||
    typeof row.pack_id !== "string" ||
    typeof row.entries_paused !== "boolean" ||
    typeof row.last_tick_result !== "string" ||
    typeof row.detail_href !== "string"
  ) {
    return null;
  }
  const lastTick =
    typeof row.last_tick_ts_ms === "number" && Number.isFinite(row.last_tick_ts_ms)
      ? row.last_tick_ts_ms
      : null;
  return {
    venue: row.venue,
    pair: row.pair,
    mode: row.mode,
    pack_id: row.pack_id,
    entries_paused: row.entries_paused,
    last_tick_ts_ms: lastTick,
    last_tick_result: row.last_tick_result,
    last_refusal_code:
      typeof row.last_refusal_code === "string" ? row.last_refusal_code : null,
    detail_href: row.detail_href,
    ...(typeof row.revision_id === "string" || row.revision_id === null
      ? { revision_id: row.revision_id }
      : {}),
  };
}

function adaptFleetView(raw: Record<string, unknown>): FleetArmedView {
  const schema_version =
    typeof raw.schema_version === "string" ? raw.schema_version : "1";
  const rawRows = Array.isArray(raw.deployments) ? raw.deployments : [];
  const deployments: FleetArmedDeployment[] = [];
  for (const entry of rawRows) {
    if (entry === null || typeof entry !== "object") {
      continue;
    }
    const adapted = adaptFleetDeployment(entry as Record<string, unknown>);
    if (adapted !== null) {
      deployments.push(adapted);
    }
  }
  const groups: FleetArmedGroup[] = [];
  if (Array.isArray(raw.groups)) {
    for (const entry of raw.groups) {
      if (entry === null || typeof entry !== "object") {
        continue;
      }
      const group = entry as Record<string, unknown>;
      if (typeof group.venue !== "string" || typeof group.pair !== "string") {
        continue;
      }
      const groupRows = Array.isArray(group.deployments) ? group.deployments : [];
      const adaptedRows: FleetArmedDeployment[] = [];
      for (const row of groupRows) {
        if (row === null || typeof row !== "object") {
          continue;
        }
        const adapted = adaptFleetDeployment(row as Record<string, unknown>);
        if (adapted !== null) {
          adaptedRows.push(adapted);
        }
      }
      groups.push({
        venue: group.venue,
        pair: group.pair,
        deployments: adaptedRows,
      });
    }
  }
  const armed_count =
    typeof raw.armed_count === "number" && Number.isFinite(raw.armed_count)
      ? Math.max(0, Math.trunc(raw.armed_count))
      : deployments.length;
  return {
    schema_version,
    armed: deployments.length > 0,
    armed_count,
    deployments,
    groups,
  };
}

async function listFleet(select?: {
  venue?: string;
  pair?: string;
}): Promise<FleetArmedView> {
  const params = new URLSearchParams();
  if (select?.venue) {
    params.set("venue", select.venue);
  }
  if (select?.pair) {
    params.set("pair", select.pair);
  }
  const query = params.toString();
  const path =
    query.length > 0 ? `/api/v1/paper/fleet?${query}` : "/api/v1/paper/fleet";
  const response = await fetch(path, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`paper fleet list failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptFleetView(raw);
}

function finiteOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function adaptFeedFreshness(row: Record<string, unknown>): FleetFeedFreshness | null {
  if (
    typeof row.venue !== "string" ||
    typeof row.pack_id !== "string" ||
    typeof row.pair !== "string"
  ) {
    return null;
  }
  const age = finiteOrNull(row.candle_age_s);
  return {
    venue: row.venue,
    pack_id: row.pack_id,
    pair: row.pair,
    last_bar_ts_ms: finiteOrNull(row.last_bar_ts_ms),
    candle_age_s: age !== null && age >= 0 ? age : null,
    candle_stale: typeof row.candle_stale === "boolean" ? row.candle_stale : null,
  };
}

async function listFleetFreshness(): Promise<FleetFreshnessView> {
  const response = await fetch("/api/v1/paper/fleet/freshness", {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`paper fleet freshness failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  const feeds: FleetFeedFreshness[] = [];
  for (const entry of Array.isArray(raw.feeds) ? raw.feeds : []) {
    if (entry === null || typeof entry !== "object") {
      continue;
    }
    const adapted = adaptFeedFreshness(entry as Record<string, unknown>);
    if (adapted !== null) {
      feeds.push(adapted);
    }
  }
  return {
    schema_version: typeof raw.schema_version === "string" ? raw.schema_version : "1",
    feeds,
  };
}

/**
 * Decode the closed-shape ``GET /api/v1/paper/position`` body. The
 * adapter is strict: an armed body without the projection fields, or a
 * holdings row that is not a ``{symbol, qty}`` string pair, is refused
 * with a thrown error rather than rendered as a zero position — the
 * displayed sentence must quote the wire, never a repaired variant.
 */
function adaptPosition(raw: Record<string, unknown>): PaperPosition {
  const armed = raw.armed === true;
  const out: PaperPosition = {
    schema_version: typeof raw.schema_version === "string" ? raw.schema_version : "1",
    armed,
  };
  if (!armed) {
    return out;
  }
  const pair = typeof raw.pair === "string" ? raw.pair : undefined;
  const freeCash = typeof raw.free_cash === "string" ? raw.free_cash : undefined;
  const holdingsRaw = Array.isArray(raw.holdings) ? raw.holdings : undefined;
  if (pair === undefined || freeCash === undefined || holdingsRaw === undefined) {
    throw new Error("paper position body missing projection fields");
  }
  const holdings: PaperPositionHolding[] = [];
  for (const entry of holdingsRaw) {
    if (entry === null || typeof entry !== "object") {
      throw new Error("paper position holding row malformed");
    }
    const row = entry as Record<string, unknown>;
    if (typeof row.symbol !== "string" || typeof row.qty !== "string") {
      throw new Error("paper position holding row malformed");
    }
    holdings.push({ symbol: row.symbol, qty: row.qty });
  }
  out.pair = pair;
  out.free_cash = freeCash;
  out.holdings = holdings;
  if (typeof raw.venue === "string") out.venue = raw.venue;
  if (typeof raw.mode === "string") out.mode = raw.mode;
  out.as_of_run = typeof raw.as_of_run === "string" ? raw.as_of_run : null;
  if (typeof raw.armed_count === "number" && Number.isFinite(raw.armed_count)) {
    out.armed_count = raw.armed_count;
  }
  return out;
}

/**
 * GET ``/api/v1/paper/position``: the owned paper position (free cash +
 * holdings) read from the persisted ``paper-<venue>.json`` state. Same
 * authenticated GET envelope as the other paper reads; no retry.
 */
async function getPaperPosition(select?: PaperStatusSelect): Promise<PaperPosition> {
  const response = await fetch(paperPositionUrl(select), {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`paper position failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptPosition(raw);
}

/** A plain finite decimal string, the only shape the details route serves. */
const DETAILS_DECIMAL = /^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/;

function detailsDecimal(raw: unknown): string | null {
  return typeof raw === "string" && DETAILS_DECIMAL.test(raw) ? raw : null;
}

/**
 * Decode the ``GET /api/v1/paper/details`` body. Values are quoted as the
 * server sent them; anything that is not a plain decimal string becomes
 * ``null`` so the workstation says 'unavailable' rather than a repaired
 * number. An armed body without its market identity is refused.
 */
function adaptDetails(raw: Record<string, unknown>): PaperDetails {
  const out: PaperDetails = {
    schema_version: typeof raw.schema_version === "string" ? raw.schema_version : "1",
    armed: raw.armed === true,
  };
  if (!out.armed) {
    return out;
  }
  if (typeof raw.venue !== "string" || typeof raw.pair !== "string") {
    throw new Error("paper details body missing market identity");
  }
  out.venue = raw.venue;
  out.pair = raw.pair;
  if (typeof raw.pack_id === "string") out.pack_id = raw.pack_id;
  out.starting_cash = detailsDecimal(raw.starting_cash);
  out.risk_cap_pct = detailsDecimal(raw.risk_cap_pct);
  out.resting_stop = detailsDecimal(raw.resting_stop);
  return out;
}

/**
 * GET ``/api/v1/paper/details?venue=&pair=``: one armed record's risk cap
 * and the stop resting on its pair. Same authenticated GET envelope as the
 * other paper reads; no retry.
 */
async function getPaperDetails(select?: PaperStatusSelect): Promise<PaperDetails> {
  const query =
    select === undefined
      ? ""
      : `?${new URLSearchParams({ venue: select.venue, pair: select.pair }).toString()}`;
  const response = await fetch(`/api/v1/paper/details${query}`, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`paper details failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptDetails(raw);
}

function stringOrNull(raw: unknown): string | null {
  return typeof raw === "string" && raw !== "" ? raw : null;
}

/**
 * Decode the ``GET /api/v1/paper/daily-loss-limit`` body for ``select``.
 * Decimals are quoted as served (anything else becomes ``null``); an armed
 * body for another market is refused, never shown under this one.
 */
function adaptDailyLossLimit(raw: Record<string, unknown>, select: PaperStatusSelect): PaperDailyLossLimit {
  const out: PaperDailyLossLimit = {
    schema_version: typeof raw.schema_version === "string" ? raw.schema_version : "1",
    armed: raw.armed === true,
  };
  if (!out.armed) {
    return out;
  }
  if (raw.venue !== select.venue || raw.pair !== select.pair) {
    throw new Error("daily loss limit read answered for another market");
  }
  out.venue = select.venue;
  out.pair = select.pair;
  if (typeof raw.mode === "string") out.mode = raw.mode;
  out.daily_loss_limit_pct = detailsDecimal(raw.daily_loss_limit_pct);
  out.limit_amount = detailsDecimal(raw.limit_amount);
  out.code = stringOrNull(raw.code);
  out.reason = stringOrNull(raw.reason);
  return out;
}

/**
 * GET ``/api/v1/paper/daily-loss-limit?venue=&pair=``: one armed record's
 * daily loss limit and whether it holds new buys. Same authenticated GET
 * envelope as the other paper reads; no retry.
 */
async function getPaperDailyLossLimit(select: PaperStatusSelect): Promise<PaperDailyLossLimit> {
  const query = new URLSearchParams({ venue: select.venue, pair: select.pair }).toString();
  const response = await fetch(`/api/v1/paper/daily-loss-limit?${query}`, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`daily loss limit read failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptDailyLossLimit(raw, select);
}

function adaptChartPoint(
  raw: unknown,
  valueKey: "value" | "qty" | "price",
): { ts_ms: number; [key: string]: string | number } | null {
  if (raw === null || typeof raw !== "object") {
    return null;
  }
  const row = raw as Record<string, unknown>;
  const ts =
    typeof row.ts_ms === "number" && Number.isFinite(row.ts_ms)
      ? row.ts_ms
      : null;
  const value = typeof row[valueKey] === "string" ? row[valueKey] : null;
  if (ts === null || value === null) {
    return null;
  }
  return { ts_ms: ts, [valueKey]: value };
}

/**
 * Decode the closed-shape ``GET /api/v1/paper/chart`` body. An armed body
 * missing series arrays is refused rather than repaired into empty
 * charts — the workstation must quote the wire.
 */
function adaptChart(raw: Record<string, unknown>): PaperChart {
  const armed = raw.armed === true;
  const out: PaperChart = {
    schema_version:
      typeof raw.schema_version === "string" ? raw.schema_version : "1",
    armed,
    pnl: [],
    position: [],
    marks: [],
  };
  if (!armed) {
    return out;
  }
  if (
    !Array.isArray(raw.pnl) ||
    !Array.isArray(raw.position) ||
    !Array.isArray(raw.marks)
  ) {
    throw new Error("paper chart body missing series arrays");
  }
  const pnl: PaperPnlPoint[] = [];
  for (const item of raw.pnl) {
    const point = adaptChartPoint(item, "value");
    if (point === null || typeof point.value !== "string") {
      throw new Error("paper chart pnl point malformed");
    }
    pnl.push({ ts_ms: point.ts_ms, value: point.value });
  }
  const position: PaperPositionPoint[] = [];
  for (const item of raw.position) {
    const point = adaptChartPoint(item, "qty");
    if (point === null || typeof point.qty !== "string") {
      throw new Error("paper chart position point malformed");
    }
    position.push({ ts_ms: point.ts_ms, qty: point.qty });
  }
  const marks: PaperMarkPoint[] = [];
  for (const item of raw.marks) {
    const point = adaptChartPoint(item, "price");
    if (point === null || typeof point.price !== "string") {
      throw new Error("paper chart mark point malformed");
    }
    marks.push({ ts_ms: point.ts_ms, price: point.price });
  }
  out.pnl = pnl;
  out.position = position;
  out.marks = marks;
  if (typeof raw.venue === "string") out.venue = raw.venue;
  if (typeof raw.pair === "string") out.pair = raw.pair;
  if (typeof raw.mode === "string") out.mode = raw.mode;
  if (typeof raw.pack_id === "string") out.pack_id = raw.pack_id;
  if (typeof raw.starting_cash === "string") {
    out.starting_cash = raw.starting_cash;
  }
  return out;
}

/**
 * GET ``/api/v1/paper/chart?venue=&pair=``: one armed strategy's P&L +
 * position (or mark) series from journal ticks and paper-state fills.
 * Without ``select`` the server draws the first armed strategy. Same
 * authenticated GET envelope as the other paper reads; no retry. A
 * refusal (a market that isn't armed is a 400) throws its ``detail``.
 */
async function getPaperChart(select?: PaperStatusSelect): Promise<PaperChart> {
  const query =
    select === undefined
      ? ""
      : `?${new URLSearchParams({ venue: select.venue, pair: select.pair }).toString()}`;
  const response = await fetch(`/api/v1/paper/chart${query}`, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    let detail: unknown = null;
    try {
      detail = ((await response.json()) as Record<string, unknown> | null)?.detail;
    } catch {
      detail = null;
    }
    throw new Error(
      typeof detail === "string" && detail !== ""
        ? detail
        : `paper chart failed: ${response.status}`,
    );
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptChart(raw);
}

// ---- M30.1: paper P&L ledger (read-only) ------------------------------------

/** Where a run's unrealized P&L is marked, as the ledger names it. */
export type PaperPnlLedgerMark = {
  source: string;
  price: string | null;
  ts_ms: number | null;
  /** ``buy`` or ``sell``: the side of the fill that is the mark. */
  side: string;
  /** The mark is this run's own fill (an open buy marks at its own price). */
  own_fill: boolean;
};

/** A run's own fills against what the paper wallet holds of the coin; a shortfall is never clamped. */
export type PaperPnlLedgerWalletCheck = {
  /** ``matches``, ``mismatch`` or ``unchecked``. */
  status: string;
  owned_qty: string | null;
  wallet_qty: string | null;
  shortfall: string | null;
};

/** Whether a run's figures are ``complete`` or ``partial`` (a sale on its pair is linked to no run). */
export type PaperPnlLedgerFigures = {
  status: string;
  reasons: string[];
};

/** A run's fills against what its journal records it executed. */
export type PaperPnlLedgerQuantityCheck = {
  /** ``matches``, ``mismatch``, ``ambiguous`` or ``unchecked``. */
  status: string;
  journal_qty: string | null;
  fills_qty: string | null;
  difference: string | null;
};

/**
 * One paper run (ownership identity) in ``GET /api/v1/paper/pnl-ledger``.
 * Every amount is the server's exact Decimal string, or ``null`` when it is
 * not one; the screen only rounds it.
 */
export type PaperPnlLedgerRun = {
  pack_id: string;
  pair: string;
  armed: boolean;
  base: string;
  quote: string;
  starting_cash: string | null;
  /** Whether this run funded the shared paper wallet: ``null`` when that can't be told. */
  funded_wallet: boolean | null;
  fills: number;
  stop_fills: number;
  owned_qty: string | null;
  average_cost: string | null;
  cost_basis: string | null;
  realized_pnl: string | null;
  fees: string | null;
  fees_on_buys: string | null;
  fees_on_sells: string | null;
  /** ``recorded``, ``derived``, ``mixed`` or ``none``. */
  fee_source: string;
  mark: PaperPnlLedgerMark | null;
  unrealized_pnl: string | null;
  net_pnl: string | null;
  wallet_qty: string | null;
  external_qty: string | null;
  quantity_check: PaperPnlLedgerQuantityCheck;
  wallet_check: PaperPnlLedgerWalletCheck;
  figures: PaperPnlLedgerFigures;
};

/** One wallet asset: what the fills say it should hold against what it holds. */
export type PaperPnlLedgerWalletRow = {
  asset: string;
  /** ``cash`` (a quote), ``coin`` (a base) or ``other``. */
  kind: string;
  expected: string | null;
  actual: string | null;
  difference: string | null;
  /** ``matches``, ``mismatch`` or ``unchecked``. */
  status: string;
  reason: string | null;
  starting_cash: string | null;
  /** A coin row: how much more the runs' own fills say they own than the wallet holds. */
  shortfall: string | null;
};

export type PaperPnlLedger = {
  schema_version: string;
  mode: string;
  disclaimer: string;
  venue: string;
  pair: string | null;
  mark_source: string;
  /** ``matches``, ``mismatch`` or ``unchecked``. */
  status: string;
  runs: PaperPnlLedgerRun[];
  wallet: {
    exists: boolean;
    starting_cash: string | null;
    starting_cash_quote: string;
    /** Why the starting cash is unknown, when it is. */
    starting_cash_reason: string | null;
    /** The run that funded this shared wallet, when that is known. */
    funded_by: { pack_id: string; pair: string } | null;
    fills: number;
    unlinked_fills: number;
    rows: PaperPnlLedgerWalletRow[];
  };
  skipped_fills: number;
  notes: string[];
};

/** Reads one market's paper P&L ledger; a client without it shows no ledger. */
export type PaperPnlLedgerClient = {
  getPnlLedger(select: PaperStatusSelect): Promise<PaperPnlLedger>;
};

function ledgerText(raw: unknown): string {
  return typeof raw === "string" ? raw : "";
}

function ledgerCount(raw: unknown): number {
  return typeof raw === "number" && Number.isInteger(raw) && raw >= 0 ? raw : 0;
}

function ledgerRecord(raw: unknown, what: string): Record<string, unknown> {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    throw new Error(`paper ledger ${what} malformed`);
  }
  return raw as Record<string, unknown>;
}

function adaptLedgerRun(raw: unknown): PaperPnlLedgerRun {
  const row = ledgerRecord(raw, "run");
  const check = ledgerRecord(row.quantity_check, "quantity check");
  const held = ledgerRecord(row.wallet_check, "wallet check");
  const figures = ledgerRecord(row.figures, "figures");
  const mark = row.mark === null || row.mark === undefined ? null : ledgerRecord(row.mark, "mark");
  return {
    pack_id: ledgerText(row.pack_id),
    pair: ledgerText(row.pair),
    armed: row.armed === true,
    base: ledgerText(row.base),
    quote: ledgerText(row.quote),
    starting_cash: detailsDecimal(row.starting_cash),
    funded_wallet: typeof row.funded_wallet === "boolean" ? row.funded_wallet : null,
    fills: ledgerCount(row.fills),
    stop_fills: ledgerCount(row.stop_fills),
    owned_qty: detailsDecimal(row.owned_qty),
    average_cost: detailsDecimal(row.average_cost),
    cost_basis: detailsDecimal(row.cost_basis),
    realized_pnl: detailsDecimal(row.realized_pnl),
    fees: detailsDecimal(row.fees),
    fees_on_buys: detailsDecimal(row.fees_on_buys),
    fees_on_sells: detailsDecimal(row.fees_on_sells),
    fee_source: ledgerText(row.fee_source),
    mark:
      mark === null
        ? null
        : {
            source: ledgerText(mark.source),
            price: detailsDecimal(mark.price),
            ts_ms: typeof mark.ts_ms === "number" && Number.isFinite(mark.ts_ms) ? mark.ts_ms : null,
            side: ledgerText(mark.side),
            own_fill: mark.own_fill === true,
          },
    unrealized_pnl: detailsDecimal(row.unrealized_pnl),
    net_pnl: detailsDecimal(row.net_pnl),
    wallet_qty: detailsDecimal(row.wallet_qty),
    external_qty: detailsDecimal(row.external_qty),
    quantity_check: {
      status: ledgerText(check.status),
      journal_qty: detailsDecimal(check.journal_qty),
      fills_qty: detailsDecimal(check.fills_qty),
      difference: detailsDecimal(check.difference),
    },
    wallet_check: {
      status: ledgerText(held.status),
      owned_qty: detailsDecimal(held.owned_qty),
      wallet_qty: detailsDecimal(held.wallet_qty),
      shortfall: detailsDecimal(held.shortfall),
    },
    figures: {
      status: ledgerText(figures.status),
      reasons: Array.isArray(figures.reasons)
        ? figures.reasons.filter((reason): reason is string => typeof reason === "string")
        : [],
    },
  };
}

function adaptLedgerWalletRow(raw: unknown): PaperPnlLedgerWalletRow {
  const row = ledgerRecord(raw, "wallet row");
  return {
    asset: ledgerText(row.asset),
    kind: ledgerText(row.kind),
    expected: detailsDecimal(row.expected),
    actual: detailsDecimal(row.actual),
    difference: detailsDecimal(row.difference),
    status: ledgerText(row.status),
    reason: stringOrNull(row.reason),
    starting_cash: detailsDecimal(row.starting_cash),
    shortfall: detailsDecimal(row.shortfall),
  };
}

function adaptFundedBy(raw: unknown): { pack_id: string; pair: string } | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const row = raw as Record<string, unknown>;
  return typeof row.pack_id === "string" && typeof row.pair === "string"
    ? { pack_id: row.pack_id, pair: row.pair }
    : null;
}

/**
 * Decode the ``GET /api/v1/paper/pnl-ledger`` body for ``select``. Amounts
 * are quoted as served (anything not a plain decimal becomes ``null``); a
 * body for another market, or without its runs and wallet rows, is refused.
 */
export function adaptPnlLedger(raw: Record<string, unknown>, select: PaperStatusSelect): PaperPnlLedger {
  if (raw.venue !== select.venue || raw.pair !== select.pair) {
    throw new Error("paper ledger answered for another market");
  }
  const wallet = ledgerRecord(raw.wallet, "wallet");
  if (!Array.isArray(raw.runs) || !Array.isArray(wallet.rows)) {
    throw new Error("paper ledger body missing runs or wallet rows");
  }
  return {
    schema_version: typeof raw.schema_version === "string" ? raw.schema_version : "1",
    mode: ledgerText(raw.mode),
    disclaimer: ledgerText(raw.disclaimer),
    venue: select.venue,
    pair: select.pair,
    mark_source: ledgerText(raw.mark_source),
    status: ledgerText(raw.status),
    runs: raw.runs.map(adaptLedgerRun),
    wallet: {
      exists: wallet.exists === true,
      starting_cash: detailsDecimal(wallet.starting_cash),
      starting_cash_quote: ledgerText(wallet.starting_cash_quote),
      starting_cash_reason: stringOrNull(wallet.starting_cash_reason),
      funded_by: adaptFundedBy(wallet.funded_by),
      fills: ledgerCount(wallet.fills),
      unlinked_fills: ledgerCount(wallet.unlinked_fills),
      rows: wallet.rows.map(adaptLedgerWalletRow),
    },
    skipped_fills: ledgerCount(raw.skipped_fills),
    notes: Array.isArray(raw.notes) ? raw.notes.filter((note): note is string => typeof note === "string") : [],
  };
}

/**
 * GET ``/api/v1/paper/pnl-ledger?venue=&pair=``: one market's paper runs'
 * P&L and the paper wallet's reconciliation. Same authenticated GET
 * envelope as the other paper reads; no retry. A refusal throws its
 * ``detail``, never a guessed ledger.
 */
async function getPaperPnlLedger(select: PaperStatusSelect): Promise<PaperPnlLedger> {
  const query = new URLSearchParams({ venue: select.venue, pair: select.pair }).toString();
  const response = await fetch(`/api/v1/paper/pnl-ledger?${query}`, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    let detail: unknown = null;
    try {
      detail = ((await response.json()) as Record<string, unknown> | null)?.detail;
    } catch {
      detail = null;
    }
    throw new Error(
      typeof detail === "string" && detail !== "" ? detail : `paper ledger read failed: ${response.status}`,
    );
  }
  return adaptPnlLedger((await response.json()) as Record<string, unknown>, select);
}

export function createHttpClient(): PaperClient &
  PaperRunsClient &
  PaperArmedClient &
  PaperChartClient &
  PaperDetailsClient &
  PaperDailyLossLimitClient &
  FleetArmedClient &
  FleetFreshnessClient &
  ForwardPaperLedgerClient &
  PaperPnlLedgerClient &
  PaperSizePreviewClient &
  PaperPositionAgeClient &
  Required<Pick<PaperClient, "raiseStop" | "getLeftInPlace">> {
  return {
    getStatus(select?: PaperStatusSelect): Promise<PaperStatus> {
      return getJson(paperStatusUrl(select));
    },
    getPnlLedger(select: PaperStatusSelect): Promise<PaperPnlLedger> {
      return getPaperPnlLedger(select);
    },
    async getHealth(select?: PaperStatusSelect): Promise<PaperHealth> {
      const params = select ? `?venue=${encodeURIComponent(select.venue)}&pair=${encodeURIComponent(select.pair)}` : "";
      const response = await fetch(`/api/v1/paper/health${params}`, {
        method: "GET",
        credentials: "include",
      });
      if (!response.ok) throw new Error("Paper run status unavailable");
      const health = await response.json() as PaperHealth;
      if (typeof health.armed !== "boolean") throw new Error("Paper run status unavailable");
      if (select && health.armed && (health.venue !== select.venue || health.pair !== select.pair)) {
        throw new Error("Paper run status unavailable");
      }
      return health;
    },
    getPosition(select?: PaperStatusSelect): Promise<PaperPosition> {
      return getPaperPosition(select);
    },
    getDetails(select?: PaperStatusSelect): Promise<PaperDetails> {
      return getPaperDetails(select);
    },
    getChart(select?: PaperStatusSelect): Promise<PaperChart> {
      return getPaperChart(select);
    },
    getDailyLossLimit(select: PaperStatusSelect): Promise<PaperDailyLossLimit> {
      return getPaperDailyLossLimit(select);
    },
    listArmed(): Promise<PaperArmedView> {
      return getArmedJson("/api/v1/paper/armed");
    },
    listFleet,
    listFleetFreshness,
    pauseEntries(venue: string, pair: string): Promise<PaperCommandResult> {
      return postCommand("paper.pause_entries", { venue, pair });
    },
    resumeEntries(venue: string, pair: string): Promise<PaperCommandResult> {
      return postCommand("paper.resume_entries", { venue, pair });
    },
    disarm(venue: string, pair: string): Promise<PaperCommandResult> {
      return postCommand("paper.disarm", { venue, pair });
    },
    raiseStop(
      venue: string,
      pair: string,
      newStop: string,
    ): Promise<PaperCommandResult> {
      return raiseStop(venue, pair, newStop);
    },
    listRuns,
    async getLeftInPlace(select: PaperStatusSelect): Promise<PaperLeftInPlaceRun[]> {
      const runs = await listLeftInPlace();
      return runs.filter((run) => run.venue === select.venue && run.pair === select.pair);
    },
    listForwardLedger,
    exportPaperPack(venue: string, pair: string): Promise<PaperExportResult> {
      return exportPaperPack(venue, pair);
    },
    readRunSummary: createLibraryClient().getJson,
    listOwnedDrafts,
    arm(input: PaperArmInput): Promise<PaperCommandResult> {
      return armPaperPack(input);
    },
    createRehearsalClient(): RehearsalClient {
      return createRehearsalHttpClient();
    },
    // M30.5: next-entry size preview.
    getSizePreview: getPaperSizePreview,
    // M31.12: how long the paper position has been held.
    getPositionAge: getPaperPositionAge,
  };
}

export function createFleetHttpClient(): FleetArmedClient & FleetFreshnessClient {
  return { listFleet, listFleetFreshness };
}

export function createLastRunsHttpClient(): Required<PaperRunsClient> {
  return { listRuns, listLeftInPlace, listRunFills };
}

/** M30.3: the paper fills export over HTTP, as the Workstation wires it to Paper runs. */
export function createPaperFillsExportHttpClient(): PaperFillsExportClient {
  return { exportPaperFills };
}

export function createForwardPaperLedgerHttpClient(): ForwardPaperLedgerClient {
  return { listForwardLedger };
}

// ---- committed versus available paper capital (M30.4) ----------------------

/** One spot paper run in declared (config) order, with its arm-time reservation. */
export type PaperCapitalArm = {
  /** 1-based place among all listed paper runs, in config order. */
  position: number;
  /** 1-based place among this venue's runs: earlier runs size first. */
  venue_order: number;
  venue: string;
  pair: string;
  pack_id: string;
  quote: string;
  cap_pct: string;
  /** Exact Decimal strings; null when the run records no starting cash. */
  starting_cash: string | null;
  commitment: string | null;
  /**
   * Whether the run is counted against its wallet's free cash: "can_buy",
   * or why not ("paused" | "closed" | "kill_switch" | "unresolved_order" |
   * "ownership_unknown" | "in_position"); any other value is kept as sent
   * and read as not counted.
   */
  next_buy: string;
};

/** One venue wallet and quote asset: free cash, what its runs committed, and the shortfall. */
export type PaperCapitalWallet = {
  venue: string;
  quote: string;
  /** "ok" | "no_wallet" | "unreadable" | "no_quote" | "invalid_balance"; any other value is kept as sent. */
  state: string;
  free_cash: string | null;
  committed: string;
  shortfall: string | null;
  /** The `position` of each run on this wallet, in declared order. */
  positions: number[];
  /** The counted runs: the only ones `committed` and `shortfall` add up. */
  counted: number[];
};

/** The arm-time check's own totals and whether the listed commitments agree with them. */
export type PaperCapitalReservations = {
  /** "matches" | "mismatch" | "unavailable" */
  check: string;
  pool: string | null;
  reserved: string | null;
  listed: string;
  left_to_reserve: string | null;
  over_reserved: string | null;
  quotes: string[];
};

export type PaperCapitalSkipped = { pack_id: string | null; reason: string };

export type PaperCapital = {
  /** "ok" | "missing" | "unreadable" */
  config: string;
  reservations: PaperCapitalReservations;
  arms: PaperCapitalArm[];
  wallets: PaperCapitalWallet[];
  skipped: PaperCapitalSkipped[];
};

export type CapitalCommitmentsClient = {
  getCapital(): Promise<PaperCapital>;
};

// Every amount here is at least zero: a negative one is dropped, never shown as cash.
const CAPITAL_DECIMAL = /^\d+(?:\.\d+)?$/;

function capitalAmount(value: unknown): string | null {
  return typeof value === "string" && CAPITAL_DECIMAL.test(value) ? value : null;
}

function capitalText(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

function capitalCount(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 ? value : null;
}

/**
 * Keep only the fields the panel shows, each checked. A malformed row is
 * dropped, never guessed, and nothing else on the wire (an open order, a
 * base balance) can reach the screen through it.
 */
export function adaptPaperCapital(raw: Record<string, unknown>): PaperCapital {
  const arms: PaperCapitalArm[] = [];
  for (const item of Array.isArray(raw.arms) ? raw.arms : []) {
    if (item === null || typeof item !== "object") continue;
    const row = item as Record<string, unknown>;
    const position = capitalCount(row.position);
    const venueOrder = capitalCount(row.venue_order);
    const venue = capitalText(row.venue);
    const pair = capitalText(row.pair);
    const packId = capitalText(row.pack_id);
    const quote = capitalText(row.quote);
    const cap = capitalAmount(row.cap_pct);
    if (position === null || venueOrder === null || venue === null || pair === null) continue;
    if (packId === null || quote === null || cap === null) continue;
    arms.push({
      position,
      venue_order: venueOrder,
      venue,
      pair,
      pack_id: packId,
      quote,
      cap_pct: cap,
      starting_cash: capitalAmount(row.starting_cash),
      commitment: capitalAmount(row.commitment),
      next_buy: capitalText(row.next_buy) ?? "",
    });
  }
  const wallets: PaperCapitalWallet[] = [];
  for (const item of Array.isArray(raw.wallets) ? raw.wallets : []) {
    if (item === null || typeof item !== "object") continue;
    const row = item as Record<string, unknown>;
    const venue = capitalText(row.venue);
    const quote = capitalText(row.quote);
    const state = capitalText(row.state);
    const committed = capitalAmount(row.committed);
    if (venue === null || quote === null || state === null || committed === null) continue;
    const counts = (value: unknown): number[] =>
      (Array.isArray(value) ? value : []).map(capitalCount).filter((p): p is number => p !== null);
    wallets.push({
      venue,
      quote,
      state,
      free_cash: capitalAmount(row.free_cash),
      committed,
      shortfall: capitalAmount(row.shortfall),
      positions: counts(row.positions),
      counted: counts(row.counted),
    });
  }
  const skipped: PaperCapitalSkipped[] = [];
  for (const item of Array.isArray(raw.skipped) ? raw.skipped : []) {
    if (item === null || typeof item !== "object") continue;
    const row = item as Record<string, unknown>;
    const reason = capitalText(row.reason);
    if (reason === null) continue;
    skipped.push({ pack_id: capitalText(row.pack_id), reason });
  }
  const res = (raw.reservations !== null && typeof raw.reservations === "object"
    ? raw.reservations
    : {}) as Record<string, unknown>;
  return {
    config: capitalText(raw.config) ?? "unreadable",
    reservations: {
      check: capitalText(res.check) ?? "unavailable",
      pool: capitalAmount(res.pool),
      reserved: capitalAmount(res.reserved),
      listed: capitalAmount(res.listed) ?? "0",
      left_to_reserve: capitalAmount(res.left_to_reserve),
      over_reserved: capitalAmount(res.over_reserved),
      quotes: (Array.isArray(res.quotes) ? res.quotes : [])
        .map(capitalText)
        .filter((q): q is string => q !== null),
    },
    arms,
    wallets,
    skipped,
  };
}

/**
 * ``GET /api/v1/paper/capital``: each spot paper run's arm-time reservation
 * in declared order, the arm-time check's totals, and per venue wallet the
 * free quote cash and the shortfall. Read-only.
 */
async function getPaperCapital(): Promise<PaperCapital> {
  const response = await fetch("/api/v1/paper/capital", {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`paper capital refused: ${response.status}`);
  }
  return adaptPaperCapital((await response.json()) as Record<string, unknown>);
}

export function createCapitalCommitmentsHttpClient(): CapitalCommitmentsClient {
  return { getCapital: getPaperCapital };
}

// ---- M30.5: next-entry size preview ------------------------------------------

/**
 * Which entry ``GET /api/v1/paper/size-preview`` sizes: the paper run armed
 * on ``venue`` + ``pair``, or a saved strategy revision that is not armed
 * yet, as the arm form would arm it with ``paper_balance``.
 */
export type PaperSizePreviewRequest =
  | { venue: string; pair: string }
  | { venue: string; revision_id: string; paper_balance: string };

/**
 * ``sized`` carries a size (or a skip); the others say why nothing is sized.
 * ``holding``: the run holds a position, and the tick buys only for a run
 * that owns nothing. ``rules_stale``: the saved order minimums are out of date.
 */
export type PaperSizePreviewState =
  | "sized"
  | "scheduled"
  | "holding"
  | "no_price"
  | "no_rules"
  | "rules_stale"
  | "not_armed"
  | "already_armed"
  | "wallet_unreadable";

/** The tick's two entry gates: the budget, then the sized quantity and notional. */
export type PaperSizePreviewSkip = "insufficient_cash" | "minimum_not_met";

/**
 * A paper run armed earlier on the same exchange that takes this run's quote
 * cash first if it buys on the same bar: ``buys`` (sized as the tick sizes
 * it) or ``unpriced`` (no usable saved close or rules, so it counts at its
 * whole budget). ``spend`` is what it takes. The engine names no other
 * earlier run; ``skips``, ``holds`` and ``paused`` are still decoded, and
 * the screen leaves them out.
 */
export type PaperSizePreviewEarlierRun = {
  pack_id: string | null;
  pair: string;
  sizing: "buys" | "unpriced" | "skips" | "holds" | "paused";
  spend: string | null;
};

/** This run's size if every earlier run on the exchange buys first on the same bar. */
export type PaperSizePreviewAfterEarlier = {
  free_cash: string | null;
  budget: string | null;
  qty: string | null;
  notional: string | null;
  would_skip: PaperSizePreviewSkip | null;
};

/**
 * What the next paper tick would size, derived by the engine from free paper
 * cash x cap, the tick's pair rules and the last saved close. Decimal values
 * are the server's exact strings (anything else becomes null); only the
 * screen rounds them.
 */
export type PaperSizePreview = {
  schema_version: string;
  mode: "paper";
  venue: string;
  pair: string;
  pack_id: string | null;
  base: string;
  quote: string;
  state: PaperSizePreviewState;
  cap_pct: string | null;
  free_cash: string | null;
  budget: string | null;
  close: string | null;
  close_ts_ms: number | null;
  qty: string | null;
  notional: string | null;
  min_quantity: string | null;
  min_notional: string | null;
  quantity_increment: string | null;
  price_increment: string | null;
  would_skip: PaperSizePreviewSkip | null;
  /** Paper runs armed earlier on the exchange, in arm order: they size first on each bar. */
  earlier_runs: PaperSizePreviewEarlierRun[];
  /** Null when no run is earlier, or nothing is sized. */
  if_earlier_runs_buy: PaperSizePreviewAfterEarlier | null;
};

export type PaperSizePreviewClient = {
  getSizePreview(request: PaperSizePreviewRequest): Promise<PaperSizePreview>;
};

const SIZE_PREVIEW_STATES: readonly PaperSizePreviewState[] = [
  "sized",
  "scheduled",
  "holding",
  "no_price",
  "no_rules",
  "rules_stale",
  "not_armed",
  "already_armed",
  "wallet_unreadable",
];
const EARLIER_RUN_SIZINGS: readonly PaperSizePreviewEarlierRun["sizing"][] = [
  "buys",
  "unpriced",
  "skips",
  "holds",
  "paused",
];
// More earlier runs than any exchange holds in practice; the list stays bounded.
const MAX_EARLIER_RUNS = 64;
const SIZE_PREVIEW_SKIPS: readonly PaperSizePreviewSkip[] = ["insufficient_cash", "minimum_not_met"];
const SIZE_PREVIEW_DECIMAL = /^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/;

function sizePreviewDecimal(raw: unknown): string | null {
  return typeof raw === "string" && SIZE_PREVIEW_DECIMAL.test(raw) ? raw : null;
}

function sizePreviewSkip(raw: unknown): PaperSizePreviewSkip | null {
  return SIZE_PREVIEW_SKIPS.find((known) => known === raw) ?? null;
}

function adaptEarlierRuns(raw: unknown): PaperSizePreviewEarlierRun[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const runs: PaperSizePreviewEarlierRun[] = [];
  for (const row of raw.slice(0, MAX_EARLIER_RUNS)) {
    if (typeof row !== "object" || row === null) {
      continue;
    }
    const item = row as Record<string, unknown>;
    const sizing = EARLIER_RUN_SIZINGS.find((known) => known === item.sizing);
    if (typeof item.pair !== "string" || item.pair === "" || sizing === undefined) {
      continue;
    }
    runs.push({
      pack_id: typeof item.pack_id === "string" && item.pack_id !== "" ? item.pack_id : null,
      pair: item.pair,
      sizing,
      spend: sizePreviewDecimal(item.spend),
    });
  }
  return runs;
}

function adaptAfterEarlier(raw: unknown): PaperSizePreviewAfterEarlier | null {
  if (typeof raw !== "object" || raw === null) {
    return null;
  }
  const item = raw as Record<string, unknown>;
  return {
    free_cash: sizePreviewDecimal(item.free_cash),
    budget: sizePreviewDecimal(item.budget),
    qty: sizePreviewDecimal(item.qty),
    notional: sizePreviewDecimal(item.notional),
    would_skip: sizePreviewSkip(item.would_skip),
  };
}

/**
 * Decode a size preview body for ``request``. A body for another market, a
 * non-paper body or an unknown state is refused, never shown under this one.
 */
export function adaptSizePreview(raw: Record<string, unknown>, request: PaperSizePreviewRequest): PaperSizePreview {
  const state = SIZE_PREVIEW_STATES.find((known) => known === raw.state);
  if (raw.mode !== "paper" || state === undefined) {
    throw new Error("size preview body is not a paper preview");
  }
  if (raw.venue !== request.venue || typeof raw.pair !== "string" || ("pair" in request && raw.pair !== request.pair)) {
    throw new Error("size preview answered for another market");
  }
  const closeTs = raw.close_ts_ms;
  return {
    schema_version: typeof raw.schema_version === "string" ? raw.schema_version : "1",
    mode: "paper",
    venue: raw.venue,
    pair: raw.pair,
    pack_id: typeof raw.pack_id === "string" && raw.pack_id !== "" ? raw.pack_id : null,
    base: typeof raw.base === "string" ? raw.base : "",
    quote: typeof raw.quote === "string" ? raw.quote : "",
    state,
    cap_pct: sizePreviewDecimal(raw.cap_pct),
    free_cash: sizePreviewDecimal(raw.free_cash),
    budget: sizePreviewDecimal(raw.budget),
    close: sizePreviewDecimal(raw.close),
    close_ts_ms: typeof closeTs === "number" && Number.isSafeInteger(closeTs) && closeTs > 0 ? closeTs : null,
    qty: sizePreviewDecimal(raw.qty),
    notional: sizePreviewDecimal(raw.notional),
    min_quantity: sizePreviewDecimal(raw.min_quantity),
    min_notional: sizePreviewDecimal(raw.min_notional),
    quantity_increment: sizePreviewDecimal(raw.quantity_increment),
    price_increment: sizePreviewDecimal(raw.price_increment),
    would_skip: sizePreviewSkip(raw.would_skip),
    earlier_runs: adaptEarlierRuns(raw.earlier_runs),
    if_earlier_runs_buy: adaptAfterEarlier(raw.if_earlier_runs_buy),
  };
}

/**
 * GET ``/api/v1/paper/size-preview``: the next entry's size for one run or
 * one unarmed strategy. Same authenticated GET envelope as the other paper
 * reads; no retry. The read never arms anything.
 */
export async function getPaperSizePreview(request: PaperSizePreviewRequest): Promise<PaperSizePreview> {
  const params: Record<string, string> =
    "pair" in request
      ? { venue: request.venue, pair: request.pair }
      : { venue: request.venue, revision_id: request.revision_id, paper_balance: request.paper_balance };
  const response = await fetch(`/api/v1/paper/size-preview?${new URLSearchParams(params).toString()}`, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`size preview failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptSizePreview(raw, request);
}

// ---- M31.12: how long the paper position has been held -----------------------

/**
 * ``state`` of ``GET /api/v1/paper/position-age``: ``held`` with its age,
 * ``flat`` (the run owns nothing), ``unknown`` with a ``reason``, or
 * ``not_armed`` (no paper run on the market).
 */
export type PaperPositionAgeState = "held" | "flat" | "unknown" | "not_armed";

/**
 * How long the armed paper run has held its position, from its journal.
 * ``opened_bar_ts`` is the bar the position opened on (the first buy after
 * the strategy owned nothing) and ``age_bars`` the closed bars of
 * ``timeframe`` from it to ``latest_bar_ts``, the newest bar the run's
 * journal saw. Bar times are epoch milliseconds. Unknown values are null,
 * never 0; ``reason`` says why an age is not known.
 */
export type PaperPositionAge = {
  schema_version: string;
  mode: "paper";
  venue: string;
  pair: string;
  pack_id: string | null;
  state: PaperPositionAgeState;
  opened_bar_ts: number | null;
  latest_bar_ts: number | null;
  timeframe: string | null;
  age_bars: number | null;
  reason: string | null;
};

export type PaperPositionAgeClient = {
  getPositionAge(select: PaperStatusSelect): Promise<PaperPositionAge>;
};

const POSITION_AGE_STATES: readonly PaperPositionAgeState[] = ["held", "flat", "unknown", "not_armed"];

/** A bar time: a positive whole number of milliseconds. */
function positionAgeBar(raw: unknown): number | null {
  return typeof raw === "number" && Number.isSafeInteger(raw) && raw > 0 ? raw : null;
}

/**
 * Decode a position age body for ``select``. A body for another market, a
 * non-paper body, an unknown state, or ``held`` without its bar and count is
 * refused, never shown as an age.
 */
export function adaptPositionAge(raw: unknown, select: PaperStatusSelect): PaperPositionAge {
  if (typeof raw !== "object" || raw === null) {
    throw new Error("position age body is not an object");
  }
  const body = raw as Record<string, unknown>;
  const state = POSITION_AGE_STATES.find((known) => known === body.state);
  if (body.mode !== "paper" || state === undefined) {
    throw new Error("position age body is not a paper position age");
  }
  if (body.venue !== select.venue || body.pair !== select.pair) {
    throw new Error("position age answered for another market");
  }
  const opened = positionAgeBar(body.opened_bar_ts);
  const bars = body.age_bars;
  const ageBars = typeof bars === "number" && Number.isSafeInteger(bars) && bars >= 0 ? bars : null;
  if (state === "held" && (opened === null || ageBars === null)) {
    throw new Error("position age says held without its bar and count");
  }
  return {
    schema_version: typeof body.schema_version === "string" ? body.schema_version : "1",
    mode: "paper",
    venue: select.venue,
    pair: select.pair,
    pack_id: typeof body.pack_id === "string" && body.pack_id !== "" ? body.pack_id : null,
    state,
    opened_bar_ts: opened,
    latest_bar_ts: positionAgeBar(body.latest_bar_ts),
    timeframe: typeof body.timeframe === "string" && body.timeframe !== "" ? body.timeframe : null,
    age_bars: state === "held" ? ageBars : null,
    reason: typeof body.reason === "string" && body.reason !== "" ? body.reason : null,
  };
}

/**
 * GET ``/api/v1/paper/position-age``: how long the paper run armed on one
 * market has held its position. Same authenticated GET envelope as the other
 * paper reads; no retry.
 */
export async function getPaperPositionAge(select: PaperStatusSelect): Promise<PaperPositionAge> {
  const params = new URLSearchParams({ venue: select.venue, pair: select.pair });
  const response = await fetch(`/api/v1/paper/position-age?${params.toString()}`, {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`position age read failed: ${response.status}`);
  }
  return adaptPositionAge(await response.json(), select);
}

// ---- M35.5: the strategy review of one paper run -------------------------------

/** The decisions a review records (`decisions`), in the API's words. */
export const STRATEGY_REVIEW_DECISIONS = ["keep", "pause_entries", "retire"] as const;
export type StrategyReviewDecision = (typeof STRATEGY_REVIEW_DECISIONS)[number];

/** The comparison's six counts since the arm (`observed`), unknown bars included. */
export const STRATEGY_REVIEW_COUNTS = [
  "match",
  "signal_gated",
  "signal_without_fill",
  "bar_missing",
  "decision_differs",
  "unknown",
] as const;
export type StrategyReviewCount = (typeof STRATEGY_REVIEW_COUNTS)[number];

/** The linked run's stored backtest: its first and last UTC day, and its headline figures. */
export type StrategyReviewExpected = {
  from: string;
  to: string;
  /** Whether the backtest used the dataset the comparison replays. */
  same_dataset: boolean;
  trade_count: number;
  total_return_pct: number;
  max_drawdown_pct: number;
};

/**
 * What the comparison showed: the backtest (`expected`, or null with
 * `expected_reason`) and the paper run since its arm (`observed` and
 * `window`). `run_id` can name the linked run while `expected` is null.
 */
export type StrategyReviewEvidence = {
  run_id: string | null;
  expected: StrategyReviewExpected | null;
  expected_reason: string | null;
  observed: Record<StrategyReviewCount, number>;
  window: { from_bar_ms: number; to_bar_ms: number; paper_ticks: number };
};

/** One recorded decision, with the evidence it rested on. `review_key` is compared, never shown. */
export type StrategyReviewEntry = {
  recorded_ms: number;
  decision: StrategyReviewDecision;
  reason: string;
  review_key: string | null;
  evidence: StrategyReviewEvidence;
};

export type StrategyReviewHistoryStatus = "complete" | "full" | "damaged" | "unreadable" | "unavailable";
const STRATEGY_REVIEW_HISTORY: readonly StrategyReviewHistoryStatus[] = [
  "complete",
  "full",
  "damaged",
  "unreadable",
  "unavailable",
];

/**
 * ``GET /api/v1/paper/strategy-review``, checked. `evidence` and `review_key`
 * are null while the comparison cannot run, and `unavailable` says why.
 * `history` is null when the log cannot be read or found; any status but
 * `complete` comes with `history_problem`, whose message says what to do.
 */
export type StrategyReview = {
  venue: string;
  pair: string;
  unavailable: { code: string; message: string; refusal_code: string | null } | null;
  evidence: StrategyReviewEvidence | null;
  review_key: string | null;
  history: StrategyReviewEntry[] | null;
  history_status: StrategyReviewHistoryStatus;
  history_problem: { message: string } | null;
};

/**
 * One request's answer: a checked review (`appended` from a recorded
 * decision, else null), a refusal, a reply this page cannot check, or none.
 */
export type StrategyReviewAnswer =
  | { kind: "review"; review: StrategyReview; appended: boolean | null }
  | { kind: "refused"; status: number; code: string | null; message: string | null }
  | { kind: "unverified" }
  | { kind: "no_answer" };

/** A decision to record on the evidence `review_key` names. */
export type StrategyReviewRecord = PaperStatusSelect & {
  review_key: string;
  decision: StrategyReviewDecision;
  reason: string;
};

const STRATEGY_REVIEW_PATH = "/api/v1/paper/strategy-review";
const REVIEW_HASH = /^[0-9a-f]{64}$/;
const REVIEW_DAY = /^\d{4}-\d\d-\d\d$/;

type ReviewRaw = Record<string, unknown>;
const isReviewRaw = (value: unknown): value is ReviewRaw =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const isReviewHash = (value: unknown): value is string => typeof value === "string" && REVIEW_HASH.test(value);
const isReviewText = (value: unknown): value is string => typeof value === "string" && value !== "";
const isReviewNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const isReviewCount = (value: unknown): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
const isReviewDay = (value: unknown): value is string => typeof value === "string" && REVIEW_DAY.test(value);
const isReviewDecision = (value: unknown): value is StrategyReviewDecision =>
  STRATEGY_REVIEW_DECISIONS.some((known) => known === value);

// The server strips a reason as Python's str.strip() does, which also takes U+001C to U+001F and U+0085 for
// space. Stripped the same way first, the reason sent is the one the log keeps.
const REVIEW_SPACE = /[\s\x1c-\x1f\x85]/;
function stripReviewReason(reason: string): string {
  let start = 0;
  let end = reason.length;
  while (start < end && REVIEW_SPACE.test(reason[start])) start += 1;
  while (end > start && REVIEW_SPACE.test(reason[end - 1])) end -= 1;
  return reason.slice(start, end);
}

/** The backtest's figures, from the linked run: each is shown, so each is checked. */
function adaptReviewExpected(raw: ReviewRaw): StrategyReviewExpected | null {
  const expected = raw.expected;
  if (
    !isReviewRaw(expected) ||
    raw.run_id === null ||
    !isReviewDay(expected.from) ||
    !isReviewDay(expected.to) ||
    expected.from > expected.to ||
    typeof expected.same_dataset !== "boolean" ||
    !isReviewCount(expected.trade_count) ||
    !isReviewNumber(expected.total_return_pct) ||
    !isReviewNumber(expected.max_drawdown_pct)
  ) {
    return null;
  }
  return {
    from: expected.from,
    to: expected.to,
    same_dataset: expected.same_dataset,
    trade_count: expected.trade_count,
    total_return_pct: expected.total_return_pct,
    max_drawdown_pct: expected.max_drawdown_pct,
  };
}

/**
 * The evidence of the paper run on `select` and pack revision `pack`, or null
 * when it is another run's or a part the card shows is out of shape. Its
 * other digests, its arm and its receipt are never shown, so they are not
 * checked here: the server binds them into the review key it checks before
 * it records a decision.
 */
function adaptReviewEvidence(raw: unknown, select: PaperStatusSelect, pack: string): StrategyReviewEvidence | null {
  if (
    !isReviewRaw(raw) ||
    raw.venue !== select.venue ||
    raw.pair !== select.pair ||
    raw.pack_sha256 !== pack ||
    !(raw.run_id === null || isReviewHash(raw.run_id))
  ) {
    return null;
  }
  const { observed, window } = raw;
  if (!isReviewRaw(observed) || !STRATEGY_REVIEW_COUNTS.every((key) => isReviewCount(observed[key]))) {
    return null;
  }
  if (
    !isReviewRaw(window) ||
    !Number.isSafeInteger(window.from_bar_ms) ||
    !Number.isSafeInteger(window.to_bar_ms) ||
    (window.from_bar_ms as number) > (window.to_bar_ms as number) ||
    !isReviewCount(window.paper_ticks)
  ) {
    return null;
  }
  const expected = raw.expected === null ? null : adaptReviewExpected(raw);
  if (raw.expected !== null && expected === null) {
    return null;
  }
  return {
    run_id: raw.run_id,
    expected,
    // An unknown reason reads as unknown; it never hides the review.
    expected_reason: expected === null && typeof raw.expected_reason === "string" ? raw.expected_reason : null,
    observed: Object.fromEntries(STRATEGY_REVIEW_COUNTS.map((key) => [key, observed[key] as number])) as Record<
      StrategyReviewCount,
      number
    >,
    window: {
      from_bar_ms: window.from_bar_ms as number,
      to_bar_ms: window.to_bar_ms as number,
      paper_ticks: window.paper_ticks,
    },
  };
}

function adaptReviewEntry(raw: unknown, select: PaperStatusSelect, pack: string): StrategyReviewEntry | null {
  if (
    !isReviewRaw(raw) ||
    !isReviewNumber(raw.recorded_ms) ||
    !isReviewDecision(raw.decision) ||
    !isReviewText(raw.reason)
  ) {
    return null;
  }
  const evidence = adaptReviewEvidence(raw.evidence, select, pack);
  if (evidence === null) {
    return null;
  }
  const key = typeof raw.review_key === "string" ? raw.review_key : null;
  return { recorded_ms: raw.recorded_ms, decision: raw.decision, reason: raw.reason, review_key: key, evidence };
}

/**
 * Check a review body for `select` before anything is drawn from it. A body
 * for another market or contract, or with any part the card shows or sends
 * back out of shape, is null, never shown in part. Fields the card never
 * shows are not checked, so a change to one never hides the review.
 */
export function adaptStrategyReview(raw: unknown, select: PaperStatusSelect): StrategyReview | null {
  if (
    !isReviewRaw(raw) ||
    raw.schema_version !== "1" ||
    raw.mode !== "paper" ||
    raw.venue !== select.venue ||
    raw.pair !== select.pair
  ) {
    return null;
  }
  // The pack revision ties the evidence and every decision shown to this run.
  const pack = isReviewText(raw.pack_sha256) ? raw.pack_sha256 : null;
  let evidence: StrategyReviewEvidence | null = null;
  let unavailable: StrategyReview["unavailable"] = null;
  if (raw.status === "compared") {
    if (!isReviewText(raw.review_key) || pack === null) {
      return null;
    }
    evidence = adaptReviewEvidence(raw.evidence, select, pack);
    if (evidence === null) {
      return null;
    }
  } else if (raw.status === "unavailable") {
    const why = raw.unavailable;
    if (!isReviewRaw(why) || !isReviewText(why.code) || !isReviewText(why.message)) {
      return null;
    }
    const refusal = isReviewText(why.refusal_code) ? why.refusal_code : null;
    unavailable = { code: why.code, message: why.message, refusal_code: refusal };
  } else {
    return null;
  }
  const status = STRATEGY_REVIEW_HISTORY.find((known) => known === raw.history_status);
  if (status === undefined) {
    return null;
  }
  const unread = status === "unreadable" || status === "unavailable";
  let history: StrategyReviewEntry[] | null = null;
  if (raw.history !== null || !unread) {
    if (!Array.isArray(raw.history) || unread || pack === null) {
      return null;
    }
    history = [];
    for (const item of raw.history) {
      const entry = adaptReviewEntry(item, select, pack);
      if (entry === null) {
        return null;
      }
      history.push(entry);
    }
  }
  // Shown only while the log is not complete, and then it must say what to do.
  let historyProblem: StrategyReview["history_problem"] = null;
  if (status !== "complete") {
    const problem = raw.history_problem;
    if (!isReviewRaw(problem) || !isReviewText(problem.message)) {
      return null;
    }
    historyProblem = { message: problem.message };
  }
  return {
    venue: select.venue,
    pair: select.pair,
    unavailable,
    evidence,
    review_key: evidence === null ? null : (raw.review_key as string),
    history,
    history_status: status,
    history_problem: historyProblem,
  };
}

/**
 * One review request. A network failure is `no_answer`; a refusal keeps only
 * its status, code and message; a 2xx body `check` rejects is `unverified`.
 * Nothing it sends or receives is logged or stored.
 */
async function askStrategyReview(
  url: string,
  init: RequestInit,
  check: (body: unknown) => StrategyReviewAnswer | null,
): Promise<StrategyReviewAnswer> {
  let response: Response;
  try {
    response = await fetch(url, { credentials: "same-origin", cache: "no-store", redirect: "error", ...init });
  } catch {
    return { kind: "no_answer" };
  }
  const body: unknown = await response.json().catch(() => undefined);
  if (!response.ok) {
    const refusal = isReviewRaw(body) ? body : {};
    return {
      kind: "refused",
      status: response.status,
      code: isReviewText(refusal.code) ? refusal.code : null,
      message: isReviewText(refusal.message) ? refusal.message : null,
    };
  }
  return check(body) ?? { kind: "unverified" };
}

/** GET the review of the paper run on `select`: the evidence now and the decisions recorded. It writes nothing. */
export function readStrategyReview(select: PaperStatusSelect, signal: AbortSignal): Promise<StrategyReviewAnswer> {
  const query = new URLSearchParams({ venue: select.venue, pair: select.pair });
  return askStrategyReview(`${STRATEGY_REVIEW_PATH}?${query.toString()}`, { method: "GET", signal }, (body) => {
    const review = adaptStrategyReview(body, select);
    return review === null ? null : { kind: "review", review, appended: null };
  });
}

/**
 * POST one decision. Only the body carries the reason. The answer counts
 * only when it is this market's review on the same evidence, with this
 * decision and reason last in its history.
 */
export function recordStrategyReview(
  request: StrategyReviewRecord,
  signal: AbortSignal,
): Promise<StrategyReviewAnswer> {
  const select = { venue: request.venue, pair: request.pair };
  const reason = stripReviewReason(request.reason);
  return askStrategyReview(
    STRATEGY_REVIEW_PATH,
    {
      method: "POST",
      signal,
      headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
      body: JSON.stringify({
        venue: request.venue,
        pair: request.pair,
        review_key: request.review_key,
        decision: request.decision,
        reason,
      }),
    },
    (body) => {
      const review = adaptStrategyReview(body, select);
      const appended = isReviewRaw(body) ? body.appended : undefined;
      const last = review?.history?.[review.history.length - 1];
      return review !== null &&
        typeof appended === "boolean" &&
        review.review_key === request.review_key &&
        last?.decision === request.decision &&
        last.review_key === request.review_key &&
        last.reason === reason
        ? { kind: "review", review, appended }
        : null;
    },
  );
}
