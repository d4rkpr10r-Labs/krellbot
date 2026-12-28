import { getCsrf } from "../../session";
import { plainTime } from "../../components/format/timeFormat";

/**
 * How the backtest engine charges fees: the same taker fee on every buy and
 * every sell fill. The costs side-car names it as `fee_model`.
 */
export const RESEARCH_FEE_MODEL_LABEL = "taker, per side";

/** Basis points of slippage the engine applies when a run names none. */
export const RESEARCH_DEFAULT_SLIPPAGE_BPS = 5;

export type RunRequest = {
  datasetPath: string;
  feeBps: number;
  /** Omitted: the engine default (`RESEARCH_DEFAULT_SLIPPAGE_BPS`). */
  slippageBps?: number;
  fromMs: number;
  toMs: number;
  packPath?: string;
  revisionId?: string;
  holdoutFromMs?: number;
  holdoutToMs?: number;
  /** The strategy's market. Omitted: the engine runs the pack's only market. */
  venue?: string;
  pair?: string;
  /**
   * `true` asks to score the strategy's locked holdout: a confirmation run,
   * recorded as a reveal. Anything else sends no confirmation.
   */
  confirmation?: boolean;
};

/** One market a strategy trades: a paper venue and its pair. */
export type PackMarket = {
  venue: string;
  pair: string;
};

export type ResearchJobSummary = {
  id: string;
  state: string;
};

export type StoredResult = {
  fill_model?: unknown;
  legacy_receipt: Record<string, unknown>;
  trace: Array<Record<string, unknown>>;
};

export type ResearchJobSnapshot = {
  id: string;
  state: string;
  error?: { code: string; message: string };
  /** How far the job got, when its runner reports it (members of a batch, phases of a backtest). */
  progress?: { done: number; total: number; unit: string };
};

/** A job's `progress`, or `null` when absent or malformed. */
function readJobProgress(raw: unknown): { done: number; total: number; unit: string } | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const p = raw as Record<string, unknown>;
  const { done, total, unit } = p;
  if (
    typeof done !== "number" ||
    typeof total !== "number" ||
    !Number.isSafeInteger(done) ||
    !Number.isSafeInteger(total) ||
    done < 0 ||
    done > total ||
    typeof unit !== "string" ||
    unit === ""
  ) {
    return null;
  }
  return { done, total, unit };
}

/** One simulated backtest fill leg. Decimal values stay exact strings. */
export type FillLeg = {
  side: "buy" | "sell";
  price: string;
  qty: string;
  fee: string;
  is_stop: boolean;
};

/** Per-bar fills of one research run, keyed by the bar_ts they filled on. */
export type ResearchFills = {
  fills: Record<string, FillLeg[]>;
};

/**
 * The research costs side-car served at `GET /api/v1/jobs/{id}/costs`.
 * Money and returns are exact Decimal text; `null` means the engine could
 * not compute that figure (for example a rerun outside its numeric range,
 * or fills that did not reconcile with the ledger).
 */
export type ResearchCosts = {
  fee_model: string;
  fee_bps: number;
  slippage_bps: number;
  slippage_mult: number;
  starting_cash: string | null;
  fill_count: number | null;
  total_fees: string | null;
  net_return_pct: string | null;
  gross_return_pct: string | null;
  stressed: {
    factor: number;
    fee_bps: number;
    slippage_bps: number;
    slippage_mult: number;
    return_pct: string | null;
  };
};

/**
 * The run identity read from `GET /api/v1/jobs/{id}/run`. `null` means the
 * run never resolved that value (for example every input of the id); it is
 * never a guessed zero.
 */
export type ResearchRunIdentity = {
  /** Hex sha256 over the run's 13 canonical inputs. */
  run_id: string | null;
  /**
   * Distinct packs tried for this strategy on this dataset, failed and
   * cancelled runs included.
   */
  variants_tried: number | null;
};

/**
 * One backtest round trip from `GET /api/v1/jobs/{id}/analytics`. Prices,
 * money and percents stay exact Decimal text; `null` means the trip has no
 * such value (a signal exit has no stop fill), never a guessed zero.
 */
export type ResearchTrade = {
  entry_ts_ms: number;
  exit_ts_ms: number;
  /** Bar closes the position was held through; 0 for a stop on the entry candle. */
  bars_held: number;
  qty: string;
  entry_price: string;
  exit_price: string;
  entry_fee: string;
  exit_fee: string;
  fees: string;
  exit_kind: "stop" | "signal";
  /** The stop the entry signal planned (the trace's `target.stop_price`). */
  planned_stop: string | null;
  /** The realized stop fill, `min(stop, open)` less slippage; null for a signal exit. */
  stop_fill: string | null;
  net_pnl: string;
  return_pct: string;
  mae_price: string;
  mae_pct: string;
  mfe_price: string;
  mfe_pct: string;
};

/** The position still held at the last bar: not a round trip. */
export type ResearchOpenTrade = {
  entry_ts_ms: number;
  bars_held: number;
  qty: string;
  entry_price: string;
  entry_fee: string;
  planned_stop: string | null;
  mae_price: string;
  mae_pct: string;
  mfe_price: string;
  mfe_pct: string;
};

/** An entry whose buy rounded down to zero quantity. */
export type ResearchMissedEntry = {
  ts_ms: number;
  price: string;
};

/** Risk metrics of one backtest; `null` where a figure is undefined. */
export type ResearchRisk = {
  return_count: number;
  bars_per_year: string | null;
  volatility_pct: string | null;
  sharpe: string | null;
  sortino: string | null;
  longest_drawdown: {
    bars: number;
    start_ts_ms: number | null;
    end_ts_ms: number | null;
    recovered: boolean | null;
  };
  trade_count: number | null;
  wins: number | null;
  losses: number | null;
  win_rate_pct: string | null;
  profit_factor: string | null;
  expectancy: string | null;
};

/** A 95% interval for the mean per-round-trip return: normal approximation, z = 1.96. */
export type ResearchMeanInterval = {
  confidence_pct: number;
  z: string;
  method: string;
  low_return_pct: string;
  high_return_pct: string;
};

/**
 * The uncertainty of the per-round-trip return (docs/metrics.md): mean,
 * sample standard deviation and standard error of the closed round trips'
 * `return_pct`, exact Decimal text, `null` where undefined. The interval
 * comes only from 30 round trips on; below that `interval_note` says
 * "too few round trips for an interval (N)". Backtest figures, never market
 * performance.
 */
export type ResearchUncertainty = {
  round_trips: number;
  mean_return_pct: string | null;
  stdev_return_pct: string | null;
  stderr_return_pct: string | null;
  min_round_trips_for_interval: number;
  interval: ResearchMeanInterval | null;
  interval_note: string | null;
};

/**
 * The trade list and risk metrics side-car. `trades`, `open_trade` and
 * `missed_entries` are `null` when the run's fills did not reconcile with
 * its ledger. Backtest figures, never market performance.
 */
export type ResearchAnalytics = {
  basis: string;
  tf: string;
  trades: ResearchTrade[] | null;
  open_trade: ResearchOpenTrade | null;
  missed_entries: ResearchMissedEntry[] | null;
  risk: ResearchRisk;
  /**
   * `null` when the side-car has none (one written before it existed, or a
   * run whose fills did not reconcile) or it is malformed: unavailable,
   * never a guessed figure.
   */
  uncertainty?: ResearchUncertainty | null;
};

/**
 * One bar of `GET /api/v1/jobs/{id}/equity` (ADR 0814), in trace order: its
 * open time in UTC milliseconds, the strategy's equity and the buy-and-hold
 * reference at its close as exact decimal text, and its drawdown from the
 * running high in percent, `null` while that high is at or below 0.
 */
export type TimedEquityRow = [number, string, string, string | null];

/**
 * One UTC month that has a bar. `return_pct` is `null` for a gap month or a
 * month that starts at or below 0: no return, never zero.
 */
export type TimedEquityMonth = {
  month: string;
  partial: boolean;
  gap: boolean;
  return_pct: string | null;
};

/** A backtest's per-bar equity as served. Backtest figures, never market performance. */
export type TimedEquity = {
  job_id: string;
  run_id: string;
  receipt_canonical_sha256: string;
  series_sha256: string;
  rows: TimedEquityRow[];
  months: TimedEquityMonth[];
};

/**
 * What a per-bar equity read found. `unavailable`: the job kept none
 * (`equity_unavailable`, or a 404 that names no code). `unreadable`: its
 * file is damaged or belongs to another run (`equity_unreadable`), or the
 * body is not a series of the job asked for. `missing`: no such job
 * (`not_found`).
 */
export type TimedEquityRead =
  | { status: "loaded"; equity: TimedEquity }
  | { status: "unavailable" | "unreadable" | "missing" };

/**
 * One field where a column's saved revision differs from the open result's
 * (V-09). `value` (this column's) and `this_result` are exact JSON text, or
 * `null` where that pack has no such field; both are left out when either is
 * too long to show.
 */
export type RevisionComparisonDifference = { path: string; value?: string | null; this_result?: string | null };

/**
 * One saved revision's column in a revision comparison (V-09), as the server
 * checked it against its saved revision, run record, receipt and costs
 * record. Figures are the receipt's own digits as exact decimal text.
 * Backtest figures, never market performance.
 */
export type RevisionComparisonColumn = {
  job_id: string;
  revision_id: string;
  /** When the revision was saved, "2026-12-01T00:00:05Z"; `null` when its record cannot be read. */
  saved_at: string | null;
  run_id: string;
  receipt_canonical_sha256: string;
  total_return_pct: string;
  max_drawdown_pct: string;
  exposure_pct: string;
  trade_count: number;
  /** Where its pack differs from the open result's, in path order: the first few. */
  differences: RevisionComparisonDifference[];
  /** Differences past the listed ones. */
  differences_unlisted: number;
};

/** The conditions every column of a revision comparison ran on. */
export type RevisionComparisonConditions = {
  venue: string;
  pair: string;
  tf: string;
  data_manifest_sha256: string;
  from_ms: number | null;
  to_ms: number | null;
  holdout_from_ms: number | null;
  holdout_to_ms: number | null;
  fee_bps: number;
  slippage_bps: number;
  slippage_mult: string;
  engine_version: string;
  first_bar_ms: number;
  last_bar_ms: number;
  bar_count: number;
  starting_cash: string;
};

/** A saved revision with no column, and the code of why (`revision_comparison.py`). */
export type RevisionComparisonLeftOut = { revision_id: string; job_id: string; reason: string };

/**
 * `GET /api/v1/jobs/{id}/revision-comparison`: the open result first, then
 * the other saved revisions of its strategy run on its conditions, in the
 * order they ran, newest first. Nothing is ranked.
 */
export type RevisionComparison = {
  job_id: string;
  strategy_id: string;
  conditions: RevisionComparisonConditions;
  columns: RevisionComparisonColumn[];
  left_out: RevisionComparisonLeftOut[];
  /** Left-out revisions past the listed ones. */
  unlisted: number;
};

/**
 * What a revision comparison read found. `refused`: the open result cannot
 * be compared (409, with the reason's code). `busy`: another comparison is
 * running (429). `missing`: no such job (404). `unreadable`: the body is not
 * a comparison of the job asked for.
 */
export type RevisionComparisonRead =
  | { status: "loaded"; comparison: RevisionComparison }
  | { status: "refused"; reason: string }
  | { status: "busy" | "missing" | "unreadable" };

/** The newest recorded book a depth check may use was recorded at most this long before the bar's open. */
export const RECORDED_DEPTH_MAX_AGE_MS = 15000;

/** One level a recorded depth check took: the book's price, and the part of the order it filled there with its fee. */
export type RecordedDepthLeg = { price: string; quantity: string; fee: string };

/**
 * `GET /api/v1/jobs/{id}/recorded-depth/{bar_ts}` (M-03b, ADR 0715): the
 * first fill a backtest recorded on one bar, walked against the newest order
 * book this workstation recorded at or before that bar's open, at most
 * `RECORDED_DEPTH_MAX_AGE_MS` earlier, on the run's exact venue and pair. One
 * isolated order against one recorded book: nothing is written, and it is
 * never evidence of a real fill. Amounts are exact decimal text.
 */
export type RecordedDepth = {
  job_id: string;
  bar_ts: number;
  venue: string;
  pair: string;
  /** The run's own fee rate, in basis points. */
  fee_bps: number;
  run_id: string;
  receipt_canonical_sha256: string;
  /** The fill the run recorded, as its fills record states it. */
  order: { side: "buy" | "sell"; quantity: string; price: string };
  /** A stop later on the same bar, which is never checked. */
  stop_excluded: boolean;
  /** `unknown`: `reason` says why, and nothing was walked. */
  status: "compared" | "unknown";
  reason: string | null;
  /**
   * The book used, or for `stale` the newest one, which was too old. Only a
   * book that was used says whether the recorder cut it to its best 50
   * levels (`truncated`) and has a digest.
   */
  book: {
    sequence: number;
    observed_ms: number;
    age_ms: number;
    truncated: boolean | null;
    book_sha256: string | null;
  } | null;
  fill: {
    status: "filled" | "partial" | "unfilled";
    requested: string;
    filled: string;
    remaining: string;
    unfilled_because: "end_of_recorded_depth" | null;
    fee: string;
    notional: string;
    legs: RecordedDepthLeg[];
  } | null;
  /** The volume the order left on the side of the book it took. */
  unused: string | null;
};

/**
 * What a recorded depth read found. `refused`: this bar's fill cannot be
 * checked (409, with the reason's code). `missing`: no such job (404).
 * `unreadable`: the body is not a check of the bar asked for, or its amounts
 * do not add up.
 */
export type RecordedDepthRead =
  | { status: "loaded"; depth: RecordedDepth }
  | { status: "refused"; reason: string }
  | { status: "missing" | "unreadable" };

/**
 * `GET /api/v1/jobs/{id}/label`: whether the run is development or a
 * recorded confirmation (M29.7), derived by the server from the run record.
 */
export type ResearchRunLabel = {
  /** E.g. "development" or "confirmation — holdout revealed 2 times". */
  label: string;
  /**
   * A batch's member labels, by index; `null` for a member that never ran.
   * `null` for a job that is not a batch.
   */
  members: Array<string | null> | null;
};

/** At most this many missing bar stamps travel with a coverage manifest. */
const COVERAGE_MISSING_SAMPLE = 20;

/**
 * The coverage of a run's scored window, read from
 * `GET /api/v1/jobs/{id}/coverage`. Missing bars are counted over distinct
 * timestamps on the timeframe grid, so a duplicate never hides a gap.
 */
export type ResearchCoverage = {
  label: "complete" | "incomplete";
  /** Where the candles came from, e.g. "user CSV — venue not verified". */
  source_kind: string;
  /** The timeframe whose grid the bars are counted on, e.g. "1h". */
  tf: string;
  first_bar_ms: number;
  last_bar_ms: number;
  /** Candles scored, duplicates included. */
  bar_count: number;
  expected_bars: number;
  missing_count: number;
  /** The first missing bar stamps (epoch ms), at most 20. */
  missing_first: number[];
  /** Scored bars whose stamp is off the timeframe grid; they fill no slot. */
  off_grid_count: number;
  duplicate_count: number;
  /**
   * Dataset rows between the window's first and last bar that did not
   * parse; `null` for fetched candles, which have no rows.
   */
  dropped_rows: number | null;
};

/** One recorded reveal of a locked holdout: a confirmation run, never a score. */
export type HoldoutReveal = {
  /** The running count: 1 for the first confirmation run. */
  count: number;
  revealed_at: string;
  revealed_by: string;
  job_id: string;
  run_id: string | null;
};

/** The holdout locked for one strategy on one market and timeframe. */
export type HoldoutLock = {
  venue: string;
  pair: string;
  tf: string;
  holdout_from_ms: number;
  holdout_to_ms: number;
  locked_at: string;
  reveal_count: number;
  /** The same count as the confirmation jobs' own records keep it. */
  job_record_reveal_count: number;
  reveals: HoldoutReveal[];
};

/** `GET /api/v1/research/holdout-locks/{strategy_id}`. */
export type HoldoutLocks = {
  strategy_id: string;
  locks: HoldoutLock[];
  /**
   * True when the lock file shows fewer reveals than the confirmation jobs
   * recorded, or no lock for a market they revealed. It only warns: no run
   * is refused for it, and a lock never revealed has no copy to compare.
   */
  reveals_missing: boolean;
};

/** The server cannot read the holdout lock file, so it refuses every research run. */
export const HOLDOUT_LOCKS_UNREADABLE = "unreadable";

export type HoldoutLocksRead = HoldoutLocks | typeof HOLDOUT_LOCKS_UNREADABLE | null;

/** A read the server answered with an error status; `code` is its body's code, when it named one. */
export class ResearchReadFailed extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, code: string | null) {
    super(`request failed: ${status}`);
    this.status = status;
    this.code = code;
  }
}

/** The server refused to export a result's exact window (ADR 0718); `message` is its fixed words, with a next step. */
export class WindowExportRefused extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

export type ResearchClient = {
  submitRun(request: RunRequest): Promise<ResearchJobSummary>;
  cancelJob(jobId: string): Promise<void>;
  getResult(jobId: string): Promise<StoredResult | null>;
  getJob(jobId: string): Promise<ResearchJobSnapshot | null>;
  getResultDownload(jobId: string): Promise<Response>;
  /**
   * A saved backtest's receipt with the exact window its run scored, as a
   * download (ADR 0718); the canonical receipt is `getResultDownload`.
   * Throws `WindowExportRefused` with the server's words when it refuses, and
   * an `Error` for any other failure.
   */
  getWindowDownload?(jobId: string): Promise<Response>;
  /** Null when the run recorded no fills (404) or the body is malformed. */
  getFills?(jobId: string): Promise<ResearchFills | null>;
  /** `null` when the job has no cost side-car (404) or it is malformed. */
  getCosts?(jobId: string): Promise<ResearchCosts | null>;
  /** `null` when the job has no run record (404) or the body is malformed. */
  getRun?(jobId: string): Promise<ResearchRunIdentity | null>;
  /**
   * A finished backtest's per-bar equity (ADR 0814), read only on request.
   * Says why there is none rather than `null`; `signal` drops a read that
   * is no longer wanted. Throws for any other failed read.
   */
  getTimedEquity?(jobId: string, signal?: AbortSignal): Promise<TimedEquityRead>;
  /**
   * The saved revisions of a finished backtest's strategy side by side on its
   * conditions (V-09), read only on request. Says why there is none rather
   * than `null`; `signal` drops a read that is no longer wanted. Throws for
   * any other failed read.
   */
  getRevisionComparison?(jobId: string, signal?: AbortSignal): Promise<RevisionComparisonRead>;
  /**
   * One bar's first fill beside the order book recorded at that bar's open
   * (M-03b), read only on request. Says why there is none rather than
   * `null`; `signal` drops a read that is no longer wanted. Throws for any
   * other failed read.
   */
  getRecordedDepth?(jobId: string, barTs: number, signal?: AbortSignal): Promise<RecordedDepthRead>;
  /** `null` when the job has no analytics side-car (404) or it is malformed. */
  getAnalytics?(jobId: string): Promise<ResearchAnalytics | null>;
  /** `null` when the job has no run record to label yet (404) or the body is malformed. */
  getRunLabel?(jobId: string): Promise<ResearchRunLabel | null>;
  /** `null` when the job has no coverage manifest (404) or the body is malformed. */
  getCoverage?(jobId: string): Promise<ResearchCoverage | null>;
  /** Submit a research.batch job: one strategy over fixed windows. */
  submitBatch?(request: BatchRunRequest): Promise<ResearchJobSummary>;
  /** `null` when the job is not a batch, has no batch file (404) or the body is malformed. */
  getBatch?(jobId: string): Promise<ResearchBatch | null>;
  /** Submit a research.sweep job: the pack's declared grid crossed with cost scenarios. */
  submitSweep?(request: SweepRunRequest): Promise<ResearchJobSummary>;
  /** `null` when the job is not a sweep, has no trials on record (404) or the body is malformed. */
  getSweep?(jobId: string): Promise<ResearchSweep | null>;
  /** Submit a research.walk_forward job: rolling in-sample / out-of-sample folds over the sweep's grid. */
  submitWalkForward?(request: WalkForwardRunRequest): Promise<ResearchJobSummary>;
  /** `null` when the job is not a walk-forward, has no folds on record (404) or the body is malformed. */
  getWalkForward?(jobId: string): Promise<ResearchWalkForward | null>;
  /** Submit a research.portfolio job: saved revisions in declared order on one shared balance. */
  submitPortfolio?(request: PortfolioRunRequest): Promise<ResearchJobSummary>;
  /** `null` when the job is not a portfolio, has no record (404) or the body is malformed. */
  getPortfolio?(jobId: string): Promise<ResearchPortfolio | null>;
  /** The markets of a saved revision's pack; `null` when they cannot be read. */
  getPackMarkets?(revisionId: string): Promise<PackMarket[] | null>;
  /** A saved revision's strategy id (its pack's `id`); `null` when it cannot be read. */
  getStrategyId?(revisionId: string): Promise<string | null>;
  /**
   * A strategy's locked holdouts and their reveals; `HOLDOUT_LOCKS_UNREADABLE`
   * when the server cannot read the lock file (every run is then refused);
   * `null` when unavailable or malformed.
   */
  getHoldoutLocks?(strategyId: string): Promise<HoldoutLocksRead>;
};

/** The markets named in a saved revision's body, or `null` when it names none. */
export function readPackMarkets(raw: unknown): PackMarket[] | null {
  if (raw === null || typeof raw !== "object") {
    return null;
  }
  const pack = (raw as { pack?: unknown }).pack;
  if (pack === null || typeof pack !== "object") {
    return null;
  }
  const markets = (pack as { markets?: unknown }).markets;
  if (!Array.isArray(markets)) {
    return null;
  }
  const out: PackMarket[] = [];
  for (const item of markets) {
    const m = item as { venue?: unknown; pair?: unknown } | null;
    if (
      m !== null &&
      typeof m === "object" &&
      typeof m.venue === "string" &&
      m.venue !== "" &&
      typeof m.pair === "string" &&
      m.pair !== ""
    ) {
      out.push({ venue: m.venue, pair: m.pair });
    }
  }
  return out.length > 0 ? out : null;
}

const DECIMAL_TEXT = /^-?\d+(\.\d+)?$/;
const SHA256_HEX = /^[0-9a-f]{64}$/;
// A pack id as the pack schema writes it.
const STRATEGY_ID = /^[a-z0-9][a-z0-9-]{0,31}$/;

/** A saved revision's strategy id (its pack's `id`), or `null` when it names none. */
export function readPackStrategyId(raw: unknown): string | null {
  if (raw === null || typeof raw !== "object") {
    return null;
  }
  const pack = (raw as { pack?: unknown }).pack;
  if (pack === null || typeof pack !== "object") {
    return null;
  }
  const id = (pack as { id?: unknown }).id;
  return typeof id === "string" && STRATEGY_ID.test(id) ? id : null;
}

function readText(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

function readStamp(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) ? value : null;
}

function readHoldoutReveal(raw: unknown, count: number): HoldoutReveal | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const r = raw as Record<string, unknown>;
  const revealedAt = readText(r.revealed_at);
  const revealedBy = readText(r.revealed_by);
  const jobId = readText(r.job_id);
  const runId = r.run_id;
  if (
    r.count !== count ||
    revealedAt === null ||
    revealedBy === null ||
    jobId === null ||
    !(runId === null || (typeof runId === "string" && SHA256_HEX.test(runId)))
  ) {
    return null;
  }
  return { count, revealed_at: revealedAt, revealed_by: revealedBy, job_id: jobId, run_id: runId };
}

function readHoldoutLock(raw: unknown): HoldoutLock | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const l = raw as Record<string, unknown>;
  const venue = readText(l.venue);
  const pair = readText(l.pair);
  const tf = readText(l.tf);
  const from = readStamp(l.holdout_from_ms);
  const to = readStamp(l.holdout_to_ms);
  const lockedAt = readText(l.locked_at);
  const revealCount = readCount(l.reveal_count);
  const onJobs = readCount(l.job_record_reveal_count);
  if (
    venue === null ||
    pair === null ||
    tf === null ||
    from === null ||
    to === null ||
    lockedAt === null ||
    revealCount === null ||
    onJobs === null ||
    !Array.isArray(l.reveals) ||
    l.reveals.length !== revealCount
  ) {
    return null;
  }
  const reveals: HoldoutReveal[] = [];
  for (const [index, item] of l.reveals.entries()) {
    const reveal = readHoldoutReveal(item, index + 1);
    if (reveal === null) {
      return null;
    }
    reveals.push(reveal);
  }
  return {
    venue,
    pair,
    tf,
    holdout_from_ms: from,
    holdout_to_ms: to,
    locked_at: lockedAt,
    reveal_count: revealCount,
    job_record_reveal_count: onJobs,
    reveals,
  };
}

/**
 * Validate a holdout-locks body. A missing, wrong-typed or inconsistent field
 * makes the whole answer unavailable rather than showing an invented count.
 */
export function readHoldoutLocks(raw: unknown): HoldoutLocks | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const obj = raw as Record<string, unknown>;
  const strategyId = readText(obj.strategy_id);
  if (strategyId === null || !Array.isArray(obj.locks) || typeof obj.reveals_missing !== "boolean") {
    return null;
  }
  const locks: HoldoutLock[] = [];
  for (const item of obj.locks) {
    const lock = readHoldoutLock(item);
    if (lock === null) {
      return null;
    }
    locks.push(lock);
  }
  return { strategy_id: strategyId, locks, reveals_missing: obj.reveals_missing };
}

/** "Revealed 1 time", "Revealed 3 times". */
export function holdoutRevealWords(count: number): string {
  return `Revealed ${count} ${count === 1 ? "time" : "times"}`;
}

/**
 * Validate a run-record body. A wrong-typed field makes the whole identity
 * unavailable rather than showing an invented id or count.
 */
export function readResearchRunIdentity(raw: unknown): ResearchRunIdentity | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const obj = raw as Record<string, unknown>;
  const run = obj.run;
  if (run === null || typeof run !== "object" || Array.isArray(run)) {
    return null;
  }
  const runId = (run as Record<string, unknown>).run_id;
  if (runId !== null && !(typeof runId === "string" && SHA256_HEX.test(runId))) {
    return null;
  }
  const variants = obj.variants_tried;
  if (
    variants !== null &&
    !(typeof variants === "number" && Number.isSafeInteger(variants) && variants >= 0)
  ) {
    return null;
  }
  return { run_id: runId, variants_tried: variants };
}

function readCount(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

/**
 * Validate a coverage body. A missing, wrong-typed or inconsistent field
 * makes the whole manifest unavailable rather than showing an invented
 * count.
 */
export function readResearchCoverage(raw: unknown): ResearchCoverage | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const coverage = (raw as Record<string, unknown>).coverage;
  if (coverage === null || typeof coverage !== "object" || Array.isArray(coverage)) {
    return null;
  }
  const c = coverage as Record<string, unknown>;
  const label = c.label;
  const firstBar = readCount(c.first_bar_ms);
  const lastBar = readCount(c.last_bar_ms);
  const barCount = readCount(c.bar_count);
  const expected = readCount(c.expected_bars);
  const missing = readCount(c.missing_count);
  const offGrid = readCount(c.off_grid_count);
  const duplicates = readCount(c.duplicate_count);
  const dropped = c.dropped_rows === null ? null : readCount(c.dropped_rows);
  const missingFirst = Array.isArray(c.missing_first) ? c.missing_first.map(readCount) : null;
  if (
    (label !== "complete" && label !== "incomplete") ||
    typeof c.source_kind !== "string" ||
    c.source_kind === "" ||
    typeof c.tf !== "string" ||
    c.tf === "" ||
    firstBar === null ||
    lastBar === null ||
    barCount === null ||
    expected === null ||
    missing === null ||
    offGrid === null ||
    duplicates === null ||
    (dropped === null && c.dropped_rows !== null) ||
    missingFirst === null ||
    missingFirst.some((ts) => ts === null) ||
    missing > expected ||
    missingFirst.length !== Math.min(missing, COVERAGE_MISSING_SAMPLE) ||
    (label === "complete") !== (missing === 0 && offGrid === 0)
  ) {
    return null;
  }
  return {
    label,
    source_kind: c.source_kind,
    tf: c.tf,
    first_bar_ms: firstBar,
    last_bar_ms: lastBar,
    bar_count: barCount,
    expected_bars: expected,
    missing_count: missing,
    missing_first: missingFirst as number[],
    off_grid_count: offGrid,
    duplicate_count: duplicates,
    dropped_rows: dropped,
  };
}

function countWords(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/**
 * The one coverage line the provenance strip shows: bars present against
 * the bars the window should hold, then only what is wrong with them (the
 * first missing bar in plain time, bars off the timeframe grid, duplicate
 * stamps, rows in the window that did not parse), and where the candles
 * came from.
 */
export function researchCoverageLine(coverage: ResearchCoverage): string {
  const present = coverage.expected_bars - coverage.missing_count;
  const parts = [
    `${coverage.label === "complete" ? "Complete" : "Incomplete"}: ${present} of ${coverage.expected_bars} expected bars`,
  ];
  if (coverage.missing_count > 0 && coverage.missing_first.length > 0) {
    parts.push(`${coverage.missing_count} missing, first ${plainTime(coverage.missing_first[0]).text}`);
  }
  if (coverage.off_grid_count > 0) {
    parts.push(`${countWords(coverage.off_grid_count, "bar", "bars")} off the ${coverage.tf} grid`);
  }
  if (coverage.duplicate_count > 0) {
    parts.push(countWords(coverage.duplicate_count, "duplicate timestamp", "duplicate timestamps"));
  }
  if (coverage.dropped_rows !== null && coverage.dropped_rows > 0) {
    parts.push(`${countWords(coverage.dropped_rows, "row", "rows")} did not parse`);
  }
  parts.push(coverage.source_kind);
  return parts.join(" · ");
}

/** The listed missing bars in plain local time, each with its exact ISO stamp. */
export function researchCoverageMissingBars(
  coverage: ResearchCoverage,
): Array<{ text: string; iso: string }> {
  const out: Array<{ text: string; iso: string }> = [];
  for (const ms of coverage.missing_first) {
    const time = plainTime(ms);
    if (time.iso !== null) {
      out.push({ text: time.text, iso: time.iso });
    }
  }
  return out;
}

/** The exact stamps of the listed missing bars, for a `title`; `undefined` when none are missing. */
export function researchCoverageMissingTitle(coverage: ResearchCoverage): string | undefined {
  const stamps = coverage.missing_first
    .map((ms) => plainTime(ms).iso)
    .filter((iso): iso is string => iso !== null);
  if (stamps.length === 0) {
    return undefined;
  }
  const more = coverage.missing_count - stamps.length;
  return `First missing bars (UTC): ${stamps.join(", ")}${more > 0 ? `, and ${more} more` : ""}`;
}

/** At most this many members run in one research batch. */
export const RESEARCH_BATCH_MAX_MEMBERS = 8;
/** The research venues a batch member may name. */
export const RESEARCH_BATCH_VENUES: readonly string[] = ["kraken", "coinbase"];

/** One fixed window of a batch, sent as a member of `POST /api/v1/research/jobs`. */
export type BatchMemberRequest = {
  datasetPath: string;
  fromMs: number;
  toMs: number;
  venue: string;
  pair: string;
  timeframe: string;
};

/** A research.batch request: what every member shares, and the members. */
export type BatchRunRequest = {
  feeBps: number;
  slippageBps?: number;
  packPath?: string;
  revisionId?: string;
  holdoutFromMs?: number;
  holdoutToMs?: number;
  members: BatchMemberRequest[];
};

export type ResearchBatchMemberStatus = "ok" | "refused" | "not_run";

/** One member as `GET /api/v1/jobs/{id}/batch` records it. */
export type ResearchBatchMember = {
  index: number;
  /** The catalog id it named; `null` when it named a CSV path (never echoed). */
  dataset_id: string | null;
  venue: string;
  pair: string;
  timeframe: string;
  from_ms: number;
  to_ms: number;
  status: ResearchBatchMemberStatus;
  /** The refusal code of a refused member. */
  code: string | null;
  /** Fixed words for that code. */
  message: string | null;
  /** The member's receipt, exactly as stored; `null` unless it was scored. */
  receipt: Record<string, unknown> | null;
  /** Its run id (M29.1); `null` when the run never resolved every input. */
  run_id: string | null;
  /** Its window's coverage (M29.2); `null` when unresolved or malformed. */
  coverage: ResearchCoverage | null;
};

/** A research batch: the job's state now, and every member. */
export type ResearchBatch = {
  fill_models?: unknown[];
  state: string;
  basis: string;
  /** Honesty labels the engine sent, e.g. "simulated". */
  labels: string[];
  members: ResearchBatchMember[];
};

const BATCH_MEMBER_STATUSES: readonly string[] = ["ok", "refused", "not_run"];

function readBatchMember(raw: unknown, position: number): ResearchBatchMember | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const m = raw as Record<string, unknown>;
  const fromMs = m.from_ms;
  const toMs = m.to_ms;
  const status = m.status;
  const receipt = m.receipt;
  const run = m.run;
  if (
    m.index !== position ||
    typeof m.venue !== "string" ||
    typeof m.pair !== "string" ||
    typeof m.timeframe !== "string" ||
    typeof fromMs !== "number" ||
    !Number.isSafeInteger(fromMs) ||
    typeof toMs !== "number" ||
    !Number.isSafeInteger(toMs) ||
    typeof status !== "string" ||
    !BATCH_MEMBER_STATUSES.includes(status) ||
    (m.dataset_id !== null && typeof m.dataset_id !== "string") ||
    (m.code !== null && typeof m.code !== "string") ||
    (m.message !== null && typeof m.message !== "string") ||
    (receipt !== null && (typeof receipt !== "object" || Array.isArray(receipt))) ||
    (status === "ok") !== (receipt !== null) ||
    (run !== null && (typeof run !== "object" || Array.isArray(run)))
  ) {
    return null;
  }
  const runId = run === null ? null : (run as Record<string, unknown>).run_id;
  return {
    index: position,
    dataset_id: m.dataset_id as string | null,
    venue: m.venue,
    pair: m.pair,
    timeframe: m.timeframe,
    from_ms: fromMs,
    to_ms: toMs,
    status: status as ResearchBatchMemberStatus,
    code: m.code as string | null,
    message: m.message as string | null,
    receipt: receipt as Record<string, unknown> | null,
    // A run id that is not a sha256 reads unavailable, never shown as one.
    run_id: typeof runId === "string" && SHA256_HEX.test(runId) ? runId : null,
    coverage: m.coverage === null ? null : readResearchCoverage({ coverage: m.coverage }),
  };
}

/**
 * Validate a batch body. A malformed member makes the whole batch
 * unavailable rather than a row that invents or drops a member; a malformed
 * coverage reads unavailable on its own row.
 */
export function readResearchBatch(raw: unknown): ResearchBatch | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const obj = raw as Record<string, unknown>;
  const batch = obj.batch;
  if (typeof obj.state !== "string" || batch === null || typeof batch !== "object" || Array.isArray(batch)) {
    return null;
  }
  const b = batch as Record<string, unknown>;
  if (
    typeof b.basis !== "string" ||
    !Array.isArray(b.labels) ||
    !b.labels.every((label) => typeof label === "string") ||
    !Array.isArray(b.members) ||
    b.members.length === 0 ||
    b.members.length > RESEARCH_BATCH_MAX_MEMBERS
  ) {
    return null;
  }
  const members: ResearchBatchMember[] = [];
  for (const [position, rawMember] of b.members.entries()) {
    const member = readBatchMember(rawMember, position);
    if (member === null) {
      return null;
    }
    members.push(member);
  }
  return { state: obj.state, basis: b.basis, labels: b.labels as string[], members };
}

// ---------------------------------------------------------------------------
// Parameter and cost sweep (F24)
// ---------------------------------------------------------------------------

/** At most this many trials (declared variants times cost scenarios) run in one sweep. */
export const RESEARCH_SWEEP_MAX_TRIALS = 64;
/** At most this many cost scenarios cross a sweep's grid. */
export const RESEARCH_SWEEP_MAX_COST_SCENARIOS = 9;
/** A cost scenario's fee and slippage, each in whole basis points, at most this. */
export const RESEARCH_SWEEP_MAX_SCENARIO_BPS = 1000;
/** The receipt metrics a sweep can pick its best trial by, and which way is better. */
export const RESEARCH_SWEEP_SELECTION_METRICS: ReadonlyArray<{
  key: string;
  label: string;
  direction: "higher" | "lower";
  percent: boolean;
}> = [
  { key: "total_return_pct", label: "Total return", direction: "higher", percent: true },
  { key: "cagr_pct", label: "CAGR", direction: "higher", percent: true },
  { key: "max_drawdown_pct", label: "Max drawdown", direction: "lower", percent: true },
  { key: "return_to_dd", label: "Return to drawdown", direction: "higher", percent: false },
];

/** One `{fee_bps, slippage_bps}` pair the sweep's grid is crossed with. */
export type SweepCostScenario = { feeBps: number; slippageBps: number };

/** A research.sweep request: the setup's strategy, data, window and holdout, and the sweep's own fields. */
export type SweepRunRequest = {
  optimizer?: { model: "gp_ucb_v1"; budget: number };
  selectionMetric: string;
  datasetPath: string;
  /** Without scenarios the sweep runs at these costs (the engine's default slippage when unset). */
  feeBps?: number;
  slippageBps?: number;
  costScenarios?: SweepCostScenario[];
  packPath?: string;
  revisionId?: string;
  venue?: string;
  pair?: string;
  fromMs?: number;
  toMs?: number;
  holdoutFromMs?: number;
  holdoutToMs?: number;
};

export type ResearchSweepTrialState = "succeeded" | "failed" | "cancelled" | "not_run";

/** A trial as the sweep's selection views name it. */
export type ResearchSweepRef = {
  trial_id: string;
  parameters: Record<string, number>;
  cost_scenario: number;
  state: string;
  /** The trial's value of the selection metric; `null` when it has none. */
  metric_value: number | null;
  run_id: string | null;
};

export type ResearchSweepTrial = {
  trial_id: string;
  index: number;
  parameters: Record<string, number>;
  cost_scenario: number;
  fee_bps: number | null;
  slippage_bps: number | null;
  state: ResearchSweepTrialState;
  code: string | null;
  message: string | null;
  run_id: string | null;
  /** Development or confirmation, as the server derived it from the trial's run record. */
  label: string | null;
  /** The trial's value of the selection metric, from its receipt metrics; `null` when it has none. */
  metric_value: number | null;
};

export type ResearchSweepParameter = { path: string; type: string; values: number[] };
export type ResearchSweepScenario = { index: number; fee_bps: number | null; slippage_bps: number | null };
export type ResearchSweepNeighbour = {
  path: string;
  best_value: number;
  lower: (ResearchSweepRef & { value: number }) | null;
  higher: (ResearchSweepRef & { value: number }) | null;
};
export type ResearchSweepHoldout = {
  status: string;
  code: string | null;
  message: string | null;
  trial_id: string | null;
  window: { from_ms: number; to_ms: number } | null;
  run_id: string | null;
  label: string | null;
  /** The holdout run's value of the selection metric; `null` unless it was scored. */
  metric_value: number | null;
};

/** A research sweep: the job's state now, every trial, and what the sweep chose. */
export type ResearchSweep = {
  fill_models?: unknown[];
  optimizer?: {
    model: "gp_ucb_v1";
    budget: number;
    candidates: number;
    proposals: Array<{ trial_id: string; prior_scores: number; mean: string; spread: string; upper_bound: string }>;
  };
  state: string;
  basis: string;
  /** Honesty labels the engine sent, e.g. "simulated". */
  labels: string[];
  selection: { metric: string; direction: "higher" | "lower"; cost_scenario: number; rule: string };
  parameters: ResearchSweepParameter[];
  cost_scenarios: ResearchSweepScenario[];
  complete: boolean;
  trial_count: number;
  best: ResearchSweepRef | null;
  neighbours: ResearchSweepNeighbour[];
  best_by_cost_scenario: Array<ResearchSweepScenario & { best: ResearchSweepRef | null }>;
  holdout: ResearchSweepHoldout | null;
  trials: ResearchSweepTrial[];
  /**
   * Plain words for a job state the record would otherwise contradict (a
   * cancel that came after the holdout was scored); `null` otherwise.
   */
  note: string | null;
};

/** A sweep the API refused before any job existed, with its code and the server's fixed words. */
export class SweepRefused extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

const SWEEP_TRIAL_STATES: readonly string[] = ["succeeded", "failed", "cancelled", "not_run"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function readSweepRunId(value: unknown): string | null {
  // A run id that is not a sha256 reads unavailable, never shown as one.
  return typeof value === "string" && SHA256_HEX.test(value) ? value : null;
}

function readSweepParameters(value: unknown): Record<string, number> | null {
  if (!isRecord(value)) {
    return null;
  }
  const out: Record<string, number> = {};
  for (const [path, number] of Object.entries(value)) {
    if (typeof number !== "number" || !Number.isFinite(number)) {
      return null;
    }
    out[path] = number;
  }
  return out;
}

function readOptionalBps(value: unknown): number | null | undefined {
  if (value === null) {
    return null;
  }
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}

function readSweepRef(value: unknown): ResearchSweepRef | null | undefined {
  if (value === null) {
    return null;
  }
  if (!isRecord(value)) {
    return undefined;
  }
  const parameters = readSweepParameters(value.parameters);
  if (
    typeof value.trial_id !== "string" ||
    parameters === null ||
    typeof value.cost_scenario !== "number" ||
    !Number.isSafeInteger(value.cost_scenario) ||
    typeof value.state !== "string" ||
    (value.metric_value !== null && readFiniteNumber(value.metric_value) === null)
  ) {
    return undefined;
  }
  return {
    trial_id: value.trial_id,
    parameters,
    cost_scenario: value.cost_scenario,
    state: value.state,
    metric_value: value.metric_value as number | null,
    run_id: readSweepRunId(value.run_id),
  };
}

function readSweepNeighbourSide(value: unknown): (ResearchSweepRef & { value: number }) | null | undefined {
  const ref = readSweepRef(value);
  if (ref === null || ref === undefined) {
    return ref;
  }
  const stepValue = (value as Record<string, unknown>).value;
  return typeof stepValue === "number" && Number.isFinite(stepValue) ? { ...ref, value: stepValue } : undefined;
}

function readSweepScenario(value: unknown, position: number): ResearchSweepScenario | null {
  if (!isRecord(value) || value.index !== position) {
    return null;
  }
  const fee = readOptionalBps(value.fee_bps);
  const slippage = readOptionalBps(value.slippage_bps);
  if (fee === undefined || slippage === undefined) {
    return null;
  }
  return { index: position, fee_bps: fee, slippage_bps: slippage };
}

function readSweepTrial(value: unknown, position: number, metric: string): ResearchSweepTrial | null {
  if (!isRecord(value) || value.index !== position) {
    return null;
  }
  const parameters = readSweepParameters(value.parameters);
  const fee = readOptionalBps(value.fee_bps);
  const slippage = readOptionalBps(value.slippage_bps);
  const state = value.state;
  const metrics = value.metrics;
  const run = value.run;
  if (
    typeof value.trial_id !== "string" ||
    parameters === null ||
    typeof value.cost_scenario !== "number" ||
    !Number.isSafeInteger(value.cost_scenario) ||
    fee === undefined ||
    slippage === undefined ||
    typeof state !== "string" ||
    !SWEEP_TRIAL_STATES.includes(state) ||
    (value.code !== null && typeof value.code !== "string") ||
    (value.message !== null && typeof value.message !== "string") ||
    (value.label !== null && typeof value.label !== "string") ||
    (metrics !== null && !isRecord(metrics)) ||
    (state === "succeeded") !== (metrics !== null) ||
    (run !== null && !isRecord(run))
  ) {
    return null;
  }
  return {
    trial_id: value.trial_id,
    index: position,
    parameters,
    cost_scenario: value.cost_scenario,
    fee_bps: fee,
    slippage_bps: slippage,
    state: state as ResearchSweepTrialState,
    code: value.code as string | null,
    message: value.message as string | null,
    run_id: readSweepRunId(value.run_id),
    label: value.label as string | null,
    metric_value: metrics === null ? null : readFiniteNumber((metrics as Record<string, unknown>)[metric]),
  };
}

function readSweepHoldout(value: unknown, metric: string): ResearchSweepHoldout | null | undefined {
  if (value === null) {
    return null;
  }
  if (!isRecord(value) || typeof value.status !== "string") {
    return undefined;
  }
  const window = value.window;
  let readWindow: { from_ms: number; to_ms: number } | null = null;
  if (window !== null) {
    if (
      !isRecord(window) ||
      typeof window.from_ms !== "number" ||
      !Number.isSafeInteger(window.from_ms) ||
      typeof window.to_ms !== "number" ||
      !Number.isSafeInteger(window.to_ms)
    ) {
      return undefined;
    }
    readWindow = { from_ms: window.from_ms, to_ms: window.to_ms };
  }
  if (
    (value.code !== null && typeof value.code !== "string") ||
    (value.message !== null && typeof value.message !== "string") ||
    (value.trial_id !== null && typeof value.trial_id !== "string") ||
    (value.label !== null && typeof value.label !== "string") ||
    (value.metrics !== null && !isRecord(value.metrics))
  ) {
    return undefined;
  }
  return {
    status: value.status,
    code: value.code as string | null,
    message: value.message as string | null,
    trial_id: value.trial_id as string | null,
    window: readWindow,
    run_id: readSweepRunId(value.run_id),
    label: value.label as string | null,
    metric_value: isRecord(value.metrics) ? readFiniteNumber(value.metrics[metric]) : null,
  };
}

const OPTIMIZER_MODEL = "gp_ucb_v1";
// A search's own holdout entries, in the server's fixed words (bayesian_sweep.py): no lock for its market
// when it ended (the full sweep's no-lock status and code), or a lock that covered no bars a succeeded
// trial scored.
const OPTIMIZER_HOLDOUT_ENTRIES: ReadonlyArray<{ status: string; code: string; message: string }> = [
  {
    status: "no_lock",
    code: "holdout_not_locked",
    message:
      "No holdout is locked for this strategy on this market. Bayesian search never scores a holdout and " +
      "records no reveal. Every trial here is in-sample.",
  },
  {
    status: "not_scored",
    code: "optimizer_development_only",
    message:
      "A holdout is locked for this strategy on this market. Bayesian search chose its variants from " +
      "development results, so it never scores the holdout and records no reveal. When the search ended, " +
      "the lock covered no bars scored by a trial that succeeded.",
  },
];
// The full sweep's refusals, in its words: a lock file that can't be read when the search ended; and, once
// a trial has succeeded, a lock over bars a trial scored, or over bars that can't be known.
const OPTIMIZER_UNREADABLE_CODE = "holdout_locks_unreadable";
const OPTIMIZER_SCORED_CODE = "best_trial_scored_holdout";
// What the server writes: fixed scale, 12 places for the estimate and spread, 13 for the bound.
const OPTIMIZER_ESTIMATE = /^-?\d+\.\d{12}$/;
const OPTIMIZER_SPREAD = /^\d+\.\d{12}$/;
const OPTIMIZER_BOUND = /^-?\d+\.\d{13}$/;
const OPTIMIZER_NEGATIVE_ZERO = /^-0\.0+$/;
const OPTIMIZER_PRIOR_SPREAD = 10n ** 12n;

function readOptimizerCount(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 1 && value <= RESEARCH_SWEEP_MAX_TRIALS
    ? value
    : null;
}

function readOptimizerFigure(value: unknown, pattern: RegExp): bigint | null {
  if (typeof value !== "string" || !pattern.test(value) || OPTIMIZER_NEGATIVE_ZERO.test(value)) {
    return null;
  }
  return BigInt(value.replace(".", ""));
}

/**
 * Validate a Bayesian search's record against the sweep it steered
 * (ADR 0712). Each proposal is one variant of the declared grid, never
 * proposed twice, with its trials at every cost scenario in run order; its
 * prior-score count is the earlier proposals that scored; its figures are at
 * the server's fixed scale and its bound is exactly mean + 1.5 x spread,
 * and a proposal no earlier score informed is the flat prior. The best, its
 * neighbours and the best per cost scenario are trials the search ran. The
 * search never scores the holdout. Its entry is written in the save that
 * ends the search, so a finished search has one; it is a search's no-lock or
 * development entry in the server's words, the full sweep's refusal of a
 * lock file it cannot read or, once a trial has succeeded, its refusal of a
 * lock over bars a trial scored. It names no trial, run or reveal, and no
 * trial reads as a confirmation. Anything else contradicts how the search
 * runs and makes the whole sweep unavailable.
 */
function readSweepOptimizer(
  value: unknown,
  state: string,
  complete: boolean,
  parameters: ResearchSweepParameter[],
  scenarios: ResearchSweepScenario[],
  trials: ResearchSweepTrial[],
  best: ResearchSweepRef | null,
  neighbours: ResearchSweepNeighbour[],
  bestByScenario: Array<{ best: ResearchSweepRef | null }>,
  holdout: unknown,
): NonNullable<ResearchSweep["optimizer"]> | null {
  if (!isRecord(value) || value.model !== OPTIMIZER_MODEL || !Array.isArray(value.proposals)) {
    return null;
  }
  const budget = readOptimizerCount(value.budget);
  const candidates = readOptimizerCount(value.candidates);
  const declared = parameters.reduce((size, entry) => size * entry.values.length, 1);
  const width = scenarios.length;
  if (budget === null || candidates === null || candidates !== declared) {
    return null;
  }
  const steps = Math.min(budget, candidates);
  const made = value.proposals.length;
  if (made > steps || (complete && made !== steps) || trials.length !== made * width) {
    return null;
  }
  if (!trials.every((trial) => trial.label === null || trial.label === "development")) {
    return null;
  }
  const seen = new Set<string>();
  const proposals: NonNullable<ResearchSweep["optimizer"]>["proposals"] = [];
  let scored = 0;
  for (const [index, step] of value.proposals.entries()) {
    const group = trials.slice(index * width, index * width + width);
    const variant = JSON.stringify(Object.entries(group[0].parameters).sort(([a], [b]) => (a < b ? -1 : 1)));
    const settled = complete || index < made - 1;
    if (
      seen.has(variant) ||
      !group.every(
        (trial, scenario) =>
          trial.cost_scenario === scenario &&
          JSON.stringify(Object.entries(trial.parameters).sort(([a], [b]) => (a < b ? -1 : 1))) === variant &&
          (!settled || trial.state === "succeeded" || trial.state === "failed"),
      )
    ) {
      return null;
    }
    seen.add(variant);
    if (!isRecord(step) || step.trial_id !== group[0].trial_id || step.prior_scores !== scored) {
      return null;
    }
    const mean = readOptimizerFigure(step.mean, OPTIMIZER_ESTIMATE);
    const spread = readOptimizerFigure(step.spread, OPTIMIZER_SPREAD);
    const bound = readOptimizerFigure(step.upper_bound, OPTIMIZER_BOUND);
    if (
      mean === null ||
      spread === null ||
      bound === null ||
      spread > OPTIMIZER_PRIOR_SPREAD ||
      bound !== 10n * mean + 15n * spread ||
      (scored === 0 && (mean !== 0n || spread !== OPTIMIZER_PRIOR_SPREAD))
    ) {
      return null;
    }
    proposals.push({
      trial_id: group[0].trial_id,
      prior_scores: scored,
      mean: step.mean as string,
      spread: step.spread as string,
      upper_bound: step.upper_bound as string,
    });
    // Only the first cost scenario's score informs the next proposal.
    if (group[0].state === "succeeded" && group[0].metric_value !== null) {
      scored += 1;
    }
  }
  // The best, its neighbours and the best per cost scenario can only be trials the search ran.
  const ran = (ref: ResearchSweepRef | null) =>
    ref === null || trials.some((t) => t.trial_id === ref.trial_id && t.cost_scenario === ref.cost_scenario);
  if (
    !ran(best) ||
    !neighbours.every((entry) => ran(entry.lower) && ran(entry.higher)) ||
    !bestByScenario.every((entry) => ran(entry.best))
  ) {
    return null;
  }
  if (holdout === null) {
    // Still running, interrupted, or stopped with its last save not written: no entry yet.
    return complete || state === "succeeded" ? null : { model: OPTIMIZER_MODEL, budget, candidates, proposals };
  }
  if (
    !isRecord(holdout) ||
    !["trial_id", "window", "run_id", "run", "metrics", "reveal", "label"].every((key) => holdout[key] === null)
  ) {
    return null;
  }
  const own = OPTIMIZER_HOLDOUT_ENTRIES.some(
    (entry) => holdout.status === entry.status && holdout.code === entry.code && holdout.message === entry.message,
  );
  const refused =
    holdout.status === "refused" &&
    typeof holdout.message === "string" &&
    (holdout.code === OPTIMIZER_UNREADABLE_CODE ||
      (holdout.code === OPTIMIZER_SCORED_CODE && trials.some((trial) => trial.state === "succeeded")));
  if (!own && !refused) {
    return null;
  }
  return { model: OPTIMIZER_MODEL, budget, candidates, proposals };
}

/**
 * Whether a Bayesian search's trials and views agree with the search, beyond
 * what readSweepOptimizer checks of its record. Its best, if any, is at the
 * first cost scenario, the one whose scores steer it, and a neighbour names a
 * trial only at the best's scenario. Each cost scenario's best is at that
 * scenario, listed at that scenario's own costs. Each trial is listed at its
 * cost scenario's costs, `null` where the scenario names none, and its run
 * record, where the scenario names a fee or slippage, names no other: a
 * scenario that names none runs at the engine's defaults, which the record
 * names. Each trial names a trial id no other trial names. A trial's run
 * record, when it has one, never asked to confirm and carries no reveal: the
 * search runs no confirmation, and its trials' development labels are derived
 * from those records (research/run_label.py). These are what the server
 * writes (research_sweep.py: plan_trials, select, neighbour_view,
 * best_by_cost_scenario).
 */
function searchTrialsAgree(
  selectionScenario: unknown,
  scenarios: ResearchSweepScenario[],
  trials: ResearchSweepTrial[],
  entries: readonly unknown[],
  best: ResearchSweepRef | null,
  neighbours: ResearchSweepNeighbour[],
  bestByScenario: Array<ResearchSweepScenario & { best: ResearchSweepRef | null }>,
): boolean {
  if (
    selectionScenario !== 0 ||
    (best !== null && best.cost_scenario !== 0) ||
    !neighbours.every((entry) =>
      [entry.lower, entry.higher].every(
        (side) => side === null || (best !== null && side.cost_scenario === best.cost_scenario),
      ),
    ) ||
    !bestByScenario.every(
      (row, index) =>
        scenarios[index] !== undefined &&
        row.fee_bps === scenarios[index].fee_bps &&
        row.slippage_bps === scenarios[index].slippage_bps &&
        (row.best === null || row.best.cost_scenario === index),
    ) ||
    new Set(trials.map((trial) => trial.trial_id)).size !== trials.length
  ) {
    return false;
  }
  return trials.every((trial, position) => {
    const scenario = scenarios[trial.cost_scenario];
    const run = (entries[position] as Record<string, unknown>).run;
    if (scenario === undefined || trial.fee_bps !== scenario.fee_bps || trial.slippage_bps !== scenario.slippage_bps) {
      return false;
    }
    if (!isRecord(run)) {
      return true;
    }
    const inputs: Record<string, unknown> = isRecord(run.inputs) ? run.inputs : {};
    const ranAt = (named: number | null, input: unknown) => named === null || typeof input !== "number" || input === named;
    return (
      ranAt(scenario.fee_bps, inputs.fee_bps) &&
      ranAt(scenario.slippage_bps, inputs.slippage_bps) &&
      !(isRecord(run.request) && run.request.confirmation === true) &&
      (run.holdout_reveal === undefined || run.holdout_reveal === null)
    );
  });
}

/**
 * Validate a sweep body (`GET /api/v1/jobs/{id}/sweep`). A malformed trial,
 * scenario or view makes the whole sweep unavailable rather than a table
 * that invents or drops a trial.
 */
export function readResearchSweep(raw: unknown): ResearchSweep | null {
  return readSweep(raw, RESEARCH_SWEEP_MAX_TRIALS);
}

function readSweep(raw: unknown, trialLimit: number): ResearchSweep | null {
  if (!isRecord(raw) || typeof raw.state !== "string" || !isRecord(raw.sweep)) {
    return null;
  }
  const s = raw.sweep;
  const selection = s.selection;
  if (
    typeof s.basis !== "string" ||
    !Array.isArray(s.labels) ||
    !s.labels.every((label) => typeof label === "string") ||
    !isRecord(selection) ||
    typeof selection.metric !== "string" ||
    (selection.direction !== "higher" && selection.direction !== "lower") ||
    typeof selection.cost_scenario !== "number" ||
    typeof selection.rule !== "string" ||
    !Array.isArray(s.parameters) ||
    !Array.isArray(s.cost_scenarios) ||
    s.cost_scenarios.length === 0 ||
    s.cost_scenarios.length > RESEARCH_SWEEP_MAX_COST_SCENARIOS ||
    typeof s.complete !== "boolean" ||
    typeof s.trial_count !== "number" ||
    !Array.isArray(s.trials) ||
    s.trials.length !== s.trial_count ||
    // A Bayesian search lists only the trials it has proposed: none until its first proposal is saved.
    (s.trials.length === 0 && s.optimizer === undefined) ||
    s.trials.length > trialLimit ||
    !Array.isArray(s.neighbours) ||
    !Array.isArray(s.best_by_cost_scenario)
  ) {
    return null;
  }
  const metric = selection.metric;
  const parameters: ResearchSweepParameter[] = [];
  for (const entry of s.parameters) {
    if (
      !isRecord(entry) ||
      typeof entry.path !== "string" ||
      typeof entry.type !== "string" ||
      !Array.isArray(entry.values) ||
      !entry.values.every((v) => typeof v === "number" && Number.isFinite(v))
    ) {
      return null;
    }
    parameters.push({ path: entry.path, type: entry.type, values: entry.values as number[] });
  }
  const scenarios: ResearchSweepScenario[] = [];
  for (const [position, entry] of s.cost_scenarios.entries()) {
    const scenario = readSweepScenario(entry, position);
    if (scenario === null) {
      return null;
    }
    scenarios.push(scenario);
  }
  const trials: ResearchSweepTrial[] = [];
  for (const [position, entry] of s.trials.entries()) {
    const trial = readSweepTrial(entry, position, metric);
    if (trial === null) {
      return null;
    }
    trials.push(trial);
  }
  const best = readSweepRef(s.best);
  if (best === undefined) {
    return null;
  }
  const neighbours: ResearchSweepNeighbour[] = [];
  for (const entry of s.neighbours) {
    if (!isRecord(entry) || typeof entry.path !== "string" || typeof entry.best_value !== "number") {
      return null;
    }
    const lower = readSweepNeighbourSide(entry.lower);
    const higher = readSweepNeighbourSide(entry.higher);
    if (lower === undefined || higher === undefined) {
      return null;
    }
    neighbours.push({ path: entry.path, best_value: entry.best_value, lower, higher });
  }
  const bestByScenario: Array<ResearchSweepScenario & { best: ResearchSweepRef | null }> = [];
  for (const [position, entry] of s.best_by_cost_scenario.entries()) {
    const scenario = readSweepScenario(entry, position);
    const scenarioBest = isRecord(entry) ? readSweepRef(entry.best) : undefined;
    if (scenario === null || scenarioBest === undefined) {
      return null;
    }
    bestByScenario.push({ ...scenario, best: scenarioBest });
  }
  const holdout = readSweepHoldout(s.holdout, metric);
  if (holdout === undefined) {
    return null;
  }
  if (
    s.optimizer !== undefined &&
    !searchTrialsAgree(selection.cost_scenario, scenarios, trials, s.trials, best, neighbours, bestByScenario)
  ) {
    return null;
  }
  const optimizer =
    s.optimizer === undefined
      ? undefined
      : readSweepOptimizer(
          s.optimizer,
          raw.state,
          s.complete,
          parameters,
          scenarios,
          trials,
          best,
          neighbours,
          bestByScenario,
          s.holdout,
        );
  if (optimizer === null) {
    return null;
  }
  // A server from before notes existed sends none: that reads as no note.
  const note = s.note === undefined || s.note === null ? null : s.note;
  if (note !== null && typeof note !== "string") {
    return null;
  }
  return {
    state: raw.state,
    basis: s.basis,
    ...(optimizer ? { optimizer } : {}),
    labels: s.labels as string[],
    selection: {
      metric,
      direction: selection.direction,
      cost_scenario: selection.cost_scenario,
      rule: selection.rule,
    },
    parameters,
    cost_scenarios: scenarios,
    complete: s.complete,
    trial_count: s.trial_count,
    best,
    neighbours,
    best_by_cost_scenario: bestByScenario,
    holdout,
    trials,
    note,
  };
}

// ---------------------------------------------------------------------------
// Walk-forward evaluation (M29.10)
// ---------------------------------------------------------------------------

/** At most this many folds run in one walk-forward. */
export const RESEARCH_WALK_FORWARD_MAX_FOLDS = 8;
/** The opt-in expanded profile (ADR 0710): up to 16 folds and 256 trials a fold. Nothing else changes. */
export const RESEARCH_WALK_FORWARD_EXPANDED_PROFILE = "expanded_v1";
export const RESEARCH_WALK_FORWARD_EXPANDED_MAX_FOLDS = 16;
export const RESEARCH_WALK_FORWARD_EXPANDED_MAX_TRIALS = 256;

/** A research.walk_forward request: a sweep's setup, at the setup's costs, and the fold lengths in bars. */
export type WalkForwardRunRequest = Omit<SweepRunRequest, "optimizer"> & {
  profile?: typeof RESEARCH_WALK_FORWARD_EXPANDED_PROFILE;
  inSampleBars: number;
  outOfSampleBars: number;
};

/** A fold window: its first and last bar (epoch ms) and how many bars it holds. */
export type ResearchWalkForwardWindow = { from_ms: number; to_ms: number; bars: number };

export type ResearchWalkForwardFold = {
  fold: number;
  in_sample: ResearchWalkForwardWindow;
  out_of_sample: ResearchWalkForwardWindow;
  /** The variant the fold's in-sample sweep chose; `null` when it chose none. */
  chosen: ResearchSweepRef | null;
  /** The chosen trial's in-sample value of the selection metric; `null` when it has none. */
  in_sample_value: number | null;
  /** The chosen variant's walk-forward out-of-sample run: scored, refused, not scored or not run yet. */
  out_of_sample_result: {
    status: string;
    code: string | null;
    message: string | null;
    run_id: string | null;
    label: string | null;
    value: number | null;
  };
  /** In-sample less out-of-sample for the selection metric, exact decimal text; `null` when unknown. */
  gap: string | null;
  /** The fold's in-sample trials and how many are on record (not `not_run`). */
  trial_count: number;
  trials_recorded: number;
};

/** The walk-forward's figures over every fold, for the selection metric, as exact decimal text. */
export type ResearchWalkForwardAggregate = {
  folds: number;
  folds_scored: number;
  /** How many folds had both an in-sample and an out-of-sample value for the selection metric. */
  folds_paired: number;
  in_sample_mean: string | null;
  out_of_sample_mean: string | null;
  gap_mean: string | null;
};

/** A walk-forward: the job's state now, its plan, every fold, and the aggregate once every fold ran. */
export type ResearchWalkForward = {
  fill_models?: unknown[];
  state: string;
  basis: string;
  /** Honesty labels the engine sent, e.g. "simulated". */
  labels: string[];
  /** What a fold's out-of-sample figures are, in the engine's words. */
  out_of_sample_label: string;
  out_of_sample_note: string;
  plan: {
    in_sample_bars: number;
    out_of_sample_bars: number;
    step_bars: number;
    window_bars: number;
    fold_count: number;
    unused_bars: number;
  };
  selection: { metric: string; direction: "higher" | "lower" };
  trial_count: number;
  complete: boolean;
  /** Why it stopped before every fold ran, in the engine's fixed words; `null` otherwise. */
  stopped: { code: string; message: string } | null;
  folds: ResearchWalkForwardFold[];
  aggregate: ResearchWalkForwardAggregate | null;
  /**
   * Plain words for a job state the record would otherwise contradict (a
   * cancel that came after every fold ran); `null` otherwise.
   */
  note: string | null;
};

/** A walk-forward the API refused before any job existed, with its code and the server's fixed words. */
export class WalkForwardRefused extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

function readWalkForwardWindow(value: unknown): ResearchWalkForwardWindow | null {
  if (
    !isRecord(value) ||
    typeof value.from_ms !== "number" ||
    !Number.isSafeInteger(value.from_ms) ||
    typeof value.to_ms !== "number" ||
    !Number.isSafeInteger(value.to_ms) ||
    value.from_ms > value.to_ms ||
    typeof value.bars !== "number" ||
    !Number.isSafeInteger(value.bars) ||
    value.bars < 1
  ) {
    return null;
  }
  return { from_ms: value.from_ms, to_ms: value.to_ms, bars: value.bars };
}

function readWalkForwardFold(
  value: unknown,
  position: number,
  state: string,
  metric: string,
  expanded: boolean,
): ResearchWalkForwardFold | null {
  if (!isRecord(value) || value.fold !== position + 1) {
    return null;
  }
  const inSample = readWalkForwardWindow(value.in_sample);
  const outOfSample = readWalkForwardWindow(value.out_of_sample);
  const chosen = readSweepRef(value.chosen);
  const result = value.out_of_sample_result;
  // The fold's in-sample sweep reads exactly as a sweep body does: a malformed trial makes it unavailable.
  const sweep = readSweep(
    { state, sweep: value.sweep },
    expanded ? RESEARCH_WALK_FORWARD_EXPANDED_MAX_TRIALS : RESEARCH_SWEEP_MAX_TRIALS,
  );
  const gap = value.gap;
  if (
    inSample === null ||
    outOfSample === null ||
    inSample.to_ms >= outOfSample.from_ms ||
    chosen === undefined ||
    sweep === null ||
    !isRecord(result) ||
    typeof result.status !== "string" ||
    (result.code !== null && typeof result.code !== "string") ||
    (result.message !== null && typeof result.message !== "string") ||
    (result.label !== null && typeof result.label !== "string") ||
    (result.metrics !== null && !isRecord(result.metrics)) ||
    (result.status === "scored") !== isRecord(result.metrics) ||
    (value.in_sample_metrics !== null && !isRecord(value.in_sample_metrics)) ||
    (gap !== null && !isRecord(gap))
  ) {
    return null;
  }
  const gapText = isRecord(gap) ? readDecimalText(gap[metric] ?? null) : null;
  if (gapText === undefined) {
    return null;
  }
  return {
    fold: position + 1,
    in_sample: inSample,
    out_of_sample: outOfSample,
    chosen,
    in_sample_value: isRecord(value.in_sample_metrics) ? readFiniteNumber(value.in_sample_metrics[metric]) : null,
    out_of_sample_result: {
      status: result.status,
      code: result.code as string | null,
      message: result.message as string | null,
      run_id: readSweepRunId(result.run_id),
      label: result.label as string | null,
      value: isRecord(result.metrics) ? readFiniteNumber(result.metrics[metric]) : null,
    },
    gap: gapText,
    trial_count: sweep.trial_count,
    trials_recorded: sweep.trials.filter((trial) => trial.state !== "not_run").length,
  };
}

function readWalkForwardAggregate(value: unknown, metric: string): ResearchWalkForwardAggregate | null | undefined {
  if (value === null) {
    return null;
  }
  if (
    !isRecord(value) ||
    typeof value.folds !== "number" ||
    typeof value.folds_scored !== "number" ||
    !isRecord(value.metrics)
  ) {
    return undefined;
  }
  const row = value.metrics[metric];
  if (!isRecord(row) || typeof row.folds !== "number" || !Number.isSafeInteger(row.folds)) {
    return undefined;
  }
  const inMean = readDecimalText(row.in_sample_mean);
  const outMean = readDecimalText(row.out_of_sample_mean);
  const gapMean = readDecimalText(row.gap_mean);
  if (inMean === undefined || outMean === undefined || gapMean === undefined) {
    return undefined;
  }
  return {
    folds: value.folds,
    folds_scored: value.folds_scored,
    folds_paired: row.folds,
    in_sample_mean: inMean,
    out_of_sample_mean: outMean,
    gap_mean: gapMean,
  };
}

/**
 * Validate a walk-forward body (`GET /api/v1/jobs/{id}/walk-forward`). A
 * malformed fold, window, number or trial makes the whole walk-forward
 * unavailable rather than a table that invents or drops a fold.
 */
export function readResearchWalkForward(raw: unknown): ResearchWalkForward | null {
  if (!isRecord(raw) || typeof raw.state !== "string" || !isRecord(raw.walk_forward)) {
    return null;
  }
  const w = raw.walk_forward;
  const outOfSample = w.out_of_sample;
  const plan = w.plan;
  const selection = w.selection;
  const stopped = w.stopped;
  const planNumbers = ["in_sample_bars", "out_of_sample_bars", "step_bars", "window_bars", "fold_count", "unused_bars"];
  if (
    typeof w.basis !== "string" ||
    !Array.isArray(w.labels) ||
    !w.labels.every((label) => typeof label === "string") ||
    !isRecord(outOfSample) ||
    typeof outOfSample.label !== "string" ||
    typeof outOfSample.note !== "string" ||
    !isRecord(plan) ||
    !planNumbers.every((key) => typeof plan[key] === "number" && Number.isSafeInteger(plan[key])) ||
    !isRecord(selection) ||
    typeof selection.metric !== "string" ||
    (selection.direction !== "higher" && selection.direction !== "lower") ||
    typeof w.trial_count !== "number" ||
    typeof w.complete !== "boolean" ||
    (stopped !== null &&
      (!isRecord(stopped) || typeof stopped.code !== "string" || typeof stopped.message !== "string")) ||
    !Array.isArray(w.folds) ||
    w.folds.length === 0 ||
    (w.profile !== undefined && w.profile !== RESEARCH_WALK_FORWARD_EXPANDED_PROFILE) ||
    w.folds.length >
      (w.profile === RESEARCH_WALK_FORWARD_EXPANDED_PROFILE
        ? RESEARCH_WALK_FORWARD_EXPANDED_MAX_FOLDS
        : RESEARCH_WALK_FORWARD_MAX_FOLDS) ||
    w.folds.length !== plan.fold_count
  ) {
    return null;
  }
  const metric = selection.metric;
  const folds: ResearchWalkForwardFold[] = [];
  for (const [position, entry] of w.folds.entries()) {
    const fold = readWalkForwardFold(
      entry,
      position,
      raw.state,
      metric,
      w.profile === RESEARCH_WALK_FORWARD_EXPANDED_PROFILE,
    );
    if (fold === null) {
      return null;
    }
    folds.push(fold);
  }
  if (folds.reduce((sum, fold) => sum + fold.trial_count, 0) !== w.trial_count) {
    return null;
  }
  const aggregate = readWalkForwardAggregate(w.aggregate, metric);
  if (aggregate === undefined) {
    return null;
  }
  // A server from before notes existed sends none: that reads as no note.
  const note = w.note === undefined || w.note === null ? null : w.note;
  if (note !== null && typeof note !== "string") {
    return null;
  }
  return {
    state: raw.state,
    basis: w.basis,
    labels: w.labels as string[],
    out_of_sample_label: outOfSample.label,
    out_of_sample_note: outOfSample.note,
    plan: {
      in_sample_bars: plan.in_sample_bars as number,
      out_of_sample_bars: plan.out_of_sample_bars as number,
      step_bars: plan.step_bars as number,
      window_bars: plan.window_bars as number,
      fold_count: plan.fold_count as number,
      unused_bars: plan.unused_bars as number,
    },
    selection: { metric, direction: selection.direction },
    trial_count: w.trial_count,
    complete: w.complete,
    stopped: isRecord(stopped) ? { code: stopped.code as string, message: stopped.message as string } : null,
    folds,
    aggregate,
    note,
  };
}

// ---------------------------------------------------------------------------
// Shared-capital research job (M30.8)
// ---------------------------------------------------------------------------

/** At most this many saved revisions share one ledger in one research.portfolio job. */
export const RESEARCH_PORTFOLIO_MAX_PACKS = 8;
/** At most this many saved revisions across every pool of one separately funded study (`profile: "pools_v1"`). */
export const MAX_POOL_PACKS = 16;
/** The largest starting capital a portfolio takes, as the server's plain decimal text. */
export const RESEARCH_PORTFOLIO_MAX_CAPITAL = "1000000000";

/** One pack of a portfolio: a saved revision and the dataset it runs over. */
export type PortfolioPackRequest = { revisionId: string; datasetPath: string };

/**
 * A research.portfolio request: packs in declared order on one balance, over one window. With `pools`
 * it is a separately funded study instead: each pool its own balance in its own quote currency, over
 * the shared window and costs, and `packs` and `startingCapital` are not sent.
 */
export type PortfolioRunRequest = {
  pools?: Array<{ packs: PortfolioPackRequest[]; startingCapital: string }>;
  packs: PortfolioPackRequest[];
  /** Plain decimal text, sent exactly as typed. */
  startingCapital: string;
  fromMs: number;
  toMs: number;
  feeBps?: number;
  slippageBps?: number;
};

/**
 * The first bar that differs between two packs' data inside the window
 * (`series_misaligned` only). Times are epoch milliseconds for the screen to
 * show in local time; `null` where that pack has no bar there.
 */
export type PortfolioSeriesMismatch = {
  /** In a separately funded study, the pool whose packs differ (from 1); `pack` counts within it. */
  pool?: number;
  pack: number;
  bar: number;
  ts_ms: number | null;
  expected_ts_ms: number | null;
  bars: number;
  expected_bars: number;
};

/** A misaligned-window detail, or `null` when absent or malformed. */
export function readPortfolioSeries(value: unknown): PortfolioSeriesMismatch | null {
  if (
    !isRecord(value) ||
    !isWhole(value.pack) ||
    !isWhole(value.bar) ||
    !isWhole(value.bars) ||
    !isWhole(value.expected_bars) ||
    (value.ts_ms !== null && !isWhole(value.ts_ms)) ||
    (value.expected_ts_ms !== null && !isWhole(value.expected_ts_ms)) ||
    (value.pool !== undefined && (!isWhole(value.pool) || value.pool < 1))
  ) {
    return null;
  }
  return {
    ...(value.pool !== undefined ? { pool: value.pool as number } : {}),
    pack: value.pack,
    bar: value.bar,
    ts_ms: value.ts_ms as number | null,
    expected_ts_ms: value.expected_ts_ms as number | null,
    bars: value.bars,
    expected_bars: value.expected_bars,
  };
}

/**
 * A portfolio the API refused before any job existed, with its code and the
 * server's fixed words (the research-job refusal shape: nothing else; a
 * misaligned window's words name its bar numbers).
 */
export class PortfolioRefused extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

export type ResearchPortfolioAttempt = {
  bar: number;
  ts_ms: number;
  intent: "entry" | "exit" | "stop";
  /** `filled`, or `insufficient_cash` for an entry the shared cash could not fund. */
  outcome: string;
};

export type ResearchPortfolioFill = {
  bar: number;
  ts_ms: number;
  side: "buy" | "sell";
  price: string;
  qty: string;
  fee: string;
  is_stop: boolean;
};

/** An entry the shared cash could not fund. Money is exact decimal text. */
export type ResearchPortfolioRefusal = {
  code: string;
  pack_index: number;
  pack_id: string;
  pair: string;
  bar: number;
  ts_ms: number;
  fill_price: string;
  wanted_notional: string;
  available_cash: string;
  cost_minimum: string;
};

export type ResearchPortfolioPack = {
  index: number;
  pack_id: string;
  pair: string;
  attempts: ResearchPortfolioAttempt[];
  fills: ResearchPortfolioFill[];
  refusals: ResearchPortfolioRefusal[];
  trade_count: number;
  final_qty: string;
};

export type ResearchPortfolioResult = {
  timeframe: string;
  starting_capital: string;
  bar_count: number;
  packs: ResearchPortfolioPack[];
  final_cash: string;
  final_equity: string;
  total_return_pct: string;
};

/** One pack in declared order, as the request named it and as far as the run resolved it. */
export type ResearchPortfolioOrderEntry = {
  index: number;
  revision_id: string | null;
  dataset_id: string | null;
  pack_id: string | null;
  pack_sha256: string | null;
  venue: string | null;
  pair: string | null;
  market: string | null;
  timeframe: string | null;
  data_manifest_sha256: string | null;
  bar_count: number | null;
};

export type ResearchPortfolioEquityPoint = { bar: number; ts_ms: number; equity: string };

/** One pack's attempts counted in full: the route sends at most `list_cap` of each list. */
export type ResearchPortfolioPackCounts = {
  index: number;
  attempts: number;
  entries_filled: number;
  entries_not_funded: number;
  exits: number;
  stops: number;
  fills: number;
};

/** `GET /api/v1/jobs/{id}/portfolio`: the job's state and run label, and its side-car. */
export type ResearchPortfolio = {
  fill_models?: unknown[];
  /**
   * A separately funded study (`profile: "pools_v1"`): each pool's pack count, in declared order. The
   * study's own capital, quote and figures are `null`: each pool has its own, and nothing is summed.
   */
  pool_sizes?: number[];
  /** A scored separately funded study: each pool read as its own ledger, in order. */
  pools?: ResearchPortfolio[];
  state: string;
  label: string | null;
  basis: string;
  labels: string[];
  status: "not_run" | "scored" | "refused" | "cancelled";
  code: string | null;
  message: string | null;
  run_id: string | null;
  starting_capital: string | null;
  from_ms: number | null;
  to_ms: number | null;
  quote: string | null;
  declared_order: ResearchPortfolioOrderEntry[];
  /** For a `series_misaligned` refusal: the first bar that differs; `null` otherwise. */
  series: PortfolioSeriesMismatch | null;
  result: ResearchPortfolioResult | null;
  refusal_count: number | null;
  /** Each pack counted in full once it scored; `null` before, and from a server without them. */
  pack_counts: ResearchPortfolioPackCounts[] | null;
  /** The most of each list the route sends; `null` from a server that sends every entry. */
  list_cap: number | null;
  equity_summary: { low: ResearchPortfolioEquityPoint; high: ResearchPortfolioEquityPoint } | null;
};

const PORTFOLIO_STATUSES: readonly string[] = ["not_run", "scored", "refused", "cancelled"];
const PORTFOLIO_INTENTS: readonly string[] = ["entry", "exit", "stop"];
/** Exact decimal text as the engine writes it, exponent included ("4.99E-7"). */
const PORTFOLIO_DECIMAL = /^-?\d+(\.\d+)?(E[+-]\d+)?$/;

function isWhole(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value);
}

function isPortfolioDecimal(value: unknown): value is string {
  return typeof value === "string" && PORTFOLIO_DECIMAL.test(value);
}

function readNullableText(value: unknown): string | null | undefined {
  if (value === null) {
    return null;
  }
  return typeof value === "string" ? value : undefined;
}

function readPortfolioAttempt(value: unknown): ResearchPortfolioAttempt | null {
  if (
    !isRecord(value) ||
    !isWhole(value.bar) ||
    !isWhole(value.ts_ms) ||
    typeof value.intent !== "string" ||
    !PORTFOLIO_INTENTS.includes(value.intent) ||
    typeof value.outcome !== "string"
  ) {
    return null;
  }
  return {
    bar: value.bar,
    ts_ms: value.ts_ms,
    intent: value.intent as ResearchPortfolioAttempt["intent"],
    outcome: value.outcome,
  };
}

function readPortfolioFill(value: unknown): ResearchPortfolioFill | null {
  if (
    !isRecord(value) ||
    !isWhole(value.bar) ||
    !isWhole(value.ts_ms) ||
    (value.side !== "buy" && value.side !== "sell") ||
    !isPortfolioDecimal(value.price) ||
    !isPortfolioDecimal(value.qty) ||
    !isPortfolioDecimal(value.fee) ||
    typeof value.is_stop !== "boolean"
  ) {
    return null;
  }
  return {
    bar: value.bar,
    ts_ms: value.ts_ms,
    side: value.side,
    price: value.price,
    qty: value.qty,
    fee: value.fee,
    is_stop: value.is_stop,
  };
}

function readPortfolioRefusal(value: unknown): ResearchPortfolioRefusal | null {
  if (
    !isRecord(value) ||
    typeof value.code !== "string" ||
    !isWhole(value.pack_index) ||
    typeof value.pack_id !== "string" ||
    typeof value.pair !== "string" ||
    !isWhole(value.bar) ||
    !isWhole(value.ts_ms) ||
    !isPortfolioDecimal(value.fill_price) ||
    !isPortfolioDecimal(value.wanted_notional) ||
    !isPortfolioDecimal(value.available_cash) ||
    !isPortfolioDecimal(value.cost_minimum)
  ) {
    return null;
  }
  return {
    code: value.code,
    pack_index: value.pack_index,
    pack_id: value.pack_id,
    pair: value.pair,
    bar: value.bar,
    ts_ms: value.ts_ms,
    fill_price: value.fill_price,
    wanted_notional: value.wanted_notional,
    available_cash: value.available_cash,
    cost_minimum: value.cost_minimum,
  };
}

function readPortfolioList<T>(value: unknown, read: (entry: unknown) => T | null): T[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const out: T[] = [];
  for (const entry of value) {
    const item = read(entry);
    if (item === null) {
      return null;
    }
    out.push(item);
  }
  return out;
}

function readPortfolioPack(value: unknown, position: number): ResearchPortfolioPack | null {
  if (
    !isRecord(value) ||
    value.index !== position ||
    typeof value.pack_id !== "string" ||
    typeof value.pair !== "string" ||
    !isWhole(value.trade_count) ||
    !isPortfolioDecimal(value.final_qty)
  ) {
    return null;
  }
  const attempts = readPortfolioList(value.attempts, readPortfolioAttempt);
  const fills = readPortfolioList(value.fills, readPortfolioFill);
  const refusals = readPortfolioList(value.refusals, readPortfolioRefusal);
  if (attempts === null || fills === null || refusals === null) {
    return null;
  }
  return {
    index: position,
    pack_id: value.pack_id,
    pair: value.pair,
    attempts,
    fills,
    refusals,
    trade_count: value.trade_count,
    final_qty: value.final_qty,
  };
}

function readPortfolioResult(value: unknown): ResearchPortfolioResult | null | undefined {
  if (value === null) {
    return null;
  }
  if (
    !isRecord(value) ||
    value.kind !== "portfolio_backtest" ||
    typeof value.timeframe !== "string" ||
    !isPortfolioDecimal(value.starting_capital) ||
    !isWhole(value.bar_count) ||
    !isPortfolioDecimal(value.final_cash) ||
    !isPortfolioDecimal(value.final_equity) ||
    !isPortfolioDecimal(value.total_return_pct) ||
    !Array.isArray(value.packs) ||
    value.packs.length === 0
  ) {
    return undefined;
  }
  const packs: ResearchPortfolioPack[] = [];
  for (const [position, entry] of value.packs.entries()) {
    const pack = readPortfolioPack(entry, position);
    if (pack === null) {
      return undefined;
    }
    packs.push(pack);
  }
  return {
    timeframe: value.timeframe,
    starting_capital: value.starting_capital,
    bar_count: value.bar_count,
    packs,
    final_cash: value.final_cash,
    final_equity: value.final_equity,
    total_return_pct: value.total_return_pct,
  };
}

function readPortfolioOrderEntry(value: unknown, position: number): ResearchPortfolioOrderEntry | null {
  if (!isRecord(value) || value.index !== position) {
    return null;
  }
  const texts = [
    "revision_id",
    "dataset_id",
    "pack_id",
    "pack_sha256",
    "venue",
    "pair",
    "market",
    "timeframe",
    "data_manifest_sha256",
  ] as const;
  const out: Record<string, string | null> = {};
  for (const key of texts) {
    const text = readNullableText(value[key]);
    if (text === undefined) {
      return null;
    }
    out[key] = text;
  }
  const bars = value.bar_count;
  if (bars !== null && !isWhole(bars)) {
    return null;
  }
  return { index: position, ...(out as Omit<ResearchPortfolioOrderEntry, "index" | "bar_count">), bar_count: bars };
}

const PORTFOLIO_COUNT_KEYS = ["attempts", "entries_filled", "entries_not_funded", "exits", "stops", "fills"] as const;

/** Each pack's counts in declared order; `null` when absent; `undefined` when malformed. */
function readPackCounts(value: unknown, packs: number): ResearchPortfolioPackCounts[] | null | undefined {
  if (value === null || value === undefined) {
    return null;
  }
  if (!Array.isArray(value) || value.length !== packs) {
    return undefined;
  }
  const out: ResearchPortfolioPackCounts[] = [];
  for (const [position, entry] of value.entries()) {
    if (
      !isRecord(entry) ||
      entry.index !== position ||
      !PORTFOLIO_COUNT_KEYS.every((key) => isWhole(entry[key]) && (entry[key] as number) >= 0)
    ) {
      return undefined;
    }
    out.push(entry as unknown as ResearchPortfolioPackCounts);
  }
  return out;
}

function readEquityPoint(value: unknown): ResearchPortfolioEquityPoint | null {
  if (!isRecord(value) || !isWhole(value.bar) || !isWhole(value.ts_ms) || !isPortfolioDecimal(value.equity)) {
    return null;
  }
  return { bar: value.bar, ts_ms: value.ts_ms, equity: value.equity };
}

/**
 * Validate `GET /api/v1/jobs/{id}/portfolio`. A missing or wrong-typed field
 * makes the whole body unreadable (`null`) rather than showing a guessed figure.
 */
export function readResearchPortfolio(raw: unknown): ResearchPortfolio | null {
  return readLedger(raw, false);
}

function readLedger(raw: unknown, child: boolean): ResearchPortfolio | null {
  if (!isRecord(raw) || typeof raw.state !== "string" || !isRecord(raw.portfolio)) {
    return null;
  }
  const p = raw.portfolio;
  const grouped = !child && p.profile === "pools_v1";
  if (!grouped && p.profile !== undefined) return null;
  const label = readNullableText(raw.label);
  const code = readNullableText(p.code);
  const message = readNullableText(p.message);
  const runId = readNullableText(p.run_id);
  const capital = readNullableText(p.starting_capital);
  const quote = readNullableText(p.quote);
  if (
    label === undefined ||
    typeof p.basis !== "string" ||
    !Array.isArray(p.labels) ||
    !p.labels.every((entry) => typeof entry === "string") ||
    typeof p.status !== "string" ||
    !PORTFOLIO_STATUSES.includes(p.status) ||
    code === undefined ||
    message === undefined ||
    runId === undefined ||
    (runId !== null && !SHA256_HEX.test(runId)) ||
    capital === undefined ||
    quote === undefined ||
    (p.from_ms !== null && !isWhole(p.from_ms)) ||
    (p.to_ms !== null && !isWhole(p.to_ms)) ||
    !Array.isArray(p.declared_order) ||
    p.declared_order.length > (grouped || child ? MAX_POOL_PACKS : RESEARCH_PORTFOLIO_MAX_PACKS) ||
    (p.refusal_count !== null && !isWhole(p.refusal_count))
  ) {
    return null;
  }
  const order: ResearchPortfolioOrderEntry[] = [];
  for (const [position, entry] of p.declared_order.entries()) {
    const read = readPortfolioOrderEntry(entry, position);
    if (read === null) {
      return null;
    }
    order.push(read);
  }
  let pools: ResearchPortfolio[] | undefined;
  let poolSizes: number[] | undefined;
  if (grouped) {
    const sizes = p.pool_sizes;
    if (
      !Array.isArray(sizes) ||
      sizes.length < 1 ||
      sizes.length > MAX_POOL_PACKS ||
      !sizes.every((size) => isWhole(size) && size >= 1) ||
      sizes.reduce((total: number, size: number) => total + size, 0) !== order.length ||
      // A study has no single ledger's capital, market or figures: each pool has its own.
      capital !== null ||
      quote !== null ||
      p.venue !== null ||
      p.timeframe !== null ||
      p.refusal_count !== null ||
      p.pack_counts !== null ||
      p.equity_summary !== null ||
      typeof p.job_id !== "string"
    ) {
      return null;
    }
    poolSizes = sizes as number[];
    if (p.status === "scored") {
      const read = readPools(raw, p, poolSizes, order, runId);
      if (read === null) {
        return null;
      }
      pools = read;
    } else if (p.result !== null || raw.state === "succeeded") {
      return null;
    }
  } else if (p.pool_sizes !== undefined || (isRecord(p.result) && "pools" in p.result)) {
    // One ledger, or one pool of a study: never a group of its own.
    return null;
  }
  const result = grouped ? null : readPortfolioResult(p.result);
  if (result === undefined || (result !== null && result.packs.length !== order.length)) {
    return null;
  }
  const packCounts = readPackCounts(p.pack_counts, order.length);
  const listCap = p.list_cap === undefined || p.list_cap === null ? null : p.list_cap;
  if (packCounts === undefined || (listCap !== null && (!isWhole(listCap) || listCap < 1))) {
    return null;
  }
  let summary: ResearchPortfolio["equity_summary"] = null;
  if (p.equity_summary !== null) {
    const s = isRecord(p.equity_summary) ? p.equity_summary : {};
    const low = readEquityPoint(s.low);
    const high = readEquityPoint(s.high);
    if (low === null || high === null) {
      return null;
    }
    summary = { low, high };
  }
  return {
    ...(poolSizes ? { pool_sizes: poolSizes } : {}),
    ...(pools ? { pools } : {}),
    state: raw.state,
    label,
    basis: p.basis,
    labels: p.labels as string[],
    status: p.status as ResearchPortfolio["status"],
    code,
    message,
    run_id: runId,
    starting_capital: capital,
    from_ms: p.from_ms as number | null,
    to_ms: p.to_ms as number | null,
    quote,
    declared_order: order,
    // A server from before series existed sends none: that reads as no detail.
    series: readPortfolioSeries(p.series),
    result,
    refusal_count: p.refusal_count as number | null,
    pack_counts: packCounts,
    list_cap: listCap as number | null,
    equity_summary: summary,
  };
}

/**
 * Every pool of a scored separately funded study, each read as its own ledger; `null` unless the
 * result holds exactly one scored pool per `pool_sizes` entry, in order: this job's, over the study's
 * window, under its own run id, each pack on the pool's venue, interval and quote currency, its
 * declared order matching the study's at its place, and no two pools on one venue, quote and interval.
 */
function readPools(
  raw: Record<string, unknown>,
  study: Record<string, unknown>,
  sizes: number[],
  order: ResearchPortfolioOrderEntry[],
  studyId: string | null,
): ResearchPortfolio[] | null {
  const result = study.result;
  if (
    raw.state !== "succeeded" ||
    studyId === null ||
    !isRecord(result) ||
    Object.keys(result).length !== 1 ||
    !Array.isArray(result.pools) ||
    result.pools.length !== sizes.length
  ) {
    return null;
  }
  const pools: ResearchPortfolio[] = [];
  const identities = new Set<string>();
  let offset = 0;
  for (const [index, ledger] of result.pools.entries()) {
    const read = readLedger({ ...raw, portfolio: ledger }, true);
    if (
      read === null ||
      !isRecord(ledger) ||
      read.status !== "scored" ||
      read.result === null ||
      read.run_id === null ||
      read.run_id === studyId ||
      pools.some((pool) => pool.run_id === read.run_id) ||
      ledger.job_id !== study.job_id ||
      typeof ledger.venue !== "string" ||
      ledger.timeframe !== read.result.timeframe ||
      read.quote === null ||
      read.starting_capital !== read.result.starting_capital ||
      read.from_ms !== study.from_ms ||
      read.to_ms !== study.to_ms ||
      read.declared_order.length !== sizes[index]
    ) {
      return null;
    }
    const identity = JSON.stringify([ledger.venue, read.quote, read.result.timeframe]);
    if (identities.has(identity)) {
      return null;
    }
    identities.add(identity);
    for (const entry of read.declared_order) {
      if (
        entry.venue !== ledger.venue ||
        entry.timeframe !== read.result.timeframe ||
        !entry.market?.endsWith(`/${read.quote}`) ||
        JSON.stringify({ ...entry, index: offset }) !== JSON.stringify(order[offset])
      ) {
        return null;
      }
      offset += 1;
    }
    pools.push(read);
  }
  return pools;
}

/** The body a sweep or a walk-forward posts for the setup they share: strategy, data, market, window and holdout. */
function gridJobBody(kind: string, request: Omit<SweepRunRequest, "costScenarios">): Record<string, unknown> {
  const body: Record<string, unknown> = {
    kind,
    correlation_id: "research-ui",
    dataset_csv: request.datasetPath,
    selection_metric: request.selectionMetric,
  };
  if (request.revisionId) {
    body.revision_id = request.revisionId;
  } else if (request.packPath) {
    body.pack_path = request.packPath;
  }
  if (request.venue) {
    body.venue = request.venue;
  }
  if (request.pair) {
    body.pair = request.pair;
  }
  for (const [key, value] of [
    ["from_ms", request.fromMs],
    ["to_ms", request.toMs],
    ["holdout_from_ms", request.holdoutFromMs],
    ["holdout_to_ms", request.holdoutToMs],
  ] as const) {
    if (typeof value === "number") {
      body[key] = value;
    }
  }
  return body;
}

/** Post a research job the API may refuse before it exists; a 400 refusal is thrown as `refused(code, message)`. */
async function postRefusableJob(
  body: Record<string, unknown>,
  refused: (code: string, message: string) => Error,
): Promise<ResearchJobSummary> {
  const response = await fetch("/api/v1/research/jobs", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    // A refused job (400) names why in the house error shape, in the server's fixed words.
    if (response.status === 400) {
      let refusal: unknown = null;
      try {
        refusal = await response.json();
      } catch {
        refusal = null;
      }
      if (isRecord(refusal) && typeof refusal.code === "string" && typeof refusal.message === "string") {
        throw refused(refusal.code, refusal.message);
      }
    }
    throw new Error(`request failed: ${response.status}`);
  }
  const raw = (await response.json()) as { id?: string; state?: string };
  return { id: String(raw.id ?? ""), state: String(raw.state ?? "") };
}

function readFiniteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** Decimal text or `null`; anything else is malformed (`undefined`). */
function readDecimalText(value: unknown): string | null | undefined {
  if (value === null) {
    return null;
  }
  return typeof value === "string" && DECIMAL_TEXT.test(value)
    ? value
    : undefined;
}

/**
 * Validate a costs side-car body. A missing or wrong-typed field makes the
 * whole block unavailable rather than showing an invented number.
 */
export function readResearchCosts(raw: unknown): ResearchCosts | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const obj = raw as Record<string, unknown>;
  const stressedRaw = obj.stressed;
  if (
    stressedRaw === null ||
    typeof stressedRaw !== "object" ||
    Array.isArray(stressedRaw)
  ) {
    return null;
  }
  const stressedObj = stressedRaw as Record<string, unknown>;
  const feeBps = readFiniteNumber(obj.fee_bps);
  const slippageBps = readFiniteNumber(obj.slippage_bps);
  const slippageMult = readFiniteNumber(obj.slippage_mult);
  const fillCount = obj.fill_count === null ? null : readFiniteNumber(obj.fill_count);
  const factor = readFiniteNumber(stressedObj.factor);
  const stressedFeeBps = readFiniteNumber(stressedObj.fee_bps);
  const stressedSlippageBps = readFiniteNumber(stressedObj.slippage_bps);
  const stressedSlippageMult = readFiniteNumber(stressedObj.slippage_mult);
  const startingCash = readDecimalText(obj.starting_cash);
  const totalFees = readDecimalText(obj.total_fees);
  const netReturn = readDecimalText(obj.net_return_pct);
  const grossReturn = readDecimalText(obj.gross_return_pct);
  const stressedReturn = readDecimalText(stressedObj.return_pct);
  if (
    typeof obj.fee_model !== "string" ||
    feeBps === null ||
    slippageBps === null ||
    slippageMult === null ||
    (fillCount === null && obj.fill_count !== null) ||
    factor === null ||
    stressedFeeBps === null ||
    stressedSlippageBps === null ||
    stressedSlippageMult === null ||
    startingCash === undefined ||
    totalFees === undefined ||
    netReturn === undefined ||
    grossReturn === undefined ||
    stressedReturn === undefined
  ) {
    return null;
  }
  return {
    fee_model: obj.fee_model,
    fee_bps: feeBps,
    slippage_bps: slippageBps,
    slippage_mult: slippageMult,
    starting_cash: startingCash,
    fill_count: fillCount,
    total_fees: totalFees,
    net_return_pct: netReturn,
    gross_return_pct: grossReturn,
    stressed: {
      factor,
      fee_bps: stressedFeeBps,
      slippage_bps: stressedSlippageBps,
      slippage_mult: stressedSlippageMult,
      return_pct: stressedReturn,
    },
  };
}

function readObject(raw: unknown): Record<string, unknown> | null {
  return raw !== null && typeof raw === "object" && !Array.isArray(raw)
    ? (raw as Record<string, unknown>)
    : null;
}

/** A whole number (a timestamp, a count, a bar count); `undefined` otherwise. */
function readWhole(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) ? value : undefined;
}

/** A whole number or `null`; anything else is malformed (`undefined`). */
function readNullableWhole(value: unknown): number | null | undefined {
  return value === null ? null : readWhole(value);
}

/** Every named field as Decimal text, or `null` when any one is not. */
function readDecimalFields<K extends string>(
  obj: Record<string, unknown>,
  keys: readonly K[],
): Record<K, string> | null {
  const out = {} as Record<K, string>;
  for (const key of keys) {
    const text = readDecimalText(obj[key]);
    if (typeof text !== "string") {
      return null;
    }
    out[key] = text;
  }
  return out;
}

/** Every named field as Decimal text or `null`, or `null` when any one is malformed. */
function readNullableDecimalFields<K extends string>(
  obj: Record<string, unknown>,
  keys: readonly K[],
): Record<K, string | null> | null {
  const out = {} as Record<K, string | null>;
  for (const key of keys) {
    const text = readDecimalText(obj[key]);
    if (text === undefined) {
      return null;
    }
    out[key] = text;
  }
  return out;
}

const EXCURSION_FIELDS = ["mae_price", "mae_pct", "mfe_price", "mfe_pct"] as const;
const TRADE_DECIMAL_FIELDS = [
  "qty",
  "entry_price",
  "exit_price",
  "entry_fee",
  "exit_fee",
  "fees",
  "net_pnl",
  "return_pct",
  ...EXCURSION_FIELDS,
] as const;
const OPEN_TRADE_DECIMAL_FIELDS = ["qty", "entry_price", "entry_fee", ...EXCURSION_FIELDS] as const;
const RISK_DECIMAL_FIELDS = [
  "bars_per_year",
  "volatility_pct",
  "sharpe",
  "sortino",
  "win_rate_pct",
  "profit_factor",
  "expectancy",
] as const;

function readTrade(raw: unknown): ResearchTrade | null {
  const obj = readObject(raw);
  if (obj === null) {
    return null;
  }
  const decimals = readDecimalFields(obj, TRADE_DECIMAL_FIELDS);
  const stops = readNullableDecimalFields(obj, ["planned_stop", "stop_fill"] as const);
  const entry = readWhole(obj.entry_ts_ms);
  const exit = readWhole(obj.exit_ts_ms);
  const bars = readWhole(obj.bars_held);
  const kind = obj.exit_kind;
  if (
    decimals === null ||
    stops === null ||
    entry === undefined ||
    exit === undefined ||
    bars === undefined ||
    bars < 0 ||
    (kind !== "stop" && kind !== "signal")
  ) {
    return null;
  }
  return { entry_ts_ms: entry, exit_ts_ms: exit, bars_held: bars, exit_kind: kind, ...decimals, ...stops };
}

/** The open position, `null` when there is none, `undefined` when malformed. */
function readOpenTrade(raw: unknown): ResearchOpenTrade | null | undefined {
  if (raw === null) {
    return null;
  }
  const obj = readObject(raw);
  if (obj === null) {
    return undefined;
  }
  const decimals = readDecimalFields(obj, OPEN_TRADE_DECIMAL_FIELDS);
  const stop = readNullableDecimalFields(obj, ["planned_stop"] as const);
  const entry = readWhole(obj.entry_ts_ms);
  const bars = readWhole(obj.bars_held);
  if (decimals === null || stop === null || entry === undefined || bars === undefined || bars < 0) {
    return undefined;
  }
  return { entry_ts_ms: entry, bars_held: bars, ...decimals, ...stop };
}

function readMissedEntry(raw: unknown): ResearchMissedEntry | null {
  const obj = readObject(raw);
  const ts = obj === null ? undefined : readWhole(obj.ts_ms);
  const price = obj === null ? undefined : readDecimalText(obj.price);
  return ts === undefined || typeof price !== "string" ? null : { ts_ms: ts, price };
}

/** A list read item by item, `null` when the side-car sent null, `undefined` when malformed. */
function readList<T>(raw: unknown, readItem: (item: unknown) => T | null): T[] | null | undefined {
  if (raw === null) {
    return null;
  }
  if (!Array.isArray(raw)) {
    return undefined;
  }
  const out: T[] = [];
  for (const item of raw) {
    const parsed = readItem(item);
    if (parsed === null) {
      return undefined;
    }
    out.push(parsed);
  }
  return out;
}

function readRisk(raw: unknown): ResearchRisk | null {
  const obj = readObject(raw);
  if (obj === null) {
    return null;
  }
  const decimals = readNullableDecimalFields(obj, RISK_DECIMAL_FIELDS);
  const spell = readObject(obj.longest_drawdown);
  const returnCount = readWhole(obj.return_count);
  const tradeCount = readNullableWhole(obj.trade_count);
  const wins = readNullableWhole(obj.wins);
  const losses = readNullableWhole(obj.losses);
  if (
    decimals === null ||
    spell === null ||
    returnCount === undefined ||
    tradeCount === undefined ||
    wins === undefined ||
    losses === undefined
  ) {
    return null;
  }
  const bars = readWhole(spell.bars);
  const start = readNullableWhole(spell.start_ts_ms);
  const end = readNullableWhole(spell.end_ts_ms);
  const recovered = spell.recovered;
  if (
    bars === undefined ||
    start === undefined ||
    end === undefined ||
    (recovered !== null && typeof recovered !== "boolean")
  ) {
    return null;
  }
  return {
    return_count: returnCount,
    ...decimals,
    longest_drawdown: { bars, start_ts_ms: start, end_ts_ms: end, recovered },
    trade_count: tradeCount,
    wins,
    losses,
  };
}

/**
 * Validate an analytics side-car body. A missing or wrong-typed field makes
 * the whole block unavailable rather than showing an invented number.
 */
export function readResearchAnalytics(raw: unknown): ResearchAnalytics | null {
  const obj = readObject(raw);
  if (obj === null || typeof obj.basis !== "string" || typeof obj.tf !== "string") {
    return null;
  }
  const risk = readRisk(obj.risk);
  const trades = readList(obj.trades, readTrade);
  const openTrade = readOpenTrade(obj.open_trade);
  const missed = readList(obj.missed_entries, readMissedEntry);
  if (risk === null || trades === undefined || openTrade === undefined || missed === undefined) {
    return null;
  }
  const analytics: ResearchAnalytics = {
    basis: obj.basis,
    tf: obj.tf,
    trades,
    open_trade: openTrade,
    missed_entries: missed,
    risk,
  };
  // Added after the side-car first shipped: an older side-car has no block
  // and reads as it always did; a malformed one reads null (unavailable) on
  // its own and leaves the rest of the side-car shown.
  if (obj.uncertainty !== undefined) {
    analytics.uncertainty = readUncertainty(obj.uncertainty);
  }
  return analytics;
}

const UTC_MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;
// A drawdown is never below 0.
const UNSIGNED_DECIMAL_TEXT = /^\d+(\.\d+)?$/;
// The widest time a Date can hold, so every bar time has a UTC date.
const MAX_DATE_MS = 8.64e15;

/**
 * Validate a per-bar equity body (ADR 0814) for `jobId`. Anything missing,
 * wrong-typed, out of order or naming another job reads `null`: nothing is
 * drawn rather than a guessed figure. Rows are checked in place, not copied:
 * a long run has up to 1,000,000 of them.
 */
export function readTimedEquity(raw: unknown, jobId: string): TimedEquity | null {
  const obj = readObject(raw);
  if (obj === null || obj.schema_version !== "1" || obj.basis !== "backtest" || obj.job_id !== jobId) {
    return null;
  }
  const { run_id: runId, receipt_canonical_sha256: receipt, series_sha256: sealed, rows, months } = obj;
  if (
    typeof runId !== "string" ||
    typeof receipt !== "string" ||
    typeof sealed !== "string" ||
    ![runId, receipt, sealed].every((digest) => SHA256_HEX.test(digest)) ||
    !Array.isArray(rows) ||
    rows.length === 0 ||
    !Array.isArray(months) ||
    months.length === 0
  ) {
    return null;
  }
  for (const row of rows as unknown[]) {
    if (
      !Array.isArray(row) ||
      row.length !== 4 ||
      readWhole(row[0]) === undefined ||
      Math.abs(row[0] as number) > MAX_DATE_MS ||
      typeof row[1] !== "string" ||
      !DECIMAL_TEXT.test(row[1]) ||
      typeof row[2] !== "string" ||
      !DECIMAL_TEXT.test(row[2]) ||
      (row[3] !== null && (typeof row[3] !== "string" || !UNSIGNED_DECIMAL_TEXT.test(row[3])))
    ) {
      return null;
    }
  }
  let previous = "";
  for (const item of months as unknown[]) {
    const month = readObject(item);
    if (
      month === null ||
      typeof month.month !== "string" ||
      !UTC_MONTH.test(month.month) ||
      month.month <= previous ||
      typeof month.partial !== "boolean" ||
      typeof month.gap !== "boolean" ||
      // A gap month never has a return.
      (month.return_pct !== null &&
        (month.gap || typeof month.return_pct !== "string" || !DECIMAL_TEXT.test(month.return_pct)))
    ) {
      return null;
    }
    previous = month.month;
  }
  return {
    job_id: jobId,
    run_id: runId,
    receipt_canonical_sha256: receipt,
    series_sha256: sealed,
    rows: rows as TimedEquityRow[],
    months: months as TimedEquityMonth[],
  };
}

function readComparisonConditions(raw: unknown): RevisionComparisonConditions | null {
  const obj = readObject(raw);
  if (obj === null) {
    return null;
  }
  const texts = [obj.venue, obj.pair, obj.tf, obj.engine_version];
  const whole = [obj.fee_bps, obj.slippage_bps, obj.first_bar_ms, obj.last_bar_ms, obj.bar_count].map(readWhole);
  const bounds = [obj.from_ms, obj.to_ms, obj.holdout_from_ms, obj.holdout_to_ms].map(readNullableWhole);
  if (
    !texts.every((text) => typeof text === "string" && text !== "") ||
    typeof obj.data_manifest_sha256 !== "string" ||
    !SHA256_HEX.test(obj.data_manifest_sha256) ||
    whole.some((value) => value === undefined || value < 0) ||
    bounds.some((value) => value === undefined) ||
    Math.abs(obj.first_bar_ms as number) > MAX_DATE_MS ||
    Math.abs(obj.last_bar_ms as number) > MAX_DATE_MS ||
    (obj.bar_count as number) === 0 ||
    typeof obj.slippage_mult !== "string" ||
    !DECIMAL_TEXT.test(obj.slippage_mult) ||
    typeof obj.starting_cash !== "string" ||
    !DECIMAL_TEXT.test(obj.starting_cash)
  ) {
    return null;
  }
  return obj as RevisionComparisonConditions;
}

// A revision's saved time as its record states it, to the second in UTC.
const SAVED_AT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;

/** A listed difference: a path, and both values (text or `null`) or neither. */
function isComparisonDifference(raw: unknown): boolean {
  const obj = readObject(raw);
  if (obj === null || typeof obj.path !== "string" || obj.path === "") {
    return false;
  }
  return (
    (!("value" in obj) && !("this_result" in obj)) ||
    [obj.value, obj.this_result].every((text) => text === null || typeof text === "string")
  );
}

function readComparisonColumn(raw: unknown): RevisionComparisonColumn | null {
  const obj = readObject(raw);
  if (
    obj === null ||
    typeof obj.job_id !== "string" ||
    obj.job_id === "" ||
    ![obj.revision_id, obj.run_id, obj.receipt_canonical_sha256].every(
      (digest) => typeof digest === "string" && SHA256_HEX.test(digest),
    ) ||
    !(obj.saved_at === null || (typeof obj.saved_at === "string" && SAVED_AT.test(obj.saved_at))) ||
    ![obj.total_return_pct, obj.max_drawdown_pct, obj.exposure_pct].every(
      (figure) => typeof figure === "string" && DECIMAL_TEXT.test(figure),
    ) ||
    readWhole(obj.trade_count) === undefined ||
    (obj.trade_count as number) < 0 ||
    !Array.isArray(obj.differences) ||
    !obj.differences.every(isComparisonDifference) ||
    readWhole(obj.differences_unlisted) === undefined ||
    (obj.differences_unlisted as number) < 0
  ) {
    return null;
  }
  return obj as RevisionComparisonColumn;
}

const PLAIN_AMOUNT = /^\d+(\.\d+)?$/;

/** A plain decimal as a whole number of 10^-places, so sums and products stay exact. */
function scaledAmount(text: string, places: number): bigint {
  const [whole, fraction = ""] = text.split(".");
  return BigInt(whole + fraction.padEnd(places, "0"));
}

function readDepthBook(raw: unknown, barTs: number, used: boolean): RecordedDepth["book"] {
  if (!isRecord(raw)) {
    return null;
  }
  const { sequence, observed_ms: observedMs, age_ms: ageMs, truncated, book_sha256: digest } = raw;
  const whole = (value: unknown, low: number): value is number =>
    typeof value === "number" && Number.isSafeInteger(value) && value >= low;
  if (!whole(sequence, 1) || !whole(observedMs, 0) || !whole(ageMs, 0) || observedMs + ageMs !== barTs) {
    return null;
  }
  if (!used) {
    // Only a book too old to use is named without being used.
    return ageMs > RECORDED_DEPTH_MAX_AGE_MS
      ? { sequence, observed_ms: observedMs, age_ms: ageMs, truncated: null, book_sha256: null }
      : null;
  }
  return ageMs <= RECORDED_DEPTH_MAX_AGE_MS &&
    typeof truncated === "boolean" &&
    typeof digest === "string" &&
    SHA256_HEX.test(digest)
    ? { sequence, observed_ms: observedMs, age_ms: ageMs, truncated, book_sha256: digest }
    : null;
}

/**
 * The fill a recorded depth check walked, or `null` unless its amounts follow
 * exactly from the order at the run's fee rate: best price first, every
 * level's fee at that rate with no rounding, and the parts adding up to the
 * order. Nothing is rounded here; the text shown is the text served.
 */
function readDepthFill(
  raw: unknown,
  order: RecordedDepth["order"],
  feeBps: number,
  unused: string,
): RecordedDepth["fill"] {
  if (!isRecord(raw) || !Array.isArray(raw.legs)) {
    return null;
  }
  const { status, requested, filled, remaining, unfilled_because: because, fee, notional } = raw;
  const legs: RecordedDepthLeg[] = [];
  for (const leg of raw.legs as unknown[]) {
    if (!isRecord(leg) || ![leg.price, leg.quantity, leg.fee].every((v) => typeof v === "string" && PLAIN_AMOUNT.test(v))) {
      return null;
    }
    legs.push({ price: leg.price as string, quantity: leg.quantity as string, fee: leg.fee as string });
  }
  const texts = [requested, filled, remaining, fee, notional, unused, order.quantity];
  if (!texts.every((v): v is string => typeof v === "string" && PLAIN_AMOUNT.test(v))) {
    return null;
  }
  const all = [...(texts as string[]), ...legs.flatMap((leg) => [leg.price, leg.quantity, leg.fee])];
  const places = Math.max(...all.map((text) => text.split(".")[1]?.length ?? 0));
  const exact = (text: string): bigint => scaledAmount(text, places);
  const scale = 10n ** BigInt(places);
  const buy = order.side === "buy";
  let size = 0n;
  let fees = 0n;
  let value = 0n;
  let previous: bigint | null = null;
  for (const leg of legs) {
    const [price, quantity, cost] = [exact(leg.price), exact(leg.quantity), exact(leg.fee)];
    if (
      price === 0n ||
      quantity === 0n ||
      (previous !== null && (buy ? price <= previous : price >= previous)) ||
      cost * scale * 10000n !== price * quantity * BigInt(feeBps)
    ) {
      return null;
    }
    previous = price;
    size += quantity;
    fees += cost;
    value += price * quantity;
  }
  const [asked, got, left] = [exact(requested as string), exact(filled as string), exact(remaining as string)];
  const consistent =
    asked === exact(order.quantity) &&
    got + left === asked &&
    size === got &&
    fees === exact(fee as string) &&
    value === exact(notional as string) * scale &&
    status === (got === 0n ? "unfilled" : left === 0n ? "filled" : "partial") &&
    because === (left === 0n ? null : "end_of_recorded_depth");
  return consistent
    ? {
        status: status as "filled" | "partial" | "unfilled",
        requested: requested as string,
        filled: filled as string,
        remaining: remaining as string,
        unfilled_because: because as "end_of_recorded_depth" | null,
        fee: fee as string,
        notional: notional as string,
        legs,
      }
    : null;
}

/**
 * A recorded depth check of `barTs` in `jobId`, or `null`. A body for
 * another job or bar, wrong-typed, or whose fill does not add up reads
 * `null`: nothing is shown rather than a guessed figure.
 */
export function readRecordedDepth(raw: unknown, jobId: string, barTs: number): RecordedDepth | null {
  if (!isRecord(raw)) {
    return null;
  }
  const { job_id: job, bar_ts: at, venue, pair, fee_bps: feeBps, run_id: runId, order, stop_excluded: stopExcluded } = raw;
  const receipt = raw.receipt_canonical_sha256;
  if (
    job !== jobId ||
    at !== barTs ||
    typeof venue !== "string" ||
    venue === "" ||
    typeof pair !== "string" ||
    pair === "" ||
    typeof feeBps !== "number" ||
    !Number.isSafeInteger(feeBps) ||
    feeBps < 0 ||
    feeBps > 10000 ||
    typeof runId !== "string" ||
    !SHA256_HEX.test(runId) ||
    typeof receipt !== "string" ||
    !SHA256_HEX.test(receipt) ||
    typeof stopExcluded !== "boolean" ||
    !isRecord(order) ||
    (order.side !== "buy" && order.side !== "sell") ||
    typeof order.quantity !== "string" ||
    !PLAIN_AMOUNT.test(order.quantity) ||
    typeof order.price !== "string" ||
    !PLAIN_AMOUNT.test(order.price)
  ) {
    return null;
  }
  const shown = {
    job_id: jobId,
    bar_ts: barTs,
    venue,
    pair,
    fee_bps: feeBps,
    run_id: runId,
    receipt_canonical_sha256: receipt,
    order: { side: order.side, quantity: order.quantity, price: order.price } as RecordedDepth["order"],
    stop_excluded: stopExcluded,
  };
  if (raw.status === "unknown") {
    const { reason, book } = raw;
    if (typeof reason !== "string" || reason === "" || raw.fill !== null || raw.unused !== null) {
      return null;
    }
    const named = reason === "stale" ? readDepthBook(book, barTs, false) : null;
    if ((reason === "stale") !== (named !== null) || (named === null && book !== null)) {
      return null;
    }
    return { ...shown, status: "unknown", reason, book: named, fill: null, unused: null };
  }
  if (raw.status !== "compared" || raw.reason !== null || typeof raw.unused !== "string") {
    return null;
  }
  const book = readDepthBook(raw.book, barTs, true);
  const fill = readDepthFill(raw.fill, shown.order, feeBps, raw.unused);
  return book === null || fill === null
    ? null
    : { ...shown, status: "compared", reason: null, book, fill, unused: raw.unused };
}

/**
 * Validate a revision comparison body (V-09) for `jobId`. Anything missing,
 * wrong-typed, naming another job, or with the open result not first or a
 * revision twice reads `null`: no column is shown rather than a guessed one.
 */
export function readRevisionComparison(raw: unknown, jobId: string): RevisionComparison | null {
  const obj = readObject(raw);
  if (
    obj === null ||
    obj.schema_version !== "1" ||
    obj.basis !== "backtest" ||
    obj.job_id !== jobId ||
    typeof obj.strategy_id !== "string" ||
    obj.strategy_id === "" ||
    !Array.isArray(obj.columns) ||
    !Array.isArray(obj.left_out) ||
    readWhole(obj.unlisted) === undefined ||
    (obj.unlisted as number) < 0
  ) {
    return null;
  }
  const conditions = readComparisonConditions(obj.conditions);
  const columns = (obj.columns as unknown[]).map(readComparisonColumn);
  const leftOut = (obj.left_out as unknown[]).map((item) => {
    const entry = readObject(item);
    return entry !== null &&
      [entry.revision_id, entry.job_id, entry.reason].every((text) => typeof text === "string" && text !== "")
      ? (entry as RevisionComparisonLeftOut)
      : null;
  });
  if (
    conditions === null ||
    columns.length === 0 ||
    columns.some((column) => column === null) ||
    columns[0]?.job_id !== jobId ||
    new Set(columns.map((column) => column?.revision_id)).size !== columns.length ||
    leftOut.some((entry) => entry === null)
  ) {
    return null;
  }
  return {
    job_id: jobId,
    strategy_id: obj.strategy_id,
    conditions,
    columns: columns as RevisionComparisonColumn[],
    left_out: leftOut as RevisionComparisonLeftOut[],
    unlisted: obj.unlisted as number,
  };
}

function readMeanInterval(raw: unknown): ResearchMeanInterval | null | undefined {
  if (raw === null) {
    return null;
  }
  const obj = readObject(raw);
  if (obj === null) {
    return undefined;
  }
  const decimals = readDecimalFields(obj, ["z", "low_return_pct", "high_return_pct"] as const);
  const confidence = readWhole(obj.confidence_pct);
  if (decimals === null || confidence === undefined || typeof obj.method !== "string") {
    return undefined;
  }
  return { confidence_pct: confidence, method: obj.method, ...decimals };
}

/**
 * Validate the side-car's `uncertainty` block. Anything missing, wrong-typed
 * or inconsistent (an interval and a note at once, or neither) reads `null`:
 * unavailable, never a guessed figure.
 */
export function readUncertainty(raw: unknown): ResearchUncertainty | null {
  const obj = readObject(raw);
  if (obj === null) {
    return null;
  }
  const decimals = readNullableDecimalFields(obj, [
    "mean_return_pct",
    "stdev_return_pct",
    "stderr_return_pct",
  ] as const);
  const count = readWhole(obj.round_trips);
  const minimum = readWhole(obj.min_round_trips_for_interval);
  const interval = readMeanInterval(obj.interval);
  const note = obj.interval_note;
  if (
    decimals === null ||
    count === undefined ||
    count < 0 ||
    minimum === undefined ||
    interval === undefined ||
    (note !== null && typeof note !== "string") ||
    (interval === null) === (note === null)
  ) {
    return null;
  }
  return {
    round_trips: count,
    ...decimals,
    min_round_trips_for_interval: minimum,
    interval,
    interval_note: note,
  };
}

/** Longest label the screen shows; a longer one is not a label the server writes. */
const RUN_LABEL_MAX_LENGTH = 120;

function readLabelText(value: unknown): string | null | undefined {
  if (value === null) {
    return null;
  }
  return typeof value === "string" && value !== "" && value.length <= RUN_LABEL_MAX_LENGTH
    ? value
    : undefined;
}

/**
 * Validate a label body. A missing or malformed label, or a member list out
 * of order, makes the whole body unavailable rather than a guessed label.
 */
export function readResearchRunLabel(raw: unknown): ResearchRunLabel | null {
  const obj = readObject(raw);
  if (obj === null) {
    return null;
  }
  const label = readLabelText(obj.label);
  if (typeof label !== "string") {
    return null;
  }
  if (obj.members === null) {
    return { label, members: null };
  }
  if (!Array.isArray(obj.members)) {
    return null;
  }
  const members: Array<string | null> = [];
  for (const [position, rawMember] of obj.members.entries()) {
    const member = readObject(rawMember);
    const memberLabel = member === null ? undefined : readLabelText(member.label);
    if (member === null || member.index !== position || memberLabel === undefined) {
      return null;
    }
    members.push(memberLabel);
  }
  return { label, members };
}

function readFillLeg(raw: unknown): FillLeg | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const leg = raw as Record<string, unknown>;
  if (leg.side !== "buy" && leg.side !== "sell") {
    return null;
  }
  if (
    typeof leg.price !== "string" ||
    typeof leg.qty !== "string" ||
    typeof leg.fee !== "string" ||
    typeof leg.is_stop !== "boolean"
  ) {
    return null;
  }
  return {
    side: leg.side,
    price: leg.price,
    qty: leg.qty,
    fee: leg.fee,
    is_stop: leg.is_stop,
  };
}

function readFills(raw: unknown): ResearchFills | null {
  if (raw === null || typeof raw !== "object") {
    return null;
  }
  const fills = (raw as { fills?: unknown }).fills;
  if (fills === null || typeof fills !== "object" || Array.isArray(fills)) {
    return null;
  }
  const out: Record<string, FillLeg[]> = {};
  for (const [barTs, legs] of Object.entries(fills as Record<string, unknown>)) {
    if (!Array.isArray(legs)) {
      return null;
    }
    const parsed: FillLeg[] = [];
    for (const rawLeg of legs) {
      const leg = readFillLeg(rawLeg);
      if (leg === null) {
        return null;
      }
      parsed.push(leg);
    }
    out[barTs] = parsed;
  }
  return { fills: out };
}

async function postJson(url: string, body: unknown): Promise<unknown> {
  const response = await fetch(url, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw new Error(`request failed: ${response.status}`);
  }
  return await response.json();
}

const READ_DEADLINE_MS = 10000;

/** The `code` of an error body, or `null` when it names none or is not JSON. */
async function readErrorCode(response: Response, deadline: Promise<never>): Promise<string | null> {
  try {
    const body = (await Promise.race([response.json(), deadline])) as unknown;
    if (body !== null && typeof body === "object") {
      const code = (body as { code?: unknown }).code;
      return typeof code === "string" ? code : null;
    }
  } catch {
    // A body that is not JSON names no code; a deadline that passed is reported by the caller.
  }
  return null;
}

function scoredModels<T>(result: T | null, raw: unknown): T | null {
  const rows = (raw as { fill_models?: unknown } | null)?.fill_models;
  if (!result || !Array.isArray(rows)) return result;
  return { ...result, fill_models: rows.map((row) => row?.model) };
}

/** Attach model declarations only when the ordered list matches every scored ledger and interval. */
function portfolioModels(portfolio: ResearchPortfolio | null, raw: unknown): ResearchPortfolio | null {
  if (!portfolio?.pools) {
    return scoredModels(portfolio, raw);
  }
  const rows = isRecord(raw) ? raw.fill_models : null;
  if (!Array.isArray(rows) || rows.length !== portfolio.pools.length) return portfolio;

  const pools = portfolio.pools;
  const models = rows.map((row: unknown, index) => {
    const pool = pools[index];
    return pool.result && isRecord(row) && row.run_id === pool.run_id
      && isRecord(row.model) && row.model.timeframe === pool.result.timeframe ? row.model : null;
  });
  if (models.includes(null)) return portfolio;
  return {
    ...portfolio,
    pools: pools.map((pool, index) => ({ ...pool, fill_models: [models[index]] })),
  };
}

/**
 * Runs `read` against a deadline of `ms`: when it passes, the fetch is
 * aborted and the read rejects with "read timed out after <ms>ms". `read`
 * races each await against `deadline`. `signal`, when given, drops the read
 * early (its fetch is aborted).
 */
async function readWithin<T>(
  ms: number,
  signal: AbortSignal | undefined,
  read: (fetchSignal: AbortSignal, deadline: Promise<never>) => Promise<T>,
): Promise<T> {
  const controller = new AbortController();
  const drop = (): void => controller.abort();
  if (signal?.aborted) {
    drop();
  }
  signal?.addEventListener("abort", drop, { once: true });
  const timedOut = (): Error => new Error(`read timed out after ${ms}ms`);
  let expired = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      expired = true;
      reject(timedOut());
      controller.abort();
    }, ms);
  });
  try {
    return await read(controller.signal, deadline);
  } catch (err) {
    if (expired) {
      throw timedOut();
    }
    throw err;
  } finally {
    if (timer !== undefined) {
      clearTimeout(timer);
    }
    signal?.removeEventListener("abort", drop);
  }
}

async function getJson(url: string, models = false): Promise<unknown | null> {
  return readWithin(READ_DEADLINE_MS, undefined, async (signal, deadline) => {
    const response = (await Promise.race([
      fetch(url, {
        method: "GET",
        credentials: "include",
        headers: {
          "X-Krellbot-CSRF": getCsrf(),
          ...(models ? { "X-Krellbot-Fill-Models": "1" } : {}),
        },
        signal,
      }),
      deadline,
    ])) as Response;
    if (response.status === 404) {
      return null;
    }
    if (!response.ok) {
      // A conflict names why in its body (the house error shape); no other error body is read.
      const code = response.status === 409 ? await readErrorCode(response, deadline) : null;
      throw new ResearchReadFailed(response.status, code);
    }
    return (await Promise.race([response.json(), deadline])) as unknown;
  });
}

// A per-bar equity read waits its turn behind any other (ADR 0814) and is
// about 9.8 MB at 100,000 bars and 94 MB at the 1,000,000-bar cap, so it
// gets longer than the other reads' deadline.
const EQUITY_READ_DEADLINE_MS = 60000;

/**
 * `GET /api/v1/jobs/{id}/equity`. A 404 says why there is no series, from
 * its body's code; `signal` drops a read that is no longer wanted. Any other
 * error status throws `ResearchReadFailed`, as `getJson` does.
 */
async function getTimedEquity(jobId: string, signal?: AbortSignal): Promise<TimedEquityRead> {
  return readWithin(EQUITY_READ_DEADLINE_MS, signal, async (fetchSignal, deadline) => {
    const response = (await Promise.race([
      fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/equity`, {
        method: "GET",
        credentials: "include",
        headers: { "X-Krellbot-CSRF": getCsrf() },
        signal: fetchSignal,
      }),
      deadline,
    ])) as Response;
    if (response.status === 404) {
      const code = await readErrorCode(response, deadline);
      if (code === "equity_unreadable") return { status: "unreadable" };
      if (code === "not_found") return { status: "missing" };
      return { status: "unavailable" };
    }
    if (!response.ok) {
      throw new ResearchReadFailed(response.status, null);
    }
    const equity = readTimedEquity(await Promise.race([response.json(), deadline]), jobId);
    return equity === null ? { status: "unreadable" } : { status: "loaded", equity };
  });
}

// A comparison checks at most eight stored runs, comparing their bar times and
// reading each one's saved revision, saved time and costs record. Eight runs
// of 1,000,000 bars each took 0.46 s on a shared four-processor machine
// (docs/research-visuals.md). The server answers a second comparison at once
// with 429 rather than queue it, so a read never waits behind another.
const COMPARISON_READ_DEADLINE_MS = 30000;

/**
 * `GET /api/v1/jobs/{id}/revision-comparison` (V-09). A 409 says why the
 * result cannot be compared, a 429 that another comparison is running;
 * `signal` drops a read that is no longer wanted. Any other error status
 * throws `ResearchReadFailed`, as `getJson` does.
 */
async function getRevisionComparison(jobId: string, signal?: AbortSignal): Promise<RevisionComparisonRead> {
  return readWithin(COMPARISON_READ_DEADLINE_MS, signal, async (fetchSignal, deadline) => {
    const response = (await Promise.race([
      fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/revision-comparison`, {
        method: "GET",
        credentials: "include",
        headers: { "X-Krellbot-CSRF": getCsrf() },
        signal: fetchSignal,
      }),
      deadline,
    ])) as Response;
    if (response.status === 404) {
      return { status: "missing" };
    }
    if (response.status === 429) {
      return { status: "busy" };
    }
    if (response.status === 409) {
      const body = readObject(await Promise.race([response.json(), deadline]).catch(() => null));
      const reason = body?.code === "comparison_unavailable" ? body.reason : null;
      return typeof reason === "string" && reason !== "" ? { status: "refused", reason } : { status: "unreadable" };
    }
    if (!response.ok) {
      throw new ResearchReadFailed(response.status, null);
    }
    const comparison = readRevisionComparison(await Promise.race([response.json(), deadline]), jobId);
    return comparison === null ? { status: "unreadable" } : { status: "loaded", comparison };
  });
}

/**
 * `GET /api/v1/jobs/{id}/recorded-depth/{bar_ts}` (M-03b). A 409 says why
 * this bar's fill cannot be checked; `signal` drops a read that is no longer
 * wanted. A check reads the job's own records and a few rows of the capture
 * archive, so the short reads' deadline holds. Any other error status throws
 * `ResearchReadFailed`, as `getJson` does.
 */
async function getRecordedDepth(jobId: string, barTs: number, signal?: AbortSignal): Promise<RecordedDepthRead> {
  return readWithin(READ_DEADLINE_MS, signal, async (fetchSignal, deadline) => {
    const response = (await Promise.race([
      fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/recorded-depth/${barTs}`, {
        method: "GET",
        credentials: "include",
        headers: { "X-Krellbot-CSRF": getCsrf() },
        signal: fetchSignal,
      }),
      deadline,
    ])) as Response;
    if (response.status === 404) {
      return { status: "missing" };
    }
    if (response.status === 409) {
      const body = readObject(await Promise.race([response.json(), deadline]).catch(() => null));
      const reason = body?.code === "depth_comparison_unavailable" ? body.reason : null;
      return typeof reason === "string" && reason !== "" ? { status: "refused", reason } : { status: "unreadable" };
    }
    if (!response.ok) {
      throw new ResearchReadFailed(response.status, null);
    }
    const depth = readRecordedDepth(await Promise.race([response.json(), deadline]), jobId, barTs);
    return depth === null ? { status: "unreadable" } : { status: "loaded", depth };
  });
}

export function createHttpClient(): ResearchClient {
  return {
    async submitRun(request: RunRequest): Promise<ResearchJobSummary> {
      const body: Record<string, unknown> = {
        kind: "research.backtest",
        correlation_id: "research-ui",
        dataset_csv: request.datasetPath,
        fee_bps: request.feeBps,
        from_ms: request.fromMs,
        to_ms: request.toMs,
      };
      if (typeof request.slippageBps === "number") {
        body.slippage_bps = request.slippageBps;
      }
      if (request.packPath) {
        body.pack_path = request.packPath;
      }
      if (request.revisionId) {
        body.revision_id = request.revisionId;
      }
      if (request.venue) {
        body.venue = request.venue;
      }
      if (request.pair) {
        body.pair = request.pair;
      }
      if (typeof request.holdoutFromMs === "number") {
        body.holdout_from_ms = request.holdoutFromMs;
      }
      if (typeof request.holdoutToMs === "number") {
        body.holdout_to_ms = request.holdoutToMs;
      }
      if (request.confirmation === true) {
        body.confirmation = true;
      }
      const raw = (await postJson("/api/v1/research/jobs", body)) as {
        id?: string;
        state?: string;
      };
      return {
        id: String(raw.id ?? ""),
        state: String(raw.state ?? ""),
      };
    },
    async cancelJob(jobId: string): Promise<void> {
      await postJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/cancel`,
        {},
      );
    },
    async getResult(jobId: string): Promise<StoredResult | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/result`, true,
      );
      if (raw === null) {
        return null;
      }
      if (raw === null || typeof raw !== "object") {
        return null;
      }
      const obj = raw as { legacy_receipt?: unknown; trace?: unknown; fill_models?: unknown };
      if (!obj.legacy_receipt || typeof obj.legacy_receipt !== "object") {
        return null;
      }
      const trace = Array.isArray(obj.trace)
        ? (obj.trace as Array<Record<string, unknown>>)
        : [];
      return {
        ...(Array.isArray(obj.fill_models) && obj.fill_models.length === 1
          ? { fill_model: obj.fill_models[0]?.model }
          : {}),
        legacy_receipt: obj.legacy_receipt as Record<string, unknown>,
        trace,
      };
    },
    async getJob(jobId: string): Promise<ResearchJobSnapshot | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}`,
      );
      if (raw === null || typeof raw !== "object") {
        return null;
      }
      const obj = raw as {
        id?: unknown;
        state?: unknown;
        error?: unknown;
      };
      if (typeof obj.id !== "string" || typeof obj.state !== "string") {
        return null;
      }
      let error: { code: string; message: string } | undefined;
      if (obj.error && typeof obj.error === "object") {
        const e = obj.error as { code?: unknown; message?: unknown };
        if (typeof e.code === "string" && typeof e.message === "string") {
          error = { code: e.code, message: e.message };
        }
      }
      const snap: ResearchJobSnapshot = { id: obj.id, state: obj.state };
      if (error !== undefined) {
        snap.error = error;
      }
      const progress = readJobProgress((raw as { progress?: unknown }).progress);
      if (progress !== null) {
        snap.progress = progress;
      }
      return snap;
    },
    async getCosts(jobId: string): Promise<ResearchCosts | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/costs`,
      );
      return readResearchCosts(raw);
    },
    async getRun(jobId: string): Promise<ResearchRunIdentity | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/run`,
      );
      return readResearchRunIdentity(raw);
    },
    getTimedEquity,
    getRevisionComparison,
    getRecordedDepth,
    async getAnalytics(jobId: string): Promise<ResearchAnalytics | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/analytics`,
      );
      return readResearchAnalytics(raw);
    },
    async getRunLabel(jobId: string): Promise<ResearchRunLabel | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/label`,
      );
      return readResearchRunLabel(raw);
    },
    async getCoverage(jobId: string): Promise<ResearchCoverage | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/coverage`,
      );
      return readResearchCoverage(raw);
    },
    async submitBatch(request: BatchRunRequest): Promise<ResearchJobSummary> {
      const body: Record<string, unknown> = {
        kind: "research.batch",
        correlation_id: "research-ui",
        fee_bps: request.feeBps,
        members: request.members.map((member) => ({
          dataset_csv: member.datasetPath,
          from_ms: member.fromMs,
          to_ms: member.toMs,
          venue: member.venue,
          pair: member.pair,
          timeframe: member.timeframe,
        })),
      };
      if (typeof request.slippageBps === "number") {
        body.slippage_bps = request.slippageBps;
      }
      if (request.revisionId) {
        body.revision_id = request.revisionId;
      } else if (request.packPath) {
        body.pack_path = request.packPath;
      }
      if (typeof request.holdoutFromMs === "number") {
        body.holdout_from_ms = request.holdoutFromMs;
      }
      if (typeof request.holdoutToMs === "number") {
        body.holdout_to_ms = request.holdoutToMs;
      }
      const raw = (await postJson("/api/v1/research/jobs", body)) as {
        id?: string;
        state?: string;
      };
      return { id: String(raw.id ?? ""), state: String(raw.state ?? "") };
    },
    async getBatch(jobId: string): Promise<ResearchBatch | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/batch`, true,
      );
      return scoredModels(readResearchBatch(raw), raw);
    },
    async submitSweep(request: SweepRunRequest): Promise<ResearchJobSummary> {
      const body = gridJobBody("research.sweep", request);
      if (request.optimizer) body.optimizer = request.optimizer;
      if (request.costScenarios !== undefined && request.costScenarios.length > 0) {
        body.cost_scenarios = request.costScenarios.map((scenario) => ({
          fee_bps: scenario.feeBps,
          slippage_bps: scenario.slippageBps,
        }));
      } else {
        if (typeof request.feeBps === "number") {
          body.fee_bps = request.feeBps;
        }
        if (typeof request.slippageBps === "number") {
          body.slippage_bps = request.slippageBps;
        }
      }
      return await postRefusableJob(body, (code, message) => new SweepRefused(code, message));
    },
    async getSweep(jobId: string): Promise<ResearchSweep | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/sweep`, true,
      );
      return scoredModels(readResearchSweep(raw), raw);
    },
    async submitWalkForward(request: WalkForwardRunRequest): Promise<ResearchJobSummary> {
      const body = gridJobBody("research.walk_forward", request);
      body.in_sample_bars = request.inSampleBars;
      body.out_of_sample_bars = request.outOfSampleBars;
      if (request.profile !== undefined) {
        body.profile = request.profile;
      }
      if (request.costScenarios !== undefined && request.costScenarios.length > 0) {
        body.cost_scenarios = request.costScenarios.map((scenario) => ({
          fee_bps: scenario.feeBps,
          slippage_bps: scenario.slippageBps,
        }));
      } else {
        if (typeof request.feeBps === "number") {
          body.fee_bps = request.feeBps;
        }
        if (typeof request.slippageBps === "number") {
          body.slippage_bps = request.slippageBps;
        }
      }
      return await postRefusableJob(body, (code, message) => new WalkForwardRefused(code, message));
    },
    async getWalkForward(jobId: string): Promise<ResearchWalkForward | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/walk-forward`, true,
      );
      return scoredModels(readResearchWalkForward(raw), raw);
    },
    async submitPortfolio(request: PortfolioRunRequest): Promise<ResearchJobSummary> {
      const body: Record<string, unknown> = {
        kind: "research.portfolio",
        correlation_id: "research-ui",
        ...(request.pools ? {
          profile: "pools_v1",
          pools: request.pools.map((pool) => ({
            starting_capital: pool.startingCapital,
            packs: pool.packs.map((pack) => ({ revision_id: pack.revisionId, dataset_csv: pack.datasetPath })),
          })),
        } : {
          packs: request.packs.map((pack) => ({ revision_id: pack.revisionId, dataset_csv: pack.datasetPath })),
          starting_capital: request.startingCapital,
        }),
        from_ms: request.fromMs,
        to_ms: request.toMs,
      };
      if (typeof request.feeBps === "number") {
        body.fee_bps = request.feeBps;
      }
      if (typeof request.slippageBps === "number") {
        body.slippage_bps = request.slippageBps;
      }
      return await postRefusableJob(body, (code, message) => new PortfolioRefused(code, message));
    },
    async getPortfolio(jobId: string): Promise<ResearchPortfolio | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/portfolio`, true,
      );
      return portfolioModels(readResearchPortfolio(raw), raw);
    },
    async getResultDownload(jobId: string): Promise<Response> {
      const response = await fetch(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/result/download`,
        {
          method: "GET",
          credentials: "include",
          headers: {
            "X-Krellbot-CSRF": getCsrf(),
          },
        },
      );
      if (!response.ok) {
        throw new Error(`download failed: ${response.status}`);
      }
      return response;
    },
    async getWindowDownload(jobId: string): Promise<Response> {
      // Unbounded, like the canonical download beside it.
      const response = await fetch(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/result/window/download`,
        {
          method: "GET",
          credentials: "include",
          headers: {
            "X-Krellbot-CSRF": getCsrf(),
          },
        },
      );
      if (!response.ok) {
        // The route refuses in the house error shape, in fixed words; a session gate's answer is not one.
        let refusal: unknown = null;
        try {
          refusal = await response.json();
        } catch {
          refusal = null;
        }
        if (isRecord(refusal) && typeof refusal.code === "string" && typeof refusal.message === "string") {
          throw new WindowExportRefused(refusal.code, refusal.message);
        }
        throw new Error(`download failed: ${response.status}`);
      }
      return response;
    },
    async getFills(jobId: string): Promise<ResearchFills | null> {
      const raw = await getJson(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/fills`,
      );
      return readFills(raw);
    },
    async getPackMarkets(revisionId: string): Promise<PackMarket[] | null> {
      const raw = await getJson(
        `/api/v1/strategies/drafts/${encodeURIComponent(revisionId)}`,
      );
      return readPackMarkets(raw);
    },
    async getStrategyId(revisionId: string): Promise<string | null> {
      const raw = await getJson(
        `/api/v1/strategies/drafts/${encodeURIComponent(revisionId)}`,
      );
      return readPackStrategyId(raw);
    },
    async getHoldoutLocks(strategyId: string): Promise<HoldoutLocksRead> {
      let raw: unknown;
      try {
        raw = await getJson(
          `/api/v1/research/holdout-locks/${encodeURIComponent(strategyId)}`,
        );
      } catch (err) {
        if (
          err instanceof ResearchReadFailed &&
          err.status === 409 &&
          err.code === "holdout_locks_unreadable"
        ) {
          return HOLDOUT_LOCKS_UNREADABLE;
        }
        throw err;
      }
      return readHoldoutLocks(raw);
    },
  };
}
