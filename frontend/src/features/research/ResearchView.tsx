import { ExperimentPanel } from "./ExperimentPanel";
import { FillModel, ScoredModels } from "./FillModel";
import { WorkerCapacity } from "./WorkerCapacity";
import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type JSX,
} from "react";
import {
  RESEARCH_BATCH_MAX_MEMBERS,
  RESEARCH_BATCH_VENUES,
  RESEARCH_PORTFOLIO_MAX_PACKS,
  MAX_POOL_PACKS,
  PortfolioRefused,
  type PortfolioPackRequest,
  type PortfolioSeriesMismatch,
  type PortfolioRunRequest,
  type ResearchPortfolio,
  type ResearchPortfolioAttempt,
  type ResearchPortfolioOrderEntry,
  type ResearchPortfolioPack,
  type ResearchPortfolioPackCounts,
  type ResearchPortfolioResult,
  RESEARCH_DEFAULT_SLIPPAGE_BPS,
  RESEARCH_FEE_MODEL_LABEL,
  RESEARCH_SWEEP_MAX_COST_SCENARIOS,
  RESEARCH_SWEEP_MAX_SCENARIO_BPS,
  RESEARCH_SWEEP_MAX_TRIALS,
  RESEARCH_SWEEP_SELECTION_METRICS,
  RESEARCH_WALK_FORWARD_EXPANDED_MAX_FOLDS,
  RESEARCH_WALK_FORWARD_EXPANDED_MAX_TRIALS,
  RESEARCH_WALK_FORWARD_EXPANDED_PROFILE,
  RESEARCH_WALK_FORWARD_MAX_FOLDS,
  SweepRefused,
  WalkForwardRefused,
  WindowExportRefused,
  HOLDOUT_LOCKS_UNREADABLE,
  holdoutRevealWords,
  type BatchMemberRequest,
  type BatchRunRequest,
  type FillLeg,
  type HoldoutLock,
  type HoldoutLocks,
  type PackMarket,
  type ResearchAnalytics,
  type ResearchBatch,
  type ResearchBatchMember,
  readResearchCoverage,
  researchCoverageLine,
  researchCoverageMissingBars,
  researchCoverageMissingTitle,
  type ResearchClient,
  type ResearchCosts,
  type ResearchCoverage,
  type ResearchRunIdentity,
  type ResearchSweep,
  type ResearchSweepRef,
  type ResearchSweepScenario,
  type ResearchSweepTrial,
  type ResearchTrade,
  type SweepCostScenario,
  type SweepRunRequest,
  type ResearchWalkForward,
  type ResearchWalkForwardFold,
  type ResearchWalkForwardWindow,
  type WalkForwardRunRequest,
  type ResearchUncertainty,
  type StoredResult,
} from "./client";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { PageHeader } from "../../components/page/PageHeader";
import { getCsrf } from "../../session";
import { plainTime } from "../../components/format/timeFormat";
import {
  EquityCurveChart,
  readEquityCurve,
} from "./EquityCurveChart";
import { TimedEquity } from "./TimedEquity";
import { RevisionComparison } from "./RevisionComparison";
import { TradeCsvExport } from "./TradeCsvExport";
import {
  PriceWithTradesChart,
  type FillOverlay,
  type VisibleRange,
  placeFills,
  readPriceSeries,
  readTradeMarkers,
  type PricePoint,
} from "./PriceWithTradesChart";
import {
  exactTitle,
  formatMoney,
  formatPercent,
  formatPrice,
  formatQuantity,
  roundHalfEven,
} from "../../components/format/decimalFormat";
import { BarAndFills } from "./BarAndFills";
import { RecordedDepth } from "./RecordedDepth";
import { msToUtcFieldValue, ResearchDateWindow, utcFieldValueToMs } from "./ResearchDateWindow";
import { TraceCsvExport } from "./TraceCsvExport";
import { summarizeResearchJobError } from "./researchJobErrorLabel";
import { operatorTrigger, TRIGGER_KIND_WORDS } from "../strategies/explainPack";
import { PreviewChip } from "../../shell/PreviewChip";
import "./ResearchView.signal.css";
import "./ResearchView.local-preview.signal.css";
import "./ResearchView.batch.signal.css";
import "./ResearchView.resultLabel.signal.css";
import "./ResearchView.sweep.signal.css";
import "./ResearchView.walkForward.signal.css";
import { SeededStudy } from "./SeededStudy";
import "./ResearchView.portfolio.signal.css";

export type { ResearchClient, StoredResult } from "./client";

export type ResearchViewProps = {
  client: ResearchClient;
  revisionId?: string | null;
  openedJob?: { id: string } | null;
  onOpenStrategies?: () => void;
  onOpenMarkets?: () => void;
};

type TraceOperands = {
  left?: unknown;
  op?: unknown;
  right?: unknown;
  left_value?: unknown;
  right_value?: unknown;
};

type TraceCondition = {
  path?: unknown;
  outcome?: unknown;
  operands?: TraceOperands;
};

type TraceTarget = {
  long?: unknown;
  stop_price?: unknown;
  reason?: unknown;
};

type TraceBar = {
  protections?: { version?: unknown; status?: unknown; reason?: unknown };
  bar_ts?: unknown;
  input?: { close?: unknown };
  conditions?: TraceCondition[];
  target?: TraceTarget;
};

/** The run's simulated fills, read from GET /api/v1/jobs/{id}/fills. */
type FillsState =
  | { status: "loading" }
  | { status: "ready"; byBar: Record<string, FillLeg[]> }
  | { status: "unavailable" }
  | { status: "error"; message: string };

type MetricCell = {
  label: string;
  testId: string;
  value: string;
  source: string;
  /** The exact value, when the shown one is rounded. */
  title?: string;
};

/** The costs side-car read for the result on screen, if any. */
type CostsLoad =
  | { status: "loading" }
  | { status: "loaded"; costs: ResearchCosts }
  | { status: "unavailable" }
  | { status: "failed"; message: string };

/** The run record read for the result on screen (GET /api/v1/jobs/{id}/run). */
type RunIdentityLoad =
  | { status: "loading" }
  | { status: "loaded"; identity: ResearchRunIdentity }
  | { status: "unavailable" }
  | { status: "failed"; message: string };

/**
 * Whether the result on screen is development or a recorded confirmation
 * (GET /api/v1/jobs/{id}/label): the server's words, read with the run id.
 */
type RunLabelLoad =
  | { status: "loading" }
  | { status: "loaded"; label: string }
  | { status: "unavailable" }
  | { status: "failed"; message: string };

/** The trade list and risk metrics read for the result on screen (GET /api/v1/jobs/{id}/analytics). */
type AnalyticsLoad =
  | { status: "loading" }
  | { status: "loaded"; analytics: ResearchAnalytics }
  | { status: "unavailable" }
  | { status: "failed"; message: string };

/** The scored window's coverage read for the result on screen (GET /api/v1/jobs/{id}/coverage). */
type CoverageLoad =
  | { status: "loading" }
  | { status: "loaded"; coverage: ResearchCoverage }
  | { status: "unavailable" }
  | { status: "failed"; message: string };

const TRACE_ROW_HEIGHT = 24;
const TRACE_OVERSCAN_ROWS = 8;
const TRACE_VIEWPORT_HEIGHT = 480;

/** Truthful placeholder for an unset in-use/config value. */
const NOT_SET = "not set";

const EMPTY_STATE_COPY =
  "No research run yet. Submit a window to populate this view.";
const RESULT_HONESTY_COPY =
  "Backtest / pinned fixture — not live market performance.";
const SUBMITTING_STATE_COPY = "Submitting research run…";
const RESEARCH_EXPORT_RESULT_BUSY_LABEL = "Exporting result\u2026";
const RESEARCH_EXPORT_RESULT_NEXT_STEP =
  "Try Export result again. If it fails again, reload the page and open this result again.";
const RESEARCH_EXPORT_WINDOW_BUSY_LABEL = "Exporting window\u2026";
const RESEARCH_EXPORT_WINDOW_UNKNOWN =
  "This result keeps no readable bar times, so its exact window is unknown. Run the backtest again to export it.";
const RESEARCH_RUN_BUSY_LABEL = "Running\u2026";
const SUBMIT_FAILED_COPY =
  "Could not submit research run — check the workstation is running.";
const SLIPPAGE_ERROR = "Slippage basis points must be a nonnegative integer";

/**
 * KRELL-SIGNAL-20261010 research presentation. Every metric cell names the
 * real receipt field it reads and its unit, so a reader can tell a
 * percentage return from currency equity and an unavailable value from a
 * real zero. Values come from the existing receipt readers unchanged.
 */
function buildMetricCells(receipt: Record<string, unknown>): MetricCell[] {
  const equity = readEquity(receipt);
  const maxDrawdown = readMaxDrawdown(receipt);
  const maxDrawdownExact = readMaxDrawdown(receipt, true);
  const totalReturn = readPercentageMetric(receipt, "total_return_pct");
  const totalReturnExact = readExactPercentageMetric(receipt, "total_return_pct");
  const feeBps = formatMetric(receipt.fee_bps);
  const tradeCount = readTradeCount(receipt);
  const manifest = formatMetric(receipt.data_manifest_sha256);
  return [
    {
      label: "Total return (%)",
      testId: "research-result-total-return-pct",
      value: totalReturn,
      title: totalReturnExact !== "unavailable" ? totalReturnExact : undefined,
      source: "metrics.total_return_pct · percent",
    },
    {
      label: "Max drawdown",
      testId: "research-result-max-drawdown",
      value: maxDrawdown,
      title: maxDrawdownExact !== "unavailable" ? maxDrawdownExact : undefined,
      source: "metrics.max_drawdown_pct · percent",
    },
    {
      label: "Trade count",
      testId: "research-result-trade-count",
      value: tradeCount,
      source: "metrics.trade_count / trades · count",
    },
    {
      label: "CAGR (%)",
      testId: "research-result-cagr-pct",
      value: readPercentageMetric(receipt, "cagr_pct"),
      source:
        "metrics.cagr_pct · percent per year, unavailable under a day or with non-positive equity",
    },
    {
      label: "Exposure (%)",
      testId: "research-result-exposure-pct",
      value: readPercentageMetric(receipt, "exposure_pct"),
      source: "metrics.exposure_pct · percent of bars ending with a position",
    },
    {
      label: "Buy and hold return (%)",
      testId: "research-result-buy-and-hold-return-pct",
      value: readBuyAndHoldMetric(receipt, "total_return_pct"),
      source:
        "metrics.buy_and_hold.total_return_pct · percent, bought at the second bar's open with this run's fee and slippage, held to the last close",
    },
    {
      label: "Buy and hold CAGR (%)",
      testId: "research-result-buy-and-hold-cagr-pct",
      value: readBuyAndHoldMetric(receipt, "cagr_pct"),
      source: "metrics.buy_and_hold.cagr_pct · percent per year",
    },
    {
      label: "Fee basis points",
      testId: "research-result-fee-bps",
      value: feeBps,
      source: "receipt.fee_bps · basis points",
    },
    {
      label: "Equity",
      testId: "research-result-equity",
      value: equity,
      source: "receipt.equity · currency, absent in production receipts",
    },
    {
      label: "Data manifest sha256",
      testId: "research-result-data-manifest-sha256",
      value: manifest,
      source: "receipt.data_manifest_sha256 · sha256",
    },
  ];
}

function readStringField(value: string): string {
  return value;
}

function isIntegerString(value: string): boolean {
  return /^-?\d+$/.test(value);
}

/**
 * BUILD-RESEARCH-INPUTS-01: parse a REQUIRED integer setup field.
 * Blank, malformed, fractional, non-finite and unsafe-integer input
 * is refused — never silently coerced to zero, truncated or rounded.
 * The caller supplies the field-naming error text so the visible
 * alert always names the affected field.
 */
function parseRequiredIntegerField(
  raw: string,
  errorText: string,
): { ok: true; value: number } | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (!isIntegerString(trimmed)) {
    return { ok: false, error: errorText };
  }
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || !Number.isSafeInteger(parsed)) {
    return { ok: false, error: errorText };
  }
  return { ok: true, value: parsed };
}

function formatMetric(value: unknown): string {
  if (value === null || value === undefined) {
    return "unavailable";
  }
  if (typeof value === "number") {
    return String(value);
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  return "unavailable";
}

function readTradeCount(receipt: Record<string, unknown>): string {
  // Real engine receipts expose the count under ``metrics.trade_count``;
  // unit tests and the locked CLI receipt may also expose a top-level
  // ``trades`` array or a top-level ``trade_count`` number. Read all
  // three shapes so the UI displays a real value for both the
  // production receipt and the test fixture.
  const trades = receipt.trades;
  if (Array.isArray(trades)) {
    return String(trades.length);
  }
  const topLevelCount = receipt.trade_count;
  if (typeof topLevelCount === "number" && Number.isFinite(topLevelCount)) {
    return String(topLevelCount);
  }
  const metrics = receipt.metrics;
  if (metrics && typeof metrics === "object" && !Array.isArray(metrics)) {
    const metricCount = (metrics as Record<string, unknown>).trade_count;
    if (typeof metricCount === "number" && Number.isFinite(metricCount)) {
      return String(metricCount);
    }
  }
  return "unavailable";
}

function readMetrics(receipt: Record<string, unknown>): Record<string, unknown> | null {
  const metrics = receipt.metrics;
  if (metrics && typeof metrics === "object" && !Array.isArray(metrics)) {
    return metrics as Record<string, unknown>;
  }
  return null;
}

/**
 * A typed percentage metric exactly as the receipt states it: the `title`
 * of a rounded cell, which matches the CLI receipt and the export digit
 * for digit.
 */
function readExactPercentageMetric(receipt: Record<string, unknown>, key: string): string {
  const value = readMetrics(receipt)?.[key];
  return typeof value === "number" && Number.isFinite(value) ? String(value) : "unavailable";
}

function readPercentageMetric(
  receipt: Record<string, unknown>,
  key: string,
): string {
  // Production receipts carry typed percentage metrics under ``metrics``
  // (e.g. total_return_pct). Only a real finite number is displayed;
  // missing, null, wrong-shape, and non-finite values stay unavailable —
  // never a fabricated zero.
  const metrics = readMetrics(receipt);
  if (metrics === null) {
    return "unavailable";
  }
  return formatPercentValue(metrics[key]);
}

/**
 * A computed percentage with exactly two places (M39.41), rounded on its
 * digits; a value that is not a finite number stays unavailable.
 */
function formatPercentValue(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value)
    ? (roundHalfEven(String(value), 2) ?? "unavailable")
    : "unavailable";
}

function readObject(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function readBuyAndHold(receipt: Record<string, unknown>): Record<string, unknown> | null {
  return readObject(readMetrics(receipt)?.buy_and_hold);
}

/** A finite ``metrics.buy_and_hold`` percentage, else unavailable. */
function readBuyAndHoldMetric(receipt: Record<string, unknown>, key: string): string {
  return formatPercentValue(readBuyAndHold(receipt)?.[key]);
}

type PerYearRow = { year: string; strategy: string; buyAndHold: string };

function formatYearPct(value: unknown): string {
  return formatPercentValue(value);
}

/**
 * One row per UTC calendar year either ``per_year`` series names, oldest
 * first. A year a series lacks, or a value that is not a finite number,
 * reads unavailable — never zero.
 */
function readPerYearRows(receipt: Record<string, unknown>): PerYearRow[] {
  const strategy = readObject(readMetrics(receipt)?.per_year) ?? {};
  const buyAndHold = readObject(readBuyAndHold(receipt)?.per_year) ?? {};
  const years = new Set(
    [...Object.keys(strategy), ...Object.keys(buyAndHold)].filter((key) =>
      /^\d{4}$/.test(key),
    ),
  );
  return [...years].sort().map((year) => ({
    year,
    strategy: formatYearPct(strategy[year]),
    buyAndHold: formatYearPct(buyAndHold[year]),
  }));
}

/**
 * The round-trip sample behind the figures. Only the engine's own
 * ``metrics.trade_count`` (closed round trips) counts; a ``trades`` array
 * lists fill legs and is never read as round trips.
 */
function describeSample(receipt: Record<string, unknown>): string {
  const count = readMetrics(receipt)?.trade_count;
  const trips =
    typeof count === "number" && Number.isSafeInteger(count) && count >= 0
      ? `${count} round trip${count === 1 ? "" : "s"}`
      : "Round trips unavailable";
  const date = (value: unknown) =>
    typeof value === "string" && value ? value : "unavailable";
  return `${trips}, ${date(receipt.from)} to ${date(receipt.to)}; no statistical confidence computed`;
}

function readEquity(receipt: Record<string, unknown>): string {
  // DISC-EQUITY-UNIT: the locked receipt shape has no currency equity.
  // ``metrics.total_return_pct`` and ``equity_curve`` are percentage
  // return series, not cash, so they must never satisfy the Equity
  // metric; deriving cash from an assumed starting value is forbidden.
  // Only an explicit top-level ``equity`` field (older unit-test
  // fixtures) is displayed as-is.
  const topLevelEquity = receipt.equity;
  if (typeof topLevelEquity === "number" && Number.isFinite(topLevelEquity)) {
    return String(topLevelEquity);
  }
  if (typeof topLevelEquity === "string") {
    return topLevelEquity;
  }
  return "unavailable";
}

function readMaxDrawdown(receipt: Record<string, unknown>, exact = false): string {
  // ``metrics.max_drawdown_pct`` is a typed percentage: its finite value
  // is displayed with two places and explicit percent units (with `exact`,
  // every digit, for the cell's title). When it is absent the
  // legacy untyped top-level ``max_drawdown`` fixture value is preserved
  // verbatim — no invented currency/percent units are attached to it —
  // and otherwise the metric is unavailable.
  const metrics = readMetrics(receipt);
  if (metrics !== null) {
    const value = metrics.max_drawdown_pct;
    if (typeof value === "number" && Number.isFinite(value)) {
      return exact ? `${value}%` : (formatPercent(value) ?? "unavailable");
    }
  }
  return formatMetric(receipt.max_drawdown);
}

function readBarTs(bar: TraceBar, index: number): string {
  if (typeof bar.bar_ts === "number") {
    return String(bar.bar_ts);
  }
  if (typeof bar.bar_ts === "string") {
    return bar.bar_ts;
  }
  return String(index);
}

/**
 * A selected trace row. A chart open, or a press on a row without a time,
 * keeps the row's exact position: recordings may repeat a time, and a row
 * without one is labelled by its position, which a dated row can also
 * carry. A press on a dated row keeps only its label, which opens the
 * first row with that label.
 */
type BarPick = { label: string; index: number | null };

function hasBarTime(bar: TraceBar): boolean {
  return typeof bar.bar_ts === "number" || typeof bar.bar_ts === "string";
}

function readBarClose(bar: TraceBar): string {
  const close = bar.input?.close;
  if (typeof close === "number") {
    return String(close);
  }
  if (typeof close === "string") {
    return close;
  }
  return "unavailable";
}

function readOutcome(condition: TraceCondition): string {
  const outcome = condition.outcome;
  if (typeof outcome === "boolean") {
    return outcome ? "true" : "false";
  }
  if (typeof outcome === "number") {
    return String(outcome);
  }
  if (typeof outcome === "string") {
    return outcome;
  }
  return "unknown";
}

function readPath(condition: TraceCondition): string {
  const path = condition.path;
  if (typeof path === "string") {
    return path;
  }
  return "";
}

function formatOperand(token: unknown, value: unknown): string {
  if (typeof token === "number" && Number.isFinite(token)) {
    return String(token);
  }
  const shown =
    typeof value === "number" && Number.isFinite(value) ? String(value) : "unknown";
  return typeof token === "string" ? `${token} = ${shown}` : shown;
}

/** "close = 101.5 crosses_above sma2 = 100.25", or null without operands. */
function readOperands(condition: TraceCondition): string | null {
  const operands = condition.operands;
  if (!operands || typeof operands !== "object" || typeof operands.op !== "string") {
    return null;
  }
  return [
    formatOperand(operands.left, operands.left_value),
    operands.op,
    formatOperand(operands.right, operands.right_value),
  ].join(" ");
}

type StopLine = {
  stop: string;
  /** The same line with every digit, only when the shared price rule (M39.41) rounds it. */
  exactStop?: string;
};

/** One recorded stop read once, as its rounded line and, when that rounds, its exact line. */
function stopLine(bar: TraceBar | undefined, basis: string): StopLine {
  const price = bar?.target?.stop_price;
  const line = (value: string) => `Stop price: ${value} (${basis})`;
  if (typeof price !== "number" || !Number.isFinite(price)) {
    return { stop: line("unavailable") };
  }
  const exact = String(price);
  const shown = formatPrice(exact) ?? exact;
  return { stop: line(shown), exactStop: shown === exact ? undefined : line(exact) };
}

function readConfigHash(receipt: Record<string, unknown>): string {
  const sha = receipt.pack_sha256;
  return typeof sha === "string" && sha !== "" ? sha : "unavailable";
}

// Position after all fills at a timestamp, including an entry and stop
// on the same candle. Numeric order matters even when provider keys do not.
type Position = { at: number; long: boolean; lastBuyAt: string | null };

function fillHistory(fills: FillsState): Position[] {
  if (fills.status !== "ready") return [];
  let long = false;
  let lastBuyAt: string | null = null;
  return Object.keys(fills.byBar).map(Number).filter(Number.isFinite).sort((a, b) => a - b)
    .map(at => {
      for (const leg of fills.byBar[String(at)] ?? []) {
        if (leg.side === "buy" && Number(leg.qty) > 0) {
          long = true;
          lastBuyAt = String(at);
        } else if (leg.side === "sell") {
          long = false;
        }
      }
      return { at, long, lastBuyAt };
    });
}

function asOf(count: number, timeAt: (i: number) => number, time: number): number {
  let start = 0;
  let end = count;
  while (start < end) {
    const mid = Math.floor((start + end) / 2);
    if (timeAt(mid) <= time) start = mid + 1;
    else end = mid;
  }
  return start - 1;
}

// Binary search is safe only for strictly ordered, numeric timestamps.
// Keep the original first-match behavior for other stored results.
// A label names a row with a time; a row without one is picked by position.
function barLookup(trace: TraceBar[]) {
  const ordered = trace.every((bar, i) =>
    typeof bar.bar_ts === "number" && Number.isFinite(bar.bar_ts) &&
    (!i || bar.bar_ts > Number(trace[i - 1].bar_ts)));
  return (label: string): number => {
    if (!ordered) return trace.findIndex((row, i) => hasBarTime(row) && readBarTs(row, i) === label);
    const index = asOf(trace.length, i => Number(trace[i].bar_ts), Number(label));
    return index >= 0 && String(trace[index].bar_ts) === label ? index : -1;
  };
}

type BarDecision = StopLine & {
  decision: "enter" | "exit" | "hold" | "stay flat" | "unavailable" | "loading…";
  note: string;
  /** The bar's fill legs, or null when they are not known yet. */
  legs: FillLeg[] | null;
};

/**
 * Name what the backtest decided at the close of ``trace[index]``.
 *
 * The rule target (``target.reason`` and ``target.long``) says which rule
 * fired; it is long only on an entry signal, so it cannot tell a held
 * position from a flat one. The run's own fills supply that: the engine
 * enters only from flat, exits only while long, acts only when a later
 * bar exists, and ignores a bar's signal when its stop filled on that bar.
 *
 * A fill needs a signal on the bar before it, so up to and including the
 * first bar that could signal an entry (``firstEntryIndex``) the backtest
 * is flat with no fills, and the decision needs no fills. Past it, without
 * the run's fills the decision is unavailable, never guessed.
 */
function describeBarDecision(
  trace: TraceBar[],
  index: number,
  fills: FillsState,
  positions: Position[],
  findBar: ReturnType<typeof barLookup>,
  firstEntryIndex: number,
): BarDecision {
  const bar = trace[index];
  const reason = typeof bar.target?.reason === "string" ? bar.target.reason : null;
  const knownFlat = firstEntryIndex === -1 || index <= firstEntryIndex;
  if (reason === null) {
    return {
      decision: "unavailable",
      note: "This bar has no recorded rule target.",
      stop: "Stop price: unavailable",
      legs: knownFlat
        ? []
        : fills.status === "ready" && typeof bar.bar_ts === "number"
          ? fills.byBar[String(bar.bar_ts)] ?? []
          : null,
    };
  }
  let long = false;
  let lastBuyAt: string | null = null;
  let legs: FillLeg[] = [];
  if (!knownFlat) {
    if (fills.status === "loading") {
      return {
        decision: "loading…",
        note: "Reading this run's fills…",
        stop: "Stop price: loading…",
        legs: null,
      };
    }
    if (fills.status !== "ready" || typeof bar.bar_ts !== "number") {
      return {
        decision: "unavailable",
        note: "Without this run's fills, the backtest's position at this bar is unknown.",
        stop: "Stop price: unavailable",
        legs: null,
      };
    }
    const barTs = bar.bar_ts;
    const position = positions[asOf(positions.length, i => positions[i].at, barTs)];
    long = position?.long ?? false;
    lastBuyAt = position?.lastBuyAt ?? null;
    legs = fills.byBar[String(barTs)] ?? [];
  }
  // The engine sets the stop from the bar before the buy filled. Only the
  // branch taken reads a stop.
  const stopOfBuy = (basis: string): StopLine => {
    const buyIndex = lastBuyAt === null ? -1 : findBar(lastBuyAt);
    return stopLine(buyIndex > 0 ? trace[buyIndex - 1] : undefined, basis);
  };
  const hasNextBar = index + 1 < trace.length;

  if (legs.some((leg) => leg.side === "sell" && leg.is_stop)) {
    return {
      decision: "stay flat",
      note: "The stop closed the position on this bar, so this bar's signal is not acted on.",
      ...stopOfBuy("hit on this bar"),
      legs,
    };
  }
  if (!long) {
    if (reason === "entry" && bar.target?.long === true && hasNextBar) {
      const guard = bar.protections;
      if (guard !== undefined && (guard?.version !== 1 || guard.status !== "clear")) {
        const label = new Map([
          ["cooldown", "cooldown"],
          ["stoploss_guard", "stop-loss guard"],
          ["drawdown_lock", "drawdown lock"],
          ["low_profit_lock", "low-profit lock"],
        ]).get(typeof guard?.reason === "string" ? guard.reason : "");
        return {
          decision: "stay flat",
          note: guard?.version === 1 && guard.status === "locked" && label
            ? `The entry rule fired, but the ${label} blocked the buy.`
            : "Entry protection evidence is unavailable. The buy is held.",
          stop: "Stop price: none (no open position)",
          legs,
        };
      }
      return {
        decision: "enter",
        note: "The entry rule fired while flat, so a buy is scheduled for the next bar's open.",
        ...stopLine(bar, "set from this bar's close"),
        legs,
      };
    }
    const note =
      reason === "warmup"
        ? "Indicators are still warming up, so no rule can fire."
        : reason === "entry" && !hasNextBar
          ? "No later bar in this window, so this entry signal cannot fill."
          : reason === "exit"
            ? "The exit rule fired, but there is no position to sell."
            : "Flat at this close with no entry signal.";
    return { decision: "stay flat", note, stop: "Stop price: none (no open position)", legs };
  }
  const resting = stopOfBuy(`resting since the buy on bar ${lastBuyAt}`);
  if (reason === "exit" && hasNextBar) {
    return {
      decision: "exit",
      note: "The exit rule fired while long, so a sell is scheduled for the next bar's open.",
      ...resting,
      legs,
    };
  }
  const note =
    reason === "exit"
      ? "No later bar in this window, so this exit signal cannot fill."
      : reason === "entry"
        ? "The entry rule fired, but the backtest is already long, so it keeps the position."
        : "Long at this close with no exit signal, so the backtest keeps the position.";
  return { decision: "hold", note, ...resting, legs };
}

/**
 * One fill leg, each value read once: the quantity and the price as sent up
 * to 8 places (rounded only past 8) and the fee in cents (M39.41). `exact`
 * is the same line with the wire values.
 */
function formatFillLeg({ side, qty, price, fee, is_stop }: FillLeg): { shown: string; exact: string } {
  const line = (amount: string, at: string, cost: string) =>
    `${side} ${amount} @ ${at} · fee ${cost}${is_stop ? " · stop" : ""}`;
  return {
    shown: line(formatQuantity(qty) ?? qty, formatPrice(price) ?? price, formatMoney(fee, "") ?? fee),
    exact: line(qty, price, fee),
  };
}

/**
 * What this run's fills record on the bar after ``trace[index]``, where the
 * decision scheduled an order. The record does not link a fill to a rule: a
 * stop can sell first, and a buy the balance cannot fund records nothing.
 * So each leg is listed as recorded, with every digit in `title`. A row is
 * matched as `BarAndFills` matches it, and an unread or unmatched record is
 * named, never reported as no fill.
 */
function nextBarFills(trace: TraceBar[], index: number, fills: FillsState): { text: string; title?: string } {
  if (fills.status === "loading") return { text: "Reading this run's fills for the next bar…" };
  if (fills.status !== "ready") return { text: "This run's fills are unavailable, so the next bar's fills are unknown." };
  const stamp = trace[index + 1]?.bar_ts;
  if (typeof stamp !== "number" || !Number.isFinite(stamp)) {
    return { text: "The next row has no time, so the run's fills cannot be matched to it." };
  }
  if (trace.some((row, at) => at !== index + 1 && row.bar_ts === stamp)) {
    return {
      text: "Another row in this trace has the same time as the next row, so the run's fills cannot say which row they belong to.",
    };
  }
  const legs = fills.byBar[String(stamp)] ?? [];
  if (legs.length === 0) return { text: "No fill is recorded on the next bar." };
  const lines = legs.map(formatFillLeg);
  const shown = lines.map((line) => line.shown).join("; ");
  const exact = lines.map((line) => line.exact).join("; ");
  return { text: `Recorded on the next bar: ${shown}`, title: exact !== shown ? exact : undefined };
}

/** The strategy's holdout locks, as read for the revision on screen. */
type HoldoutLocksLoad =
  | { status: "loading" }
  | { status: "loaded"; locks: HoldoutLocks }
  | { status: "unreadable" }
  | { status: "unavailable" };

const CONFIRMATION_NOTE =
  "Scores the locked holdout. Krellbot records every confirmation run as a reveal.";
const NO_LOCK_TO_CONFIRM = "No holdout locked yet, so there is nothing to confirm.";
const LOCKS_UNREADABLE_CAUTION =
  "The holdout lock file can't be read, so every research run is refused until it is restored.";
// What the job-record cross-check shows, and what it does not do.
const REVEALS_MISSING_CAUTION =
  "The lock file shows fewer reveals than this strategy's confirmation runs recorded. It may have been edited or deleted. This is a warning only: runs are not refused, and a lock with no reveals leaves no record to compare.";

/** "Locked holdout · kraken SUIUSD 1h: Mar 2, 8:00 AM → Mar 2, 11:00 AM", with the exact stamps for a title. */
function holdoutLockLine(lock: HoldoutLock): { text: string; title: string } {
  const from = plainTime(lock.holdout_from_ms);
  const to = plainTime(lock.holdout_to_ms);
  return {
    text: `Locked holdout · ${lock.venue} ${lock.pair} ${lock.tf}: ${from.text} → ${to.text}`,
    title: `${from.iso ?? lock.holdout_from_ms} → ${to.iso ?? lock.holdout_to_ms}`,
  };
}

export function ResearchView({
  client,
  revisionId,
  openedJob,
  onOpenStrategies,
  onOpenMarkets,
}: ResearchViewProps): JSX.Element {
  const resultsHeading = useRef<HTMLHeadingElement>(null);
  const [datasetPath, setDatasetPath] = useState("");
  const [packPath, setPackPath] = useState("");
  // The saved revision's markets, read from the engine. The person picks one
  // when there are several; the first is the default.
  const [markets, setMarkets] = useState<PackMarket[]>([]);
  const [marketIndex, setMarketIndex] = useState(0);
  const [feeBps, setFeeBps] = useState("");
  // Blank keeps the engine default; the request then names no slippage.
  const [slippageBps, setSlippageBps] = useState("");
  const [fromMs, setFromMs] = useState("");
  const [toMs, setToMs] = useState("");
  const [holdoutFrom, setHoldoutFrom] = useState("");
  const [holdoutTo, setHoldoutTo] = useState("");
  // UTC date/time mirror state for the scored window and holdout bounds.
  // ``editedUtcLast`` records which control drove the current value so a
  // controlled edit in either direction is echoed losslessly into the
  // other without a feedback loop or a silent reformat.
  const [fromUtc, setFromUtc] = useState("");
  const [toUtc, setToUtc] = useState("");
  const [holdoutFromUtc, setHoldoutFromUtc] = useState("");
  const [holdoutToUtc, setHoldoutToUtc] = useState("");
  const [fromEditedUtcLast, setFromEditedUtcLast] = useState(false);
  const [toEditedUtcLast, setToEditedUtcLast] = useState(false);
  const [holdoutFromEditedUtcLast, setHoldoutFromEditedUtcLast] = useState(false);
  const [holdoutToEditedUtcLast, setHoldoutToEditedUtcLast] = useState(false);
  // A confirmation run scores the locked holdout and is recorded as a reveal.
  // It is asked for one run at a time: Run clears it.
  const [confirmation, setConfirmation] = useState(false);
  // The saved revision's strategy id, which names its holdout locks.
  const [strategyRead, setStrategyRead] = useState<
    { revisionId: string; id: string | null } | null
  >(null);
  const strategyId =
    revisionId && strategyRead !== null && strategyRead.revisionId === revisionId
      ? strategyRead.id
      : null;
  // The strategy's locks, read again whenever a job ends (a run can lock or reveal).
  const [locksRead, setLocksRead] = useState<
    { strategyId: string; load: HoldoutLocksLoad } | null
  >(null);
  const [locksVersion, setLocksVersion] = useState(0);
  // The strategy's locks for the market the next run uses (every market when none is read).
  const locksLoad =
    strategyId !== null && locksRead !== null && locksRead.strategyId === strategyId
      ? locksRead.load
      : null;
  const holdoutMarket = markets[marketIndex] ?? markets[0];
  const marketLocks =
    locksLoad !== null && locksLoad.status === "loaded"
      ? locksLoad.locks.locks.filter(
          (lock) =>
            holdoutMarket === undefined ||
            (lock.venue === holdoutMarket.venue && lock.pair === holdoutMarket.pair),
        )
      : null;
  // With the market's locks read and none there, a confirmation run has nothing to confirm.
  const confirmationUnavailable = marketLocks !== null && marketLocks.length === 0;
  const confirming = confirmation && !confirmationUnavailable;
  const [jobId, setJobId] = useState<string | null>(null);
  // The last run submitted here, and why it cannot be compared with other
  // saved revisions when its request already says so (V-09).
  const [submittedRun, setSubmittedRun] = useState<{ id: string; refusal: string | null } | null>(null);
  const jobIdRef = useRef<string | null>(null);
  // issue282 D-cancel-late-503: jobIdRef tracks the poll loop's identity
  // and is deliberately NOT cleared by handleCancel (the loop keeps its
  // BASE behavior, including displaying a late passing result after
  // Cancel). The live jobId STATE is the user-facing identity — Cancel
  // clears it — so the automatic result-read failure path mirrors it here
  // to recognize a cancelled job as stale without touching any other
  // guard.
  const liveJobIdRef = useRef<string | null>(null);
  const [storedResult, setStoredResult] = useState<StoredResult | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  // Honest-state tracking for the result area. ``submitting`` covers only
  // the in-flight client.submitRun call; ``submitFailed`` is set only when
  // that call rejects, so setup-validation refusals (which keep the real
  // field-naming alert) are never mislabeled as a workstation failure.
  const [submitting, setSubmitting] = useState(false);
  const runInFlight = useRef(false);
  const [runStatus, setRunStatus] = useState("");
  const [submitFailed, setSubmitFailed] = useState(false);
  const [jobError, setJobError] = useState<
    { code: string; message: string } | null
  >(null);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  // Every result read and every clearing of the result takes the next
  // number when it starts. An answer shows only if nothing that started
  // after it is on screen, and a "no result yet" answer (null) never shows.
  // Whatever shows next ends a Load result error. The number on screen keys
  // the selected bar and its fills read, so each result shown starts with
  // neither, even when the client answers with the same object again.
  const reads = useRef(0);
  const onScreen = useRef(0);
  const [loadId, setLoadId] = useState(0);
  const showResult = useCallback((read: number, result: StoredResult | null): void => {
    if (read < onScreen.current) return;
    onScreen.current = read;
    setLoadId(read);
    setStoredResult(result);
    setLoadError(null);
  }, []);
  const clearResult = useCallback((): void => showResult(++reads.current, null), [showResult]);
  const newestLoad = useRef(0);
  // Cost figures belong to the stored result on screen. Any change of that
  // result (a new run, another job, a reload) drops them; a late read for
  // a replaced result is ignored by its token.
  const [costsLoad, setCostsLoad] = useState<
    { token: object; load: CostsLoad } | null
  >(null);
  const [costsResult, setCostsResult] = useState<StoredResult | null>(null);
  if (costsResult !== storedResult) {
    setCostsResult(storedResult);
    setCostsLoad(null);
  }
  // The run record names the job behind the result on screen; like the cost
  // figures it is read on request, and any change of that result drops it.
  const [runLoad, setRunLoad] = useState<
    { token: object; load: RunIdentityLoad } | null
  >(null);
  const [runResult, setRunResult] = useState<StoredResult | null>(null);
  if (runResult !== storedResult) {
    setRunResult(storedResult);
    setRunLoad(null);
  }
  // The run's development or confirmation label: read with the run identity
  // and dropped with the result it names.
  const [labelLoad, setLabelLoad] = useState<
    { token: object; load: RunLabelLoad } | null
  >(null);
  const [labelResult, setLabelResult] = useState<StoredResult | null>(null);
  if (labelResult !== storedResult) {
    setLabelResult(storedResult);
    setLabelLoad(null);
  }
  // Trades and risk metrics, like the cost figures: read on request for the
  // result on screen, and dropped with it.
  const [analyticsLoad, setAnalyticsLoad] = useState<
    { token: object; load: AnalyticsLoad } | null
  >(null);
  const [analyticsResult, setAnalyticsResult] = useState<StoredResult | null>(null);
  if (analyticsResult !== storedResult) {
    setAnalyticsResult(storedResult);
    setAnalyticsLoad(null);
  }
  // The scored window's coverage, read on request like the run record and
  // dropped with the result it describes.
  const [coverageLoad, setCoverageLoad] = useState<
    { token: object; load: CoverageLoad } | null
  >(null);
  const [coverageResult, setCoverageResult] = useState<StoredResult | null>(null);
  if (coverageResult !== storedResult) {
    setCoverageResult(storedResult);
    setCoverageLoad(null);
  }
  // Export result and the exact-window export (ADR 0718), each kept with the result it exports.
  const resultExport = useResultExport(storedResult);
  const windowExport = useResultExport(storedResult);

  useEffect(() => {
    // An already empty list stays the same array, so mounting with no
    // markets commits once instead of twice.
    setMarkets((previous) => (previous.length === 0 ? previous : []));
    setMarketIndex(0);
    const readMarkets = client.getPackMarkets;
    if (!revisionId || readMarkets === undefined) {
      return;
    }
    let current = true;
    readMarkets.call(client, revisionId).then(
      (found) => {
        if (current && found !== null) {
          setMarkets(found);
        }
      },
      () => {},
    );
    return () => {
      current = false;
    };
  }, [client, revisionId]);

  useEffect(() => {
    const readStrategyId = client.getStrategyId;
    if (!revisionId || readStrategyId === undefined) {
      return;
    }
    let current = true;
    readStrategyId.call(client, revisionId).then(
      (id) => {
        if (current) setStrategyRead({ revisionId, id });
      },
      () => {
        if (current) setStrategyRead({ revisionId, id: null });
      },
    );
    return () => {
      current = false;
    };
  }, [client, revisionId]);

  useEffect(() => {
    const readLocks = client.getHoldoutLocks;
    if (strategyId === null || readLocks === undefined) {
      return;
    }
    let current = true;
    // A reread keeps the lock on screen until the new answer arrives.
    setLocksRead((prev) =>
      prev !== null && prev.strategyId === strategyId
        ? prev
        : { strategyId, load: { status: "loading" } },
    );
    readLocks.call(client, strategyId).then(
      (locks) => {
        if (current) {
          setLocksRead({
            strategyId,
            load:
              locks === HOLDOUT_LOCKS_UNREADABLE
                ? { status: "unreadable" }
                : locks === null
                  ? { status: "unavailable" }
                  : { status: "loaded", locks },
          });
        }
      },
      () => {
        if (current) setLocksRead({ strategyId, load: { status: "unavailable" } });
      },
    );
    return () => {
      current = false;
    };
  }, [client, strategyId, locksVersion]);

  // Explicit Jobs selection replaces the visible result, not the saved
  // strategy or the form. Never submit a new run to reopen stored evidence.
  useEffect(() => {
    if (!openedJob) return;
    const id = openedJob.id;
    let current = true;
    jobIdRef.current = id;
    liveJobIdRef.current = id;
    setJobId(id);
    clearResult();
    const read = ++reads.current;
    setJobError(null);
    setSubmitError(null);
    setSubmitFailed(false);
    setLoadError(null);
    setCancelError(null);
    void client.getResult(id).then((result) => {
      if (current && liveJobIdRef.current === id && result !== null) showResult(read, result);
    }, (err: unknown) => {
      if (current && liveJobIdRef.current === id) {
        setJobError({
          code: "result_read_failed",
          message: `Reading the saved result failed (${err instanceof Error ? err.message : String(err)}) — use Load result to retry`,
        });
      }
    });
    return () => { current = false; };
  }, [client, openedJob]);

  // UTC date/time <-> exact millisecond echoing. Each bound keeps a single
  // source of truth: when the UTC control was edited last it owns the value
  // and the advanced field shows its exact integer milliseconds (or is
  // cleared when the text is not yet a valid UTC instant); when the advanced
  // field was edited last it owns the value and the UTC control shows the
  // exact UTC instant. No local-timezone conversion is ever applied.
  const handleFromUtcChange = (text: string): void => {
    setFromUtc(text);
    setFromEditedUtcLast(true);
    const ms = utcFieldValueToMs(text);
    setFromMs(ms === null ? "" : String(ms));
  };
  const handleToUtcChange = (text: string): void => {
    setToUtc(text);
    setToEditedUtcLast(true);
    const ms = utcFieldValueToMs(text);
    setToMs(ms === null ? "" : String(ms));
  };
  const handleHoldoutFromUtcChange = (text: string): void => {
    setHoldoutFromUtc(text);
    setHoldoutFromEditedUtcLast(true);
    const ms = utcFieldValueToMs(text);
    setHoldoutFrom(ms === null ? "" : String(ms));
  };
  const handleHoldoutToUtcChange = (text: string): void => {
    setHoldoutToUtc(text);
    setHoldoutToEditedUtcLast(true);
    const ms = utcFieldValueToMs(text);
    setHoldoutTo(ms === null ? "" : String(ms));
  };

  const handleRun = async (): Promise<void> => {
    if (runInFlight.current) return;
    // BUILD-RESEARCH-INPUTS-01: validate the required fee/date setup
    // fields BEFORE clearing any current result/selection. A refused
    // setup must not submit a job, fabricate a job id, or discard the
    // current job identity/result/decision/export.
    const feeField = parseRequiredIntegerField(
      feeBps,
      "Fee basis points must be a nonnegative integer",
    );
    if (!feeField.ok) {
      setSubmitError(feeField.error);
      return;
    }
    const feeBpsValue = feeField.value;
    if (feeBpsValue < 0) {
      setSubmitError("Fee basis points must be a nonnegative integer");
      return;
    }
    // Optional: blank keeps the engine default; filled must be a
    // nonnegative safe integer, never coerced or rounded.
    let slippageBpsValue: number | null = null;
    if (slippageBps.trim() !== "") {
      const slippageField = parseRequiredIntegerField(slippageBps, SLIPPAGE_ERROR);
      if (!slippageField.ok) {
        setSubmitError(slippageField.error);
        return;
      }
      if (slippageField.value < 0) {
        setSubmitError(SLIPPAGE_ERROR);
        return;
      }
      slippageBpsValue = slippageField.value;
    }
    const fromField = parseRequiredIntegerField(
      fromMs,
      "From must be an integer timestamp",
    );
    if (!fromField.ok) {
      setSubmitError(fromField.error);
      return;
    }
    const toField = parseRequiredIntegerField(
      toMs,
      "To must be an integer timestamp",
    );
    if (!toField.ok) {
      setSubmitError(toField.error);
      return;
    }
    if (fromField.value > toField.value) {
      setSubmitError(
        "From must be less than or equal to To for the inclusive scored window",
      );
      return;
    }
    const holdoutFromTrimmed = holdoutFrom.trim();
    const holdoutToTrimmed = holdoutTo.trim();
    const holdoutFromFilled = holdoutFromTrimmed !== "";
    const holdoutToFilled = holdoutToTrimmed !== "";
    if (holdoutFromFilled && !isIntegerString(holdoutFromTrimmed)) {
      setSubmitError("holdout bound must be an integer");
      return;
    }
    if (holdoutToFilled && !isIntegerString(holdoutToTrimmed)) {
      setSubmitError("holdout bound must be an integer");
      return;
    }
    if (holdoutFromFilled !== holdoutToFilled) {
      setSubmitError("holdout bounds must both be set");
      return;
    }
    // issue149: a FILLED optional holdout bound must additionally be a
    // finite safe integer before any result/selection is cleared or a
    // request is built. Plain Number() conversion would silently round
    // unsafe integer text (9007199254740993 -> 9007199254740992) and
    // turn arbitrarily long digit text into Infinity. Blank stays an
    // optional omission; required-field semantics are untouched.
    let holdoutFromValue: number | null = null;
    let holdoutToValue: number | null = null;
    if (holdoutFromFilled && holdoutToFilled) {
      const holdoutFromField = parseRequiredIntegerField(
        holdoutFromTrimmed,
        "Holdout from must be a finite safe integer",
      );
      if (!holdoutFromField.ok) {
        setSubmitError(holdoutFromField.error);
        return;
      }
      holdoutFromValue = holdoutFromField.value;
      const holdoutToField = parseRequiredIntegerField(
        holdoutToTrimmed,
        "Holdout to must be a finite safe integer",
      );
      if (!holdoutToField.ok) {
        setSubmitError(holdoutToField.error);
        return;
      }
      holdoutToValue = holdoutToField.value;
      // Swapped bounds would lock a holdout that guards nothing.
      if (holdoutFromValue > holdoutToValue) {
        setSubmitError("Holdout from must be on or before holdout to");
        return;
      }
    }
    setSubmitError(null);
    setJobError(null);
    clearResult();
    try {
      const request: Parameters<ResearchClient["submitRun"]>[0] = {
        datasetPath: readStringField(datasetPath),
        feeBps: feeBpsValue,
        fromMs: fromField.value,
        toMs: toField.value,
      };
      if (slippageBpsValue !== null) {
        request.slippageBps = slippageBpsValue;
      }
      // F4 + W1: when a revision is selected, the request carries the
      // revision and never a non-empty packPath, even if the typed
      // packPath state still holds a stale value.
      if (revisionId) {
        request.revisionId = revisionId;
      } else {
        request.packPath = readStringField(packPath);
      }
      // The run uses the strategy's own market. With none read, the engine
      // runs the pack's only market and refuses a pack with several.
      const market = markets[marketIndex] ?? markets[0];
      if (market !== undefined) {
        request.venue = market.venue;
        request.pair = market.pair;
      }
      if (holdoutFromValue !== null) {
        request.holdoutFromMs = holdoutFromValue;
      }
      if (holdoutToValue !== null) {
        request.holdoutToMs = holdoutToValue;
      }
      if (confirming) {
        request.confirmation = true;
      }
      runInFlight.current = true;
      setSubmitting(true);
      setSubmitFailed(false);
      try {
        const summary = await client.submitRun(request);
        // In the server's order: a strategy file first, then a confirmation run.
        setSubmittedRun({
          id: summary.id,
          refusal: !request.revisionId ? "not_a_saved_revision" : request.confirmation ? "confirmation_run" : null,
        });
        // One confirmation run per check: the next run is a development run.
        setConfirmation(false);
        setJobId(summary.id);
        jobIdRef.current = summary.id;
        liveJobIdRef.current = summary.id;
        // A result the previous job's Load result showed meanwhile is not
        // this job's.
        clearResult();
        // Poll for the result so the UI auto-populates when the job
        // succeeds. The brief's e2e path waits for ``research-result``
        // without a manual Load result click; the original Load button
        // is preserved for users who want to refetch.
        void pollForResult(summary.id);
      } finally {
        setSubmitting(false);
        runInFlight.current = false;
        setRunStatus("Run submitted");
      }
    } catch (err) {
      setSubmitFailed(true);
      setSubmitError(err instanceof Error ? err.message : String(err));
    }
  };

  const pollForResult = async (targetJobId: string): Promise<void> => {
    const intervalMs = 250;
    const deadline = Date.now() + 5 * 60 * 1000;
    while (Date.now() < deadline) {
      if (jobIdRef.current !== targetJobId) {
        return;
      }
      let snap: Awaited<ReturnType<ResearchClient["getJob"]>>;
      try {
        snap = await client.getJob(targetJobId);
      } catch {
        await new Promise((resolve) => setTimeout(resolve, intervalMs));
        continue;
      }
      if (snap === null) {
        await new Promise((resolve) => setTimeout(resolve, intervalMs));
        continue;
      }
      if (
        snap.state === "succeeded" ||
        snap.state === "failed" ||
        snap.state === "cancelled"
      ) {
        // A finished run may have locked a holdout or revealed one.
        setLocksVersion((version) => version + 1);
      }
      if (snap.state === "succeeded") {
        if (jobIdRef.current !== targetJobId) {
          return;
        }
        // issue282: the automatic result read can fail (for example a 503
        // from the local API). Catch it so the rejection is never
        // unhandled and the view stops silently claiming it is still
        // waiting. The stale-job guard runs BEFORE any error is
        // published, so a late rejection after another Run or a manual
        // intent cannot poison the current intent. Job identity and the
        // explicit Load result retry stay untouched; there is no
        // automatic retry loop, no resubmission and no synthesized
        // result here. D-cancel-late-503: the guard also compares the
        // live jobId state mirror — handleCancel clears the state without
        // resetting jobIdRef — so a cancelled/cleared job identity is
        // stale and no recovery instruction referencing the gone Load
        // result control is published after Cancel.
        let result: Awaited<ReturnType<ResearchClient["getResult"]>>;
        const read = ++reads.current;
        try {
          result = await client.getResult(targetJobId);
        } catch (err) {
          if (
            jobIdRef.current !== targetJobId ||
            liveJobIdRef.current !== targetJobId
          ) {
            return;
          }
          setJobError({
            code: "result_read_failed",
            message: `job succeeded but reading its result failed (${err instanceof Error ? err.message : String(err)}) — use Load result to retry`,
          });
          return;
        }
        if (jobIdRef.current !== targetJobId) {
          return;
        }
        if (result !== null) showResult(read, result);
        return;
      }
      if (snap.state === "failed") {
        if (jobIdRef.current !== targetJobId) {
          return;
        }
        const error = snap.error ?? { code: "job_failed", message: "job failed" };
        setJobError(error);
        return;
      }
      if (snap.state === "cancelled") {
        if (jobIdRef.current !== targetJobId) {
          return;
        }
        setJobError({ code: "cancelled", message: "cancelled" });
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, intervalMs));
    }
    if (jobIdRef.current === targetJobId) {
      setSubmitError("research job did not produce a result before timeout");
    }
  };

  const handleCancel = async (): Promise<void> => {
    if (!jobId) {
      return;
    }
    setCancelError(null);
    try {
      await client.cancelJob(jobId);
      setJobId(null);
      // Mirror the live state for the automatic result-read failure
      // guard (see liveJobIdRef); jobIdRef intentionally keeps the poll
      // loop's BASE behavior.
      liveJobIdRef.current = null;
      // issue282 D-cancel-after-row: Cancel owns the result-read error
      // row published for the job it just removed — whether that row
      // was already published or settles concurrently while the Cancel
      // POST is in flight (the stale guard cannot classify it yet).
      // Withdrawing it here keeps the post-Cancel UI BASE-equal: no
      // "use Load result to retry" instruction may remain once the Load
      // result control and the job id are gone. Other error codes keep
      // their BASE post-Cancel behavior.
      setJobError((prev) =>
        prev !== null && prev.code === "result_read_failed" ? null : prev,
      );
    } catch (err) {
      setCancelError(
        `Cancel job failed: ${err instanceof Error ? err.message : String(err)} — outcome unknown: the command may not have been sent or applied — check state before retrying`,
      );
    }
  };

  const handleLoadResult = async (): Promise<void> => {
    setLoadError(null);
    if (!jobId) {
      return;
    }
    const read = ++reads.current;
    newestLoad.current = read;
    try {
      const result = await client.getResult(jobId);
      if (result !== null && jobIdRef.current === jobId) showResult(read, result);
    } catch (err) {
      // Only the newest Load result's error shows, and never under a result
      // that started after it.
      if (read !== newestLoad.current || read < onScreen.current) return;
      setLoadError(
        `Load result failed: ${err instanceof Error ? err.message : String(err)} — outcome unknown: the command may not have been sent or applied — check state before retrying`,
      );
    }
  };

  const handleLoadCosts = async (): Promise<void> => {
    // Every path that shows a stored result first pins jobIdRef to the job
    // that produced it, and Cancel keeps it, so it names this result's job.
    const id = jobIdRef.current;
    const getCosts = client.getCosts;
    if (storedResult === null || id === null || getCosts === undefined) {
      return;
    }
    const token = {};
    setCostsLoad({ token, load: { status: "loading" } });
    let load: CostsLoad;
    try {
      const costs = await getCosts.call(client, id);
      load = costs === null ? { status: "unavailable" } : { status: "loaded", costs };
    } catch (err) {
      load = {
        status: "failed",
        message: err instanceof Error ? err.message : String(err),
      };
    }
    setCostsLoad((prev) => (prev !== null && prev.token === token ? { token, load } : prev));
  };

  const handleLoadRun = async (): Promise<void> => {
    // Same job identity as the cost figures: jobIdRef names this result's job.
    const id = jobIdRef.current;
    const getRun = client.getRun;
    if (storedResult === null || id === null || getRun === undefined) {
      return;
    }
    const token = {};
    setRunLoad({ token, load: { status: "loading" } });
    let load: RunIdentityLoad;
    try {
      const identity = await getRun.call(client, id);
      load = identity === null ? { status: "unavailable" } : { status: "loaded", identity };
    } catch (err) {
      load = {
        status: "failed",
        message: err instanceof Error ? err.message : String(err),
      };
    }
    setRunLoad((prev) => (prev !== null && prev.token === token ? { token, load } : prev));
  };

  const handleLoadLabel = async (): Promise<void> => {
    // Same job identity as the run record: jobIdRef names this result's job.
    const id = jobIdRef.current;
    const getRunLabel = client.getRunLabel;
    if (storedResult === null || id === null || getRunLabel === undefined) {
      return;
    }
    const token = {};
    setLabelLoad({ token, load: { status: "loading" } });
    let load: RunLabelLoad;
    try {
      const read = await getRunLabel.call(client, id);
      load = read === null ? { status: "unavailable" } : { status: "loaded", label: read.label };
    } catch (err) {
      load = {
        status: "failed",
        message: err instanceof Error ? err.message : String(err),
      };
    }
    setLabelLoad((prev) => (prev !== null && prev.token === token ? { token, load } : prev));
  };

  const handleLoadAnalytics = async (): Promise<void> => {
    // Same job identity as the cost figures: jobIdRef names this result's job.
    const id = jobIdRef.current;
    const getAnalytics = client.getAnalytics;
    if (storedResult === null || id === null || getAnalytics === undefined) {
      return;
    }
    const token = {};
    setAnalyticsLoad({ token, load: { status: "loading" } });
    let load: AnalyticsLoad;
    try {
      const analytics = await getAnalytics.call(client, id);
      load = analytics === null ? { status: "unavailable" } : { status: "loaded", analytics };
    } catch (err) {
      load = {
        status: "failed",
        message: err instanceof Error ? err.message : String(err),
      };
    }
    setAnalyticsLoad((prev) => (prev !== null && prev.token === token ? { token, load } : prev));
  };

  const handleLoadCoverage = async (): Promise<void> => {
    // Same job identity as the run record: jobIdRef names this result's job.
    const id = jobIdRef.current;
    const getCoverage = client.getCoverage;
    if (storedResult === null || id === null || getCoverage === undefined) {
      return;
    }
    const token = {};
    setCoverageLoad({ token, load: { status: "loading" } });
    let load: CoverageLoad;
    try {
      const coverage = await getCoverage.call(client, id);
      load = coverage === null ? { status: "unavailable" } : { status: "loaded", coverage };
    } catch (err) {
      load = {
        status: "failed",
        message: err instanceof Error ? err.message : String(err),
      };
    }
    setCoverageLoad((prev) => (prev !== null && prev.token === token ? { token, load } : prev));
  };

  const handleExport = (): void => {
    if (!jobId) {
      return;
    }
    void resultExport.start(
      () => client.getResultDownload(jobId),
      `research-receipt-${jobId}.json`,
      (err) => (err instanceof Error ? err.message : "export failed"),
    );
  };

  // The loaded result's receipt with the exact bars its run scored (ADR 0718),
  // which the server reads from the job's own records.
  const exactWindow = storedResult ? scoredWindow(storedResult) : null;
  const handleWindowExport = (): void => {
    const download = client.getWindowDownload?.bind(client);
    if (!jobId || exactWindow === null || download === undefined) {
      return;
    }
    void windowExport.start(
      () => download(jobId),
      `research-window-${jobId}.json`,
      (err) =>
        err instanceof WindowExportRefused
          ? err.message
          : `Export failed (${err instanceof Error ? err.message : "export failed"}). ` +
            "Try Export exact window again. If it fails again, reload the page and open this result again.",
    );
  };

  // The raw disclosure must always match the immutable loaded result.
  // A bar selection or fills response must not serialize its entire trace.
  const rawReceipt = useMemo(() => storedResult ? JSON.stringify(storedResult) : "", [storedResult]);
  const trace: TraceBar[] = storedResult
    ? (storedResult.trace as TraceBar[])
    : [];

  // In-use strip: a truthful echo of what the NEXT Run submits — the exact
  // current field texts, never a reformatted or inferred configuration.
  const inUseStrategy = revisionId
    ? `revision ${revisionId}`
    : packPath.trim() === ""
      ? NOT_SET
      : packPath;
  const inUseDataset = datasetPath.trim() === "" ? NOT_SET : datasetPath;
  const inUseFee = feeBps.trim() === "" ? NOT_SET : feeBps.trim();
  const inUseSlippage =
    slippageBps.trim() === ""
      ? `default (${RESEARCH_DEFAULT_SLIPPAGE_BPS})`
      : slippageBps.trim();
  const inUseWindow =
    fromMs.trim() === "" || toMs.trim() === ""
      ? NOT_SET
      : `${fromMs.trim()} → ${toMs.trim()}`;
  const inUseHoldout =
    holdoutFrom.trim() === "" && holdoutTo.trim() === ""
      ? NOT_SET
      : `${holdoutFrom.trim() || "…"} → ${holdoutTo.trim() || "…"}`;
  const inUseConfirmation = confirming ? "yes, scores the locked holdout" : "no";

  const renderHoldoutLock = (): JSX.Element => {
    if (!revisionId) {
      return (
        <p className="kbot-research__hint">
          Holdout locks show here for a saved revision.
        </p>
      );
    }
    const reading =
      client.getStrategyId !== undefined &&
      client.getHoldoutLocks !== undefined &&
      (strategyRead === null ||
        strategyRead.revisionId !== revisionId ||
        (strategyId !== null && (locksLoad === null || locksLoad.status === "loading")));
    if (reading) {
      return <p className="kbot-research__hint">Checking the holdout lock…</p>;
    }
    if (locksLoad !== null && locksLoad.status === "unreadable") {
      return (
        <p
          className="kbot-research__holdout-tamper"
          data-testid="research-holdout-lock-unreadable"
          role="status"
        >
          {LOCKS_UNREADABLE_CAUTION}
        </p>
      );
    }
    if (locksLoad === null || locksLoad.status !== "loaded" || marketLocks === null) {
      return <p className="kbot-research__hint">Holdout lock unavailable.</p>;
    }
    const shown = marketLocks;
    return (
      <>
        {shown.length === 0 ? (
          <p className="kbot-research__hint" data-testid="research-holdout-lock-none">
            No holdout locked yet. A run that succeeds with holdout dates locks them.
          </p>
        ) : (
          <ul className="kbot-research__holdout-locks">
            {shown.map((lock) => {
              const line = holdoutLockLine(lock);
              return (
                <li key={`${lock.venue} ${lock.pair} ${lock.tf}`}>
                  <span
                    className="kbot-research__holdout-bounds"
                    data-testid="research-holdout-lock-bounds"
                    title={line.title}
                  >
                    {line.text}
                  </span>
                  <span
                    className="kbot-research__holdout-reveals"
                    data-testid="research-holdout-reveals"
                  >
                    {holdoutRevealWords(lock.reveal_count)}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
        {locksLoad.locks.reveals_missing ? (
          <p
            className="kbot-research__holdout-tamper"
            data-testid="research-holdout-lock-tamper"
            role="status"
          >
            {REVEALS_MISSING_CAUTION}
          </p>
        ) : null}
      </>
    );
  };

  return (
    <section
      className="kbot-research"
      role="region"
      aria-label="Research"
    >
      <PageHeader
        title="Research"
        titleAside={<PreviewChip view="research" />}
        subtitle="Backtest a crypto strategy on historical candles. Simulations and fixtures are not market performance or live trading results."
        actions={storedResult || onOpenMarkets ? (
        <div className="kbot-research__runbar">
          {storedResult ? (
            <button type="button" onClick={() => resultsHeading.current?.focus()}>
              View results
            </button>
          ) : null}
          {onOpenMarkets ? (
            <button
              type="button"
              onClick={onOpenMarkets}
              title="Open a Kalshi or Polymarket contract to replay recorded observations"
            >
              Replay prediction markets
            </button>
          ) : null}
        </div>
        ) : null}
      />

      <div className="kbot-research__setup">
        <section
          className="kbot-research__panel"
          data-testid="research-setup-panel-strategy"
          aria-labelledby="kbot-research-panel-strategy-title"
        >
          <h2
            className="kbot-research__panel-title"
            id="kbot-research-panel-strategy-title"
          >
            Strategy source
          </h2>
          <p className="kbot-research__panel-note">
            {revisionId
              ? "This backtest uses the saved version from Strategies."
              : "Enter the path to a local JSON pack or open a saved strategy."}
          </p>
          <label className="kbot-research__field" htmlFor="kbot-research-pack">
            <span className="kbot-research__field-label">Pack path</span>
            <input
              id="kbot-research-pack"
              className="kbot-research__input"
              type="text"
              value={packPath}
              placeholder={revisionId ? "Using saved strategy" : "Path to strategy.json"}
              onChange={(event: ChangeEvent<HTMLInputElement>) =>
                setPackPath(event.target.value)
              }
              autoComplete="off"
              spellCheck={false}
              disabled={revisionId != null}
            />
          </label>
          {markets.length > 1 ? (
            <label
              className="kbot-research__field"
              htmlFor="kbot-research-market"
            >
              <span className="kbot-research__field-label">Market</span>
              <select
                id="kbot-research-market"
                className="kbot-research__input"
                data-testid="research-market"
                value={marketIndex}
                onChange={(event: ChangeEvent<HTMLSelectElement>) =>
                  setMarketIndex(Number(event.target.value))
                }
              >
                {markets.map((m, i) => (
                  <option key={`${m.venue} ${m.pair}`} value={i}>
                    {m.venue} {m.pair}
                  </option>
                ))}
              </select>
            </label>
          ) : markets.length === 1 ? (
            <p className="kbot-research__hint" data-testid="research-market">
              Market: {markets[0].venue} {markets[0].pair}
            </p>
          ) : null}
          {revisionId ? (
            <p className="kbot-research__revision" data-testid="research-revision">
              Saved revision: {revisionId}
            </p>
          ) : null}
          {onOpenStrategies ? (
            <button type="button" className="kbot-research__source-action" onClick={onOpenStrategies}>
              {revisionId ? "Review in Strategies" : "Open Strategies"}
            </button>
          ) : null}
        </section>

        <section
          className="kbot-research__panel"
          data-testid="research-setup-panel-data"
          aria-labelledby="kbot-research-panel-data-title"
        >
          <h2
            className="kbot-research__panel-title"
            id="kbot-research-panel-data-title"
          >
            Data source
          </h2>
          <p className="kbot-research__panel-note">
            Use a local CSV or fetch public candles for the same market and interval.
          </p>
          <label className="kbot-research__field" htmlFor="kbot-research-dataset">
            <span className="kbot-research__field-label">Dataset path</span>
            <input
              id="kbot-research-dataset"
              className="kbot-research__input"
              type="text"
              value={datasetPath}
              placeholder="Path to candles.csv"
              onChange={(event: ChangeEvent<HTMLInputElement>) =>
                setDatasetPath(event.target.value)
              }
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          <HistoryFetchPanel onUseDataset={setDatasetPath} />
        </section>

        <section
          className="kbot-research__panel kbot-research__costs"
          data-testid="research-setup-panel-costs"
          aria-labelledby="kbot-research-panel-costs-title"
        >
          <h2
            className="kbot-research__panel-title"
            id="kbot-research-panel-costs-title"
          >
            Costs
          </h2>
          <p className="kbot-research__panel-note">
            Enter fees per side and slippage per fill. 40 basis points equals 0.40%.
          </p>
          <label className="kbot-research__field" htmlFor="kbot-research-fee-bps">
            <span className="kbot-research__field-label">Fee basis points</span>
            <input
              id="kbot-research-fee-bps"
              className="kbot-research__input"
              type="text"
              value={feeBps}
              inputMode="numeric"
              placeholder="Required"
              onChange={(event: ChangeEvent<HTMLInputElement>) =>
                setFeeBps(event.target.value)
              }
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          <label
            className="kbot-research__field"
            htmlFor="kbot-research-slippage-bps"
          >
            <span className="kbot-research__field-label">
              Slippage basis points
            </span>
            <input
              id="kbot-research-slippage-bps"
              className="kbot-research__input"
              type="text"
              inputMode="numeric"
              value={slippageBps}
              placeholder={String(RESEARCH_DEFAULT_SLIPPAGE_BPS)}
              onChange={(event: ChangeEvent<HTMLInputElement>) =>
                setSlippageBps(event.target.value)
              }
              autoComplete="off"
              spellCheck={false}
            />
          </label>
        </section>
        <section
          className="kbot-research__panel kbot-research__window"
          data-testid="research-setup-panel-window"
          aria-labelledby="kbot-research-panel-window-title"
        >
          <h2
            className="kbot-research__panel-title"
            id="kbot-research-panel-window-title"
          >
            Scored window &amp; holdout
          </h2>
          <p className="kbot-research__panel-note" id="kbot-research-date-hint">
            Use UTC dates or enter timestamps in milliseconds. Changing either updates both.
          </p>
          <div className="kbot-research__window-grid">
            <ResearchDateWindow
              fromMsText={fromMs}
              toMsText={toMs}
              holdoutFromMsText={holdoutFrom}
              holdoutToMsText={holdoutTo}
              fromUtcText={fromUtc}
              toUtcText={toUtc}
              holdoutFromUtcText={holdoutFromUtc}
              holdoutToUtcText={holdoutToUtc}
              fromEditedUtcLast={fromEditedUtcLast}
              toEditedUtcLast={toEditedUtcLast}
              holdoutFromEditedUtcLast={holdoutFromEditedUtcLast}
              holdoutToEditedUtcLast={holdoutToEditedUtcLast}
              onFromUtcChange={handleFromUtcChange}
              onToUtcChange={handleToUtcChange}
              onHoldoutFromUtcChange={handleHoldoutFromUtcChange}
              onHoldoutToUtcChange={handleHoldoutToUtcChange}
            />
            <div className="kbot-research__window-ms">
              <label className="kbot-research__field" htmlFor="kbot-research-from">
                <span className="kbot-research__field-label">From</span>
                <input
                  id="kbot-research-from"
                  placeholder="Milliseconds"
                  aria-describedby="kbot-research-date-hint"
                  className="kbot-research__input"
                  type="text"
                  value={fromMs}
                  onChange={(event: ChangeEvent<HTMLInputElement>) => {
                    setFromMs(event.target.value);
                    setFromEditedUtcLast(false);
                  }}
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
              <label className="kbot-research__field" htmlFor="kbot-research-to">
                <span className="kbot-research__field-label">To</span>
                <input
                  id="kbot-research-to"
                  placeholder="Milliseconds"
                  aria-describedby="kbot-research-date-hint"
                  className="kbot-research__input"
                  type="text"
                  value={toMs}
                  onChange={(event: ChangeEvent<HTMLInputElement>) => {
                    setToMs(event.target.value);
                    setToEditedUtcLast(false);
                  }}
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
              <label
                className="kbot-research__field"
                htmlFor="kbot-research-holdout-from"
              >
                <span className="kbot-research__field-label">Holdout from</span>
                <input
                  id="kbot-research-holdout-from"
                  placeholder="Milliseconds"
                  aria-describedby="kbot-research-date-hint"
                  className="kbot-research__input"
                  type="text"
                  value={holdoutFrom}
                  onChange={(event: ChangeEvent<HTMLInputElement>) => {
                    setHoldoutFrom(event.target.value);
                    setHoldoutFromEditedUtcLast(false);
                  }}
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
              <label
                className="kbot-research__field"
                htmlFor="kbot-research-holdout-to"
              >
                <span className="kbot-research__field-label">Holdout to</span>
                <input
                  id="kbot-research-holdout-to"
                  placeholder="Milliseconds"
                  aria-describedby="kbot-research-date-hint"
                  className="kbot-research__input"
                  type="text"
                  value={holdoutTo}
                  onChange={(event: ChangeEvent<HTMLInputElement>) => {
                    setHoldoutTo(event.target.value);
                    setHoldoutToEditedUtcLast(false);
                  }}
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
            </div>
          </div>
          <div
            className="kbot-research__holdout-lock"
            data-testid="research-holdout-lock"
            aria-live="polite"
          >
            {renderHoldoutLock()}
          </div>
          <label
            className={
              confirmationUnavailable
                ? "kbot-research__confirm kbot-research__confirm--unavailable"
                : "kbot-research__confirm"
            }
            htmlFor="kbot-research-confirmation"
          >
            <input
              id="kbot-research-confirmation"
              type="checkbox"
              data-testid="research-confirmation"
              aria-describedby="kbot-research-confirmation-note"
              checked={confirming}
              disabled={confirmationUnavailable}
              onChange={(event: ChangeEvent<HTMLInputElement>) =>
                setConfirmation(event.target.checked)
              }
            />
            <span className="kbot-research__confirm-copy">
              <span className="kbot-research__confirm-title">Confirmation run</span>
              <span
                className="kbot-research__hint"
                id="kbot-research-confirmation-note"
                data-testid="research-confirmation-note"
              >
                {confirmationUnavailable ? NO_LOCK_TO_CONFIRM : CONFIRMATION_NOTE}
              </span>
            </span>
          </label>
        </section>
      </div>

      <details className="kbot-research__disclosure">
        <summary>Review exact inputs for the next run</summary>
        <div
          className="kbot-research__inuse"
          data-testid="research-inuse"
          aria-label="Configuration in use for the next run"
        >
          <div className="kbot-research__inuse-item">
            <span className="kbot-research__inuse-label">Strategy</span>
            <span className="kbot-research__inuse-value" data-testid={revisionId ? "research-pack-hint" : undefined}>
              {revisionId ? "Using " : null}
              <span data-testid="research-inuse-strategy">{inUseStrategy}</span>
            </span>
          </div>
          <div className="kbot-research__inuse-item">
            <span className="kbot-research__inuse-label">Data</span>
            <span className="kbot-research__inuse-value" data-testid="research-inuse-dataset">
              {inUseDataset}
            </span>
          </div>
          <div className="kbot-research__inuse-item">
            <span className="kbot-research__inuse-label">Window (ms)</span>
            <span className="kbot-research__inuse-value" data-testid="research-inuse-window">
              {inUseWindow}
            </span>
          </div>
          <div className="kbot-research__inuse-item">
            <span className="kbot-research__inuse-label">Holdout (ms)</span>
            <span className="kbot-research__inuse-value" data-testid="research-inuse-holdout">
              {inUseHoldout}
            </span>
          </div>
          <div className="kbot-research__inuse-item">
            <span className="kbot-research__inuse-label">Confirmation</span>
            <span
              className="kbot-research__inuse-value"
              data-testid="research-inuse-confirmation"
            >
              {inUseConfirmation}
            </span>
          </div>
          <div className="kbot-research__inuse-item">
            <span className="kbot-research__inuse-label">Fee (bps)</span>
            <span className="kbot-research__inuse-value" data-testid="research-inuse-fee">
              {inUseFee}
            </span>
          </div>
          <div className="kbot-research__inuse-item">
            <span className="kbot-research__inuse-label">Slippage (bps)</span>
            <span
              className="kbot-research__inuse-value"
              data-testid="research-inuse-slippage"
            >
              {inUseSlippage}
            </span>
          </div>
        </div>
      </details>
      <WorkerCapacity />
      <div className="kbot-research__runbar" data-testid="research-runbar">
        <button
          type="button"
          className="kbot-research__action kbot-research__action--primary"
          data-testid="research-run"
          aria-busy={submitting}
          aria-keyshortcuts="Enter Space"
          disabled={submitting}
          onClick={() => {
            void handleRun();
          }}
        >
          {submitting ? RESEARCH_RUN_BUSY_LABEL : "Run"}
        </button>
        <p
          className="kbot-research__status"
          data-testid="research-run-busy-status"
          aria-live="polite"
        >
          {submitting ? RESEARCH_RUN_BUSY_LABEL : runStatus}
        </p>
        {jobId ? (
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-cancel"
            onClick={() => {
              void handleCancel();
            }}
          >
            Cancel
          </button>
        ) : null}
        {cancelError ? (
          <p className="kbot-research__error" data-testid="research-cancel-error" role="alert">
            {cancelError}
          </p>
        ) : null}
        {loadError !== null ? (
          <p className="kbot-research__error" data-testid="research-load-result-error" role="alert">
            {loadError}
          </p>
        ) : null}
        {jobId ? (
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-load-result"
            onClick={() => {
              void handleLoadResult();
            }}
          >
            Load result
          </button>
        ) : null}
        {jobId ? (
          <p
            className="kbot-research__job"
            data-testid="research-job-id"
          >
            <b>job</b> {jobId}
          </p>
        ) : null}
        {jobId && storedResult === null && jobError === null ? (
          <p className="kbot-research__status" data-testid="research-job-status">
            <span className="kbot-research__status-dot" aria-hidden="true" />
            Waiting for the job result…
          </p>
        ) : null}
      </div>

      {submitError ? (
        <p className="kbot-research__error" role="alert">
          {submitError}
        </p>
      ) : null}

      {storedResult ? null : submitting ? (
        <div
          className="kbot-research__state kbot-research__state--submitting"
          data-testid="research-state-submitting"
          role="status"
        >
          <span className="kbot-research__status-dot" aria-hidden="true" />
          <p className="kbot-research__state-copy">{SUBMITTING_STATE_COPY}</p>
        </div>
      ) : submitFailed ? (
        <div
          className="kbot-research__state kbot-research__state--error"
          data-testid="research-state-error"
        >
          <p className="kbot-research__state-copy">
            {SUBMIT_FAILED_COPY}
            {submitError ? (
              <span
                className="kbot-research__state-detail"
                data-testid="research-state-error-detail"
              >
                {submitError}
              </span>
            ) : null}
          </p>
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-submit-retry"
            onClick={() => {
              void handleRun();
            }}
          >
            Retry
          </button>
        </div>
      ) : jobId === null ? (
        <div
          className="kbot-research__state kbot-research__state--empty"
          data-testid="research-state-empty"
        >
          <p className="kbot-research__state-copy">{EMPTY_STATE_COPY}</p>
        </div>
      ) : null}

      {storedResult ? (
        <h2 className="kbot-research__panel-title" ref={resultsHeading} tabIndex={-1}>
          Backtest results
        </h2>
      ) : null}
      {storedResult ? (
        <p className="kbot-research__panel-note">
          <FillModel value={storedResult.fill_model} />
        </p>
      ) : null}
      {storedResult ? (
        <ResultPanel
          client={client}
          loadId={loadId}
          comparisonRefusal={submittedRun !== null && submittedRun.id === jobId ? submittedRun.refusal : null}
          receipt={storedResult.legacy_receipt}
          trace={trace}
          jobId={jobId}
          runLoad={runLoad?.load ?? null}
          canLoadRun={client.getRun !== undefined}
          onLoadRun={() => {
            // One control reads the run id and its label; a part already
            // read is not read again.
            if (runLoad?.load.status !== "loaded") {
              void handleLoadRun();
            }
            if (labelLoad?.load.status !== "loaded") {
              void handleLoadLabel();
            }
          }}
          labelLoad={labelLoad?.load ?? null}
          canLoadLabel={client.getRunLabel !== undefined}
          coverageLoad={coverageLoad?.load ?? null}
          canLoadCoverage={client.getCoverage !== undefined}
          onLoadCoverage={() => {
            void handleLoadCoverage();
          }}
          costs={costsLoad?.load ?? null}
          canLoadCosts={client.getCosts !== undefined}
          onLoadCosts={() => {
            void handleLoadCosts();
          }}
          analytics={analyticsLoad?.load ?? null}
          canLoadAnalytics={client.getAnalytics !== undefined}
          onLoadAnalytics={() => {
            void handleLoadAnalytics();
          }}
        />
      ) : null}

      {storedResult && jobId ? <SeededStudy key={jobId} jobId={jobId} /> : null}
      {storedResult ? (
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-export-result"
          aria-busy={resultExport.busy}
          aria-keyshortcuts="Enter Space"
          disabled={resultExport.busy}
          onClick={handleExport}
        >
          {resultExport.busy ? RESEARCH_EXPORT_RESULT_BUSY_LABEL : "Export result"}
        </button>
      ) : null}
      {storedResult ? (
        <p
          className="kbot-research__status"
          data-testid="research-export-result-busy-status"
          aria-live="polite"
        >
          {exportStatus(resultExport, RESEARCH_EXPORT_RESULT_BUSY_LABEL)}
        </p>
      ) : null}
      {resultExport.error !== null ? (
        <p
          className="kbot-research__error"
          role="alert"
          data-testid="research-export-error"
        >
          {resultExport.error}
        </p>
      ) : null}
      {resultExport.error !== null ? (
        <p className="kbot-research__hint" data-testid="research-export-next-step">
          {RESEARCH_EXPORT_RESULT_NEXT_STEP}
        </p>
      ) : null}
      {storedResult && client.getWindowDownload !== undefined ? (
        <>
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-export-window"
            aria-busy={windowExport.busy}
            aria-describedby="kbot-research-export-window-range"
            aria-keyshortcuts="Enter Space"
            disabled={windowExport.busy || exactWindow === null}
            onClick={handleWindowExport}
          >
            {windowExport.busy ? RESEARCH_EXPORT_WINDOW_BUSY_LABEL : "Export exact window"}
          </button>
          <p
            className="kbot-research__hint"
            id="kbot-research-export-window-range"
            data-testid="research-export-window-range"
          >
            {exactWindow === null ? (
              RESEARCH_EXPORT_WINDOW_UNKNOWN
            ) : (
              <>
                Exact window (UTC): first bar opens <UtcBarOpen ms={exactWindow.fromMs} />, last bar opens{" "}
                <UtcBarOpen ms={exactWindow.toMs} />.
              </>
            )}
          </p>
          <p
            className="kbot-research__status"
            data-testid="research-export-window-status"
            aria-live="polite"
          >
            {exportStatus(windowExport, RESEARCH_EXPORT_WINDOW_BUSY_LABEL)}
          </p>
        </>
      ) : null}
      {windowExport.error !== null ? (
        <p
          className="kbot-research__error"
          role="alert"
          data-testid="research-export-window-error"
        >
          {windowExport.error}
        </p>
      ) : null}
      {/* issue282: an automatic result-read error describes the current
          job's missing result; once an explicit Load result retry for
          that job actually succeeds, the stored result is the truth and
          the superseded read error must not keep rendering.
          D-cancel-after-row: the row's recovery instruction references
          the Load result control and the job id, so it may only render
          while that job identity is still present — a cancelled job
          never leaves a recovery instruction pointing at a gone
          button/job id. Other error codes are unaffected. */}
      {jobError &&
      storedResult === null &&
      (jobError.code !== "result_read_failed" || jobId !== null) ? (
        <p
          className="kbot-research__error"
          role="alert"
          data-testid="research-job-error"
        >
          {summarizeResearchJobError(jobError).label}: {jobError.message}
        </p>
      ) : null}

      {storedResult ? (
        <details
          className="kbot-research__receipt"
          data-testid="research-receipt-detail"
        >
          <summary>Raw stored result (JSON, exactly as stored)</summary>
          <pre
            className="kbot-research__export"
            data-testid="research-export"
          >
            {rawReceipt}
          </pre>
        </details>
      ) : null}

      {client.submitBatch !== undefined && client.getBatch !== undefined ? (
        <details className="kbot-research__disclosure">
          <summary>Compare fixed date windows in a batch</summary>
          <BatchPanel
            client={client}
            revisionId={revisionId ?? null}
            packPath={packPath}
            datasetPath={datasetPath}
            fromMs={fromMs}
            toMs={toMs}
            feeBps={feeBps}
            slippageBps={slippageBps}
            holdoutFrom={holdoutFrom}
            holdoutTo={holdoutTo}
            market={markets[marketIndex] ?? markets[0]}
          />
        </details>
      ) : null}
      {client.submitSweep !== undefined && client.getSweep !== undefined ? (
        <SweepPanel
          client={client}
          revisionId={revisionId ?? null}
          packPath={packPath}
          datasetPath={datasetPath}
          fromMs={fromMs}
          toMs={toMs}
          feeBps={feeBps}
          slippageBps={slippageBps}
          holdoutFrom={holdoutFrom}
          holdoutTo={holdoutTo}
          market={markets[marketIndex] ?? markets[0]}
        />
      ) : null}
      {client.submitWalkForward !== undefined && client.getWalkForward !== undefined ? (
        <WalkForwardPanel
          client={client}
          revisionId={revisionId ?? null}
          packPath={packPath}
          datasetPath={datasetPath}
          fromMs={fromMs}
          toMs={toMs}
          feeBps={feeBps}
          slippageBps={slippageBps}
          holdoutFrom={holdoutFrom}
          holdoutTo={holdoutTo}
          market={markets[marketIndex] ?? markets[0]}
        />
      ) : null}
      <ExperimentPanel />
      {client.submitPortfolio !== undefined && client.getPortfolio !== undefined ? (
        <details className="kbot-research__disclosure">
          <summary>Test several strategies with shared capital</summary>
          <PortfolioPanel
            client={client}
            revisionId={revisionId ?? null}
            datasetPath={datasetPath}
            fromMs={fromMs}
            toMs={toMs}
            feeBps={feeBps}
            slippageBps={slippageBps}
          />
        </details>
      ) : null}
    </section>
  );
}

type ResultPanelProps = {
  client: ResearchClient;
  /** Changes with every result shown, even the same object read again. */
  loadId: number;
  /** Why this result cannot be compared, when the run made here already says so. */
  comparisonRefusal: string | null;
  receipt: Record<string, unknown>;
  trace: TraceBar[];
  jobId: string | null;
  runLoad: RunIdentityLoad | null;
  canLoadRun: boolean;
  onLoadRun: () => void;
  labelLoad: RunLabelLoad | null;
  canLoadLabel: boolean;
  coverageLoad: CoverageLoad | null;
  canLoadCoverage: boolean;
  onLoadCoverage: () => void;
  costs: CostsLoad | null;
  canLoadCosts: boolean;
  onLoadCosts: () => void;
  analytics: AnalyticsLoad | null;
  canLoadAnalytics: boolean;
  onLoadAnalytics: () => void;
};

// The stored result is immutable. Selecting a row, loading fills or
// expanding provenance must not rebuild the full series and every marker.
// Fills reach the chart only once its overlay is asked for.
const ResultCharts = memo(function ResultCharts({
  receipt,
  trace,
  priceSeries,
  byBar,
  fillOverlay,
  onToggleFills,
  visibleRange,
  onVisibleRangeChange,
  onOpenBar,
  selectedIndex,
}: Pick<ResultPanelProps, "receipt" | "trace"> & {
  selectedIndex: number;
  priceSeries: PricePoint[] | null;
  byBar: Record<string, FillLeg[]> | undefined;
  fillOverlay: FillOverlay;
  onToggleFills: (() => void) | undefined;
  visibleRange: VisibleRange | null;
  onVisibleRangeChange: (range: VisibleRange | null) => void;
  onOpenBar: (index: number) => void;
}): JSX.Element {
  const rows = trace as Array<Record<string, unknown>>;
  const equitySeries = useMemo(() => readEquityCurve(receipt), [receipt]);
  const tradeMarkers = useMemo(() => readTradeMarkers(receipt, rows, priceSeries), [receipt, rows, priceSeries]);
  const fillMarkers = useMemo(() => byBar && placeFills(rows, byBar), [rows, byBar]);
  return (
    <>
      <EquityCurveChart series={equitySeries} />
      <PriceWithTradesChart
        series={priceSeries}
        markers={tradeMarkers}
        fills={fillMarkers}
        fillOverlay={fillOverlay}
        onToggleFills={onToggleFills}
        visibleRange={visibleRange}
        onVisibleRangeChange={onVisibleRangeChange}
        onOpenBar={onOpenBar}
        selectedIndex={selectedIndex}
      />
    </>
  );
});

function ResultPanel({
  client,
  loadId,
  comparisonRefusal,
  receipt,
  trace,
  jobId,
  runLoad,
  canLoadRun,
  onLoadRun,
  labelLoad,
  canLoadLabel,
  coverageLoad,
  canLoadCoverage,
  onLoadCoverage,
  costs,
  canLoadCosts,
  onLoadCosts,
  analytics,
  canLoadAnalytics,
  onLoadAnalytics,
}: ResultPanelProps): JSX.Element {
  const priceSeries = useMemo(() => readPriceSeries(trace as Array<Record<string, unknown>>), [trace]);
  // The chart's range belongs to this trace; a new result shows every bar.
  const [zoom, setZoom] = useState<{ trace: TraceBar[]; range: VisibleRange } | null>(null);
  const visible = zoom?.trace === trace ? zoom.range : null;
  const changeRange = useCallback((range: VisibleRange | null) => {
    setZoom(range ? { trace, range } : null);
  }, [trace]);
  const metrics = buildMetricCells(receipt);
  // Result provenance: only what the stored receipt itself carries, the job
  // identity it was loaded under and that job's run record, plus the bars
  // the price chart now draws (view state, never stored) — never the
  // (editable) setup fields.
  const receiptDate = (value: unknown) => typeof value === "string" && value ? value : "unavailable";
  const runValue = (read: (identity: ResearchRunIdentity) => string | null): string => {
    if (!canLoadRun) {
      return "unavailable";
    }
    if (runLoad === null) {
      return "not loaded";
    }
    switch (runLoad.status) {
      case "loading":
        return "loading";
      case "failed":
        return "read failed";
      case "unavailable":
        return "unavailable";
      case "loaded":
        return read(runLoad.identity) ?? "unavailable";
    }
  };
  const labelValue = (): string => {
    if (!canLoadLabel) {
      return "unavailable";
    }
    if (labelLoad === null) {
      return "not loaded";
    }
    switch (labelLoad.status) {
      case "loading":
        return "loading";
      case "failed":
        return "read failed";
      case "unavailable":
        return "unavailable";
      case "loaded":
        return labelLoad.label;
    }
  };
  // Show run identity reads the run id and the label together, and stays
  // on offer until both are read (or one is retried after a failure).
  const showRunButton =
    (canLoadRun &&
      (runLoad === null || runLoad.status === "loading" || runLoad.status === "failed")) ||
    (canLoadLabel &&
      (labelLoad === null || labelLoad.status === "loading" || labelLoad.status === "failed"));
  const runButtonBusy =
    runLoad?.status === "loading" || labelLoad?.status === "loading";
  const coverageValue = (): string => {
    if (!canLoadCoverage) {
      return "unavailable";
    }
    if (coverageLoad === null) {
      return "not loaded";
    }
    switch (coverageLoad.status) {
      case "loading":
        return "loading";
      case "failed":
        return "read failed";
      case "unavailable":
        return "unavailable";
      case "loaded":
        return researchCoverageLine(coverageLoad.coverage);
    }
  };
  const showCoverageButton =
    canLoadCoverage &&
    (coverageLoad === null ||
      coverageLoad.status === "loading" ||
      coverageLoad.status === "failed");
  // Every listed missing bar, reachable without hover (touch screens).
  const missingBars =
    coverageLoad?.status === "loaded" ? researchCoverageMissingBars(coverageLoad.coverage) : [];
  const provenance: Array<{
    label: string;
    value: string;
    testId: string;
    title?: string;
    wide?: boolean;
  }> = [
    {
      label: "Job",
      value: jobId ?? "unavailable",
      testId: "research-result-context-job",
    },
    {
      label: "Run id",
      value: runValue((identity) => identity.run_id),
      testId: "research-result-context-run-id",
    },
    {
      // development, or a confirmation run M29.6 recorded as a reveal.
      label: "Development or confirmation",
      value: labelValue(),
      testId: "research-result-context-label",
    },
    {
      label: "Fee (bps)",
      value: formatMetric(receipt.fee_bps),
      testId: "research-result-context-fee",
    },
    // Inclusive, zero-based trace positions, only while the chart can draw.
    ...(priceSeries === null || priceSeries.length === 0 ? [] : [{
      label: "Price chart bars",
      value: `${visible?.startIndex ?? 0}–${visible?.endIndex ?? priceSeries.length - 1}`,
      testId: "research-result-context-zoom",
    }]),
    {
      label: "Historical data window",
      value: `${receiptDate(receipt.from)} to ${receiptDate(receipt.to)}`,
      testId: "research-result-context-window",
    },
    {
      label: "Simulated slippage (bps)",
      value: formatMetric(receipt.slippage_bps),
      testId: "research-result-context-slippage",
    },
    {
      label: "Data manifest sha256",
      value: formatMetric(receipt.data_manifest_sha256),
      testId: "research-result-context-sha",
    },
    {
      // Distinct packs run for this strategy on this dataset, failed and
      // cancelled runs included.
      label: "Variants tried on this data",
      value: runValue((identity) =>
        identity.variants_tried === null ? null : String(identity.variants_tried),
      ),
      testId: "research-result-context-variants-tried",
    },
    {
      // One line for the scored window: bars present against expected,
      // missing and duplicate bars, dropped rows and the data's source.
      label: "Data coverage",
      value: coverageValue(),
      testId: "research-result-context-coverage",
      title:
        coverageLoad?.status === "loaded"
          ? researchCoverageMissingTitle(coverageLoad.coverage)
          : undefined,
      wide: true,
    },
  ];
  return (
    <div className="kbot-research__result" data-testid="research-result">
      <p
        className="kbot-research__result-honesty"
        data-testid="research-result-honesty"
      >
        {RESULT_HONESTY_COPY}
      </p>
      <dl className="kbot-research__metrics kbot-research__metrics--overview">
        {metrics.map((metric) => renderMetricCell(metric, false))}
      </dl>
      <p
        className="kbot-research__panel-note"
        data-testid="research-result-sample"
      >
        {describeSample(receipt)}
      </p>
      <UncertaintyLine
        load={analytics}
        canLoad={canLoadAnalytics}
        onLoad={onLoadAnalytics}
      />
      <details className="kbot-research__disclosure">
        <summary>Metric definitions and receipt fields</summary>
        <dl className="kbot-research__sources">
          {metrics.map((metric) => (
            <div key={metric.testId}>
              {/* The definition states the unit alongside its receipt field. */}
              <dt>{metric.label.replace(/ \(%\)$/, "")}</dt>
              <dd className="kbot-research__metric-source">{metric.source}</dd>
            </div>
          ))}
        </dl>
      </details>
      <div
        className="kbot-research__result-context"
        data-testid="research-result-context"
        aria-label="Result provenance"
      >
        {provenance.map((item) => (
          <div
            className={
              "kbot-research__result-context-item" +
              (item.wide ? " kbot-research__result-context-item--wide" : "")
            }
            key={item.testId}
          >
            <span className="kbot-research__result-context-label">
              {item.label}
            </span>
            <span
              className="kbot-research__result-context-value"
              data-testid={item.testId}
              title={item.title}
            >
              {item.value}
            </span>
          </div>
        ))}
      </div>
      {runLoad?.status === "failed" ? (
        <p
          className="kbot-research__error"
          role="alert"
          data-testid="research-result-context-run-error"
        >
          Reading the run record failed ({runLoad.message}) — use Show run
          identity to retry
        </p>
      ) : null}
      {labelLoad?.status === "failed" ? (
        <p
          className="kbot-research__error"
          role="alert"
          data-testid="research-result-context-label-error"
        >
          Reading the run label failed ({labelLoad.message}) — use Show run
          identity to retry
        </p>
      ) : null}
      {showRunButton ? (
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-result-context-run-load"
          aria-busy={runButtonBusy}
          disabled={runButtonBusy}
          onClick={onLoadRun}
        >
          {runButtonBusy ? RUN_LOADING_LABEL : "Show run identity"}
        </button>
      ) : null}
      {coverageLoad?.status === "failed" ? (
        <p
          className="kbot-research__error"
          role="alert"
          data-testid="research-result-context-coverage-error"
        >
          Reading the data coverage failed ({coverageLoad.message}) — use Show
          data coverage to retry
        </p>
      ) : null}
      {showCoverageButton ? (
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-result-context-coverage-load"
          aria-busy={coverageLoad?.status === "loading"}
          disabled={coverageLoad?.status === "loading"}
          onClick={onLoadCoverage}
        >
          {coverageLoad?.status === "loading" ? COVERAGE_LOADING_LABEL : "Show data coverage"}
        </button>
      ) : null}
      {missingBars.length > 0 && coverageLoad?.status === "loaded" ? (
        <details
          className="kbot-research__coverage-missing"
          data-testid="research-result-context-coverage-missing"
        >
          <summary>
            {missingBars.length < coverageLoad.coverage.missing_count
              ? `First ${missingBars.length} of ${coverageLoad.coverage.missing_count} missing bars`
              : `Missing bars (${missingBars.length})`}
          </summary>
          <ul className="kbot-research__coverage-missing-list">
            {missingBars.map((bar) => (
              <li key={bar.iso}>
                <time dateTime={bar.iso} title={bar.iso}>
                  {bar.text}
                </time>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      <PerYearPanel rows={readPerYearRows(receipt)} />
      <CostsPanel
        receipt={receipt}
        load={costs}
        canLoad={canLoadCosts}
        onLoad={onLoadCosts}
      />
      <AnalyticsPanel
        load={analytics}
        canLoad={canLoadAnalytics}
        onLoad={onLoadAnalytics}
        jobId={jobId}
      />
      <TraceExplorer
        client={client}
        loadId={loadId}
        receipt={receipt}
        trace={trace}
        priceSeries={priceSeries}
        jobId={jobId}
        comparisonRefusal={comparisonRefusal}
        visible={visible}
        changeRange={changeRange}
      />
    </div>
  );
}

// The selected bar, its fills and the fill overlay live below the results
// dashboard: choosing a row, or a fills answer arriving, renders only the
// charts and the trace, never the metrics, provenance, panels or the form.
// Each belongs to one load, so a reload starts with none, while the trace
// list stays mounted and keeps keyboard focus.
const TraceExplorer = memo(function TraceExplorer({
  client,
  loadId,
  receipt,
  trace,
  priceSeries,
  jobId,
  comparisonRefusal,
  visible,
  changeRange,
}: Pick<ResultPanelProps, "client" | "loadId" | "receipt" | "trace" | "jobId" | "comparisonRefusal"> & {
  priceSeries: PricePoint[] | null;
  visible: VisibleRange | null;
  changeRange: (range: VisibleRange | null) => void;
}): JSX.Element {
  const readEquity = client.getTimedEquity;
  const readComparison = client.getRevisionComparison;
  const readDepth = client.getRecordedDepth;
  const [picked, setPicked] = useState<(BarPick & { loadId: number }) | null>(null);
  const barPick = picked !== null && picked.loadId === loadId ? picked : null;
  const onSelectBar = useCallback((label: string, index: number | null): void => {
    setPicked(prev => prev !== null && prev.loadId === loadId && prev.label === label && prev.index === index
      ? prev : { loadId, label, index });
  }, [loadId]);
  const findBar = useMemo(() => barLookup(trace), [trace]);
  const selectedIndex =
    barPick === null ? -1
      : barPick.index === null ? findBar(barPick.label)
        : barPick.index < trace.length && readBarTs(trace[barPick.index], barPick.index) === barPick.label
          ? barPick.index : -1;
  const selectedBar: TraceBar | null = selectedIndex >= 0 ? trace[selectedIndex] : null;
  // A fills read belongs to the exact load and job it was made for; any
  // other pairing reads as loading until its own read settles.
  const [fillsRead, setFillsRead] = useState<{
    loadId: number;
    jobId: string;
    state: FillsState;
  } | null>(null);
  const fillsRequested = useRef<{
    client: ResearchClient;
    loadId: number;
    jobId: string;
  } | null>(null);
  // Bar detail and the chart's optional fill overlay share one read per
  // load, made when a bar is first selected. A run never selected costs no
  // extra request.
  const barPicked = barPick !== null;
  useEffect(() => {
    const readFills = client.getFills;
    if (!barPicked || jobId === null || readFills === undefined) {
      return;
    }
    const requested = fillsRequested.current;
    if (
      requested !== null &&
      requested.client === client &&
      requested.loadId === loadId &&
      requested.jobId === jobId
    ) {
      return;
    }
    const key = { client, loadId, jobId };
    fillsRequested.current = key;
    const settle = (state: FillsState): void => {
      if (fillsRequested.current === key) {
        setFillsRead({ loadId, jobId, state });
      }
    };
    readFills.call(client, jobId).then(
      (body) =>
        settle(body === null ? { status: "unavailable" } : { status: "ready", byBar: body.fills }),
      (err: unknown) =>
        settle({ status: "error", message: err instanceof Error ? err.message : String(err) }),
    );
  }, [client, loadId, jobId, barPicked]);
  const fills: FillsState =
    jobId === null || client.getFills === undefined
      ? { status: "unavailable" }
      : fillsRead !== null && fillsRead.loadId === loadId && fillsRead.jobId === jobId
        ? fillsRead.state
        : { status: "loading" };
  const positions = useMemo(() => fillHistory(fills), [fills]);
  // A fills read made for bar detail never changes the chart: no square,
  // axis or marker moves when it settles. Opening a chart marker or Show
  // fill markers asks for the overlay.
  const [overlayLoad, setOverlayLoad] = useState<number | null>(null);
  const showFills = overlayLoad === loadId;
  const toggleFills = useCallback(() => {
    setOverlayLoad(shown => shown === loadId ? null : loadId);
  }, [loadId]);
  // Each chart open selects the marker's exact row and brings it into the
  // trace list, even the row already selected.
  const [reveal, setReveal] = useState<{ index: number } | null>(null);
  const openBar = useCallback((index: number) => {
    setOverlayLoad(loadId);
    onSelectBar(readBarTs(trace[index], index), index);
    setReveal({ index });
  }, [loadId, trace, onSelectBar]);
  const fillOverlay: FillOverlay = !showFills
    ? "off"
    : fills.status === "ready" ? "on" : fills.status === "loading" ? "reading" : "unavailable";
  // The first bar whose target could have opened a position: an entry
  // signal, or a reason the view cannot read.
  const firstEntryIndex = useMemo(
    () =>
      trace.findIndex((row) => {
        const reason = row.target?.reason;
        return reason !== "warmup" && reason !== "flat" && reason !== "exit";
      }),
    [trace],
  );
  return (
    <>
      <ResultCharts
        receipt={receipt}
        trace={trace}
        priceSeries={priceSeries}
        byBar={showFills && fills.status === "ready" ? fills.byBar : undefined}
        fillOverlay={fillOverlay}
        onToggleFills={selectedBar ? toggleFills : undefined}
        visibleRange={visible}
        onVisibleRangeChange={changeRange}
        onOpenBar={openBar}
        selectedIndex={selectedIndex}
      />
      {jobId && readEquity ? (
        <TimedEquity
          key={jobId}
          jobId={jobId}
          trace={trace}
          read={readEquity}
          range={visible}
          canZoom={priceSeries !== null && priceSeries.length > 0}
        />
      ) : null}
      {jobId && readComparison ? (
        // Its own key: a sibling keyed by the bare job id would share TimedEquity's.
        <RevisionComparison
          key={`revision-comparison:${jobId}`}
          jobId={jobId}
          read={readComparison}
          refusal={comparisonRefusal}
        />
      ) : null}
      <div className="kbot-research__trace" data-testid="research-trace">
        <div className="kbot-research__trace-head">
          <h2 className="kbot-research__trace-title">Trace</h2>
          <TraceCsvExport
            trace={trace as Array<Record<string, unknown>>}
            jobId={jobId}
          />
        </div>
        <TraceList
          trace={trace}
          selectedIndex={selectedIndex}
          onSelectBar={onSelectBar}
          reveal={reveal}
        />
        {selectedBar ? (
          <SelectedBarDetail
            selection={`${loadId}/${selectedIndex}`}
            receipt={receipt}
            trace={trace}
            index={selectedIndex}
            bar={selectedBar}
            decision={describeBarDecision(
              trace,
              selectedIndex,
              fills,
              positions,
              findBar,
              firstEntryIndex,
            )}
            configHash={readConfigHash(receipt)}
            fills={fills}
            jobId={jobId}
            readDepth={readDepth}
          />
        ) : null}
      </div>
    </>
  );
});

type SelectedBarDetailProps = {
  /** The load and row shown: a new one starts the bar's inspection closed. */
  selection: string;
  receipt: Record<string, unknown>;
  trace: TraceBar[];
  index: number;
  bar: TraceBar;
  decision: BarDecision;
  configHash: string;
  fills: FillsState;
  /** The saved job, when there is one: its bars' first fills can be checked against recorded depth. */
  jobId?: string | null;
  readDepth?: ResearchClient["getRecordedDepth"];
};

function SelectedBarDetail({
  selection,
  receipt,
  trace,
  index,
  bar,
  decision,
  configHash,
  fills,
  jobId = null,
  readDepth,
}: SelectedBarDetailProps): JSX.Element {
  const { legs, stop, exactStop } = decision;
  const close = readBarClose(bar);
  const shownClose = formatPrice(close);
  // Only an entry or exit schedules an order, and only when a later bar exists.
  const scheduled = decision.decision === "enter" || decision.decision === "exit";
  const next = useMemo(
    () => (scheduled ? nextBarFills(trace, index, fills) : null),
    [scheduled, trace, index, fills],
  );
  return (
    <div className="kbot-research__bar-detail" data-testid="research-bar-detail" data-bar-ts={bar.bar_ts}>
      <p className="kbot-research__bar-detail-title">Selected bar detail</p>
      <p
        className="kbot-research__bar-close"
        title={exactTitle(close, "", shownClose)}
      >
        close: {shownClose ?? close}
      </p>
      <p className="kbot-research__bar-decision" data-testid="research-bar-decision">
        {`Decision: ${decision.decision}`}
      </p>
      <p className="kbot-research__bar-note" data-testid="research-bar-decision-note">
        {decision.note}
      </p>
      {next ? (
        <p className="kbot-research__bar-note" data-testid="research-bar-next-fills" title={next.title}>
          {next.text}
        </p>
      ) : null}
      <p
        className="kbot-research__bar-stop"
        data-testid="research-bar-stop"
        title={exactStop}
      >
        {stop}
      </p>
      <p className="kbot-research__bar-hash" data-testid="research-bar-config-hash">
        {`Configuration hash (pack sha256): ${configHash}`}
      </p>
      <ul className="kbot-research__conditions">
        {(bar.conditions ?? []).map((condition, index) => {
          const outcome = readOutcome(condition);
          const operands = readOperands(condition);
          return (
            <li key={`cond-${index}`} className="kbot-research__condition">
              <span className="kbot-research__condition-rule">
                <span className="kbot-research__condition-path">
                  {readPath(condition)}
                </span>
                {operands !== null ? (
                  <span className="kbot-research__condition-operands">{operands}</span>
                ) : null}
                <TraceConditionKind condition={condition} />
              </span>
              <span
                className={
                  "kbot-research__condition-outcome" +
                  ` kbot-research__condition-outcome--${outcome}`
                }
              >
                {outcome}
              </span>
            </li>
          );
        })}
      </ul>
      <div className="kbot-research__bar-fills" data-testid="research-bar-fills">
        <p className="kbot-research__bar-fills-title">
          Simulated fills on this bar (backtest, not venue fills)
        </p>
        {legs === null ? (
          <p className="kbot-research__bar-note">
            {fills.status === "error"
              ? `Fills unavailable for this run: reading them failed (${fills.message}).`
              : fills.status === "loading"
                ? "Reading this run's fills…"
                : "Fills unavailable for this run."}
          </p>
        ) : legs.length === 0 ? (
          <p className="kbot-research__bar-note">No fill on this bar.</p>
        ) : (
          <ul className="kbot-research__bar-fill-list">
            {legs.map((leg, index) => {
              const { shown, exact } = formatFillLeg(leg);
              return (
                <li
                  key={`fill-${index}`}
                  className="kbot-research__bar-fill"
                  data-testid="research-bar-fill"
                  title={exact !== shown ? exact : undefined}
                >
                  {shown}
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <BarAndFills
        key={selection}
        receipt={receipt}
        trace={trace}
        index={index}
        legs={legs}
        loading={fills.status === "loading"}
        stop={exactStop ?? stop}
      />
      {jobId !== null &&
      readDepth !== undefined &&
      typeof bar.bar_ts === "number" &&
      Number.isSafeInteger(bar.bar_ts) &&
      bar.bar_ts >= 0 &&
      legs !== null &&
      legs.length > 0 ? (
        // Keyed by the selection, apart from its sibling BarAndFills: another bar, job or market starts the
        // check afresh, and two siblings with one key would leave the old inspection on screen.
        <RecordedDepth
          key={`recorded-depth/${selection}`}
          jobId={jobId}
          barTs={bar.bar_ts}
          leg={legs[0]}
          receipt={receipt}
          read={readDepth}
        />
      ) : null}
    </div>
  );
}

// --- M31.10 · Trigger kind in the trace ---------------------------------
// Each condition row of the selected bar names its rule's kind, event or
// state, from the operator the trace recorded (`operands.op`), classified by
// `strategies/explainPack` (M28.12's `operatorTrigger`). A row whose operator
// cannot be classified shows no kind. The kind is its own element: the path,
// operands and outcome text stay as they were (J4.1 reads the outcomes).

function TraceConditionKind({ condition }: { condition: TraceCondition }): JSX.Element | null {
  const trigger = operatorTrigger(condition.operands?.op);
  if (trigger === null) {
    return null;
  }
  return (
    <span className="kbot-research__condition-kind" data-trigger={trigger}>
      {TRIGGER_KIND_WORDS[trigger]}
    </span>
  );
}

// --- end M31.10 ------------------------------------------------------------

const PER_YEAR_NOTE =
  "Each value compares equity at the end of a UTC calendar year with equity " +
  "where it began: the first bar for the first year, the previous year's " +
  "last bar after that. A negative Strategy value marks a year this " +
  "backtest lost. Buy and hold is one buy at the second bar's open with " +
  "this run's fee and slippage, held to the end.";

/**
 * Where a strategy lost (KRELL-SIGNAL-20261010): ``metrics.per_year`` beside
 * ``metrics.buy_and_hold.per_year``, read from the receipt unchanged.
 */
function PerYearPanel({ rows }: { rows: PerYearRow[] }): JSX.Element {
  return (
    <section
      className="kbot-research__panel"
      data-testid="research-per-year"
      aria-labelledby="kbot-research-per-year-title"
    >
      <h2 className="kbot-research__panel-title" id="kbot-research-per-year-title">
        Per calendar year
      </h2>
      <p className="kbot-research__panel-note">{PER_YEAR_NOTE}</p>
      {rows.length === 0 ? (
        <p
          className="kbot-research__status"
          data-testid="research-per-year-unavailable"
        >
          Per-year results unavailable for this run.
        </p>
      ) : (
        <div className="kbot-research__per-year-scroll">
          <table className="kbot-research__per-year-table">
            <thead>
              <tr>
                <th scope="col">Year (UTC)</th>
                <th scope="col">Strategy (%)</th>
                <th scope="col">Buy and hold (%)</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.year} data-testid={`research-per-year-${row.year}`}>
                  <th scope="row">{row.year}</th>
                  <td
                    className={
                      row.strategy === "unavailable"
                        ? "kbot-research__per-year-value--unavailable"
                        : undefined
                    }
                    data-testid={`research-per-year-${row.year}-strategy`}
                  >
                    {row.strategy}
                  </td>
                  <td
                    className={
                      row.buyAndHold === "unavailable"
                        ? "kbot-research__per-year-value--unavailable"
                        : undefined
                    }
                    data-testid={`research-per-year-${row.year}-buy-and-hold`}
                  >
                    {row.buyAndHold}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

const COSTS_NOTE =
  "What this backtest charged on its fills, and the same run again with no " +
  "fees or slippage and with twice both. Backtest reruns over the same data " +
  "— not live trading costs.";
const COSTS_LOADING_LABEL = "Loading cost figures…";
const RUN_LOADING_LABEL = "Loading run identity…";
const COVERAGE_LOADING_LABEL = "Loading data coverage…";

/**
 * Exact Decimal text in cents, rounded half to even on its digits (M39.41);
 * never a fabricated zero, and an amount under a cent reads "under 0.01".
 */
function formatDecimalAmount(value: string | null): string {
  return value === null ? "unavailable" : (formatMoney(value, "") ?? "unavailable");
}

/** An exact Decimal percentage with two places. */
function formatDecimalPercent(value: string | null): string {
  return value === null ? "unavailable" : (formatPercent(value) ?? "unavailable");
}

function buildCostFigureCells(costs: ResearchCosts): MetricCell[] {
  const count = costs.fill_count;
  const fills =
    count === null
      ? "fills that did not reconcile with the ledger"
      : `${count} fill${count === 1 ? "" : "s"}`;
  const stressed = costs.stressed;
  return [
    {
      label: "Total fees",
      testId: "research-costs-total-fees",
      value: formatDecimalAmount(costs.total_fees),
      title: costs.total_fees !== null && costs.total_fees !== formatDecimalAmount(costs.total_fees)
        ? costs.total_fees
        : undefined,
      source: `costs.total_fees · quote currency, summed over ${fills}`,
    },
    {
      label: "Return with these costs (%)",
      testId: "research-costs-net-return",
      value: formatDecimalPercent(costs.net_return_pct),
      source: `costs.net_return_pct · percent, this run at ${costs.fee_bps} bps fee and ${costs.slippage_bps} bps slippage`,
    },
    {
      label: "Return with no fees or slippage (%)",
      testId: "research-costs-gross-return",
      value: formatDecimalPercent(costs.gross_return_pct),
      source: "costs.gross_return_pct · percent, rerun at 0 bps fee and 0 bps slippage",
    },
    {
      label: `Return at ${stressed.factor}x fees and slippage (%)`,
      testId: "research-costs-stressed-return",
      value: formatDecimalPercent(stressed.return_pct),
      source: `costs.stressed.return_pct · percent, rerun at ${stressed.fee_bps} bps fee and ${stressed.slippage_bps} bps slippage`,
    },
  ];
}

function renderMetricCell(metric: MetricCell, showSource = true): JSX.Element {
  return (
    <div
      className={
        "kbot-research__metric" +
        (metric.value === "unavailable"
          ? " kbot-research__metric--unavailable"
          : "")
      }
      key={metric.testId}
    >
      <dt className="kbot-research__metric-label">{metric.label}</dt>
      <dd className="kbot-research__metric-value" data-testid={metric.testId} title={metric.title}>
        {metric.value}
      </dd>
      {showSource ? <dd className="kbot-research__metric-source">{metric.source}</dd> : null}
    </div>
  );
}

type CostsPanelProps = {
  receipt: Record<string, unknown>;
  load: CostsLoad | null;
  canLoad: boolean;
  onLoad: () => void;
};

/**
 * Research cost assumptions (KRELL-SIGNAL-20261010). The fee model, fee and
 * slippage the engine used are always shown; fee totals and the zero-cost
 * and stressed reruns come from the job's costs side-car, read on request.
 */
function CostsPanel({
  receipt,
  load,
  canLoad,
  onLoad,
}: CostsPanelProps): JSX.Element {
  const assumptions: MetricCell[] = [
    {
      label: "Fee model",
      testId: "research-costs-fee-model",
      value:
        load?.status === "loaded" ? load.costs.fee_model : RESEARCH_FEE_MODEL_LABEL,
      source: "engine · the same fee on every buy and every sell",
    },
    {
      label: "Fee (bps)",
      testId: "research-costs-fee-bps",
      value: formatMetric(receipt.fee_bps),
      source: "receipt.fee_bps · basis points per side",
    },
    {
      label: "Slippage (bps)",
      testId: "research-costs-slippage-bps",
      value: formatMetric(receipt.slippage_bps),
      source: "receipt.slippage_bps · basis points against each fill",
    },
  ];
  const figures =
    load?.status === "loaded" ? buildCostFigureCells(load.costs) : [];
  const showButton =
    canLoad &&
    (load === null || load.status === "loading" || load.status === "failed");
  const unavailable = !canLoad || load?.status === "unavailable";
  return (
    <section
      className="kbot-research__panel"
      data-testid="research-costs"
      aria-labelledby="kbot-research-costs-title"
    >
      <h2 className="kbot-research__panel-title" id="kbot-research-costs-title">
        Costs
      </h2>
      <p className="kbot-research__panel-note">{COSTS_NOTE}</p>
      <dl className="kbot-research__metrics">
        {assumptions.map((metric) => renderMetricCell(metric))}
        {figures.map((metric) => renderMetricCell(metric))}
      </dl>
      {load?.status === "failed" ? (
        <p
          className="kbot-research__error"
          role="alert"
          data-testid="research-costs-error"
        >
          Reading cost figures failed ({load.message}) — use Show cost figures
          to retry
        </p>
      ) : null}
      {unavailable ? (
        <p
          className="kbot-research__status"
          data-testid="research-costs-unavailable"
        >
          Cost figures unavailable for this job.
        </p>
      ) : null}
      {showButton ? (
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-costs-load"
          aria-busy={load?.status === "loading"}
          disabled={load?.status === "loading"}
          onClick={onLoad}
        >
          {load?.status === "loading" ? COSTS_LOADING_LABEL : "Show cost figures"}
        </button>
      ) : null}
    </section>
  );
}

const ANALYTICS_TITLE = "Trades and risk";
const ANALYTICS_SUMMARY =
  "Backtest round trips, volatility, Sharpe and Sortino — simulated, not live market performance";
const ANALYTICS_BASIS =
  "Backtest: simulated fills on historical bars, not live market performance.";
const ANALYTICS_LOAD_LABEL = "Show trades and risk";
const ANALYTICS_LOADING_LABEL = "Loading trades and risk…";

/** A ratio (Sharpe, Sortino, profit factor) with two places, half to even on its digits. */
function formatRatio(value: string | null): string {
  return value === null ? "unavailable" : (roundHalfEven(value, 2) ?? "unavailable");
}

/** The exact wire text for a `title`, when the screen shows it rounded. */
function exactWhenRounded(exact: string | null, shown: string): string | undefined {
  return exact === null || shown === "unavailable" || shown === exact ? undefined : exact;
}

function barsText(bars: number): string {
  return `${bars} bar${bars === 1 ? "" : "s"}`;
}

function describeLongestDrawdown(spell: ResearchAnalytics["risk"]["longest_drawdown"]): string {
  if (spell.bars === 0) {
    return "None";
  }
  return spell.recovered === false
    ? `${barsText(spell.bars)}, still under water at the end`
    : barsText(spell.bars);
}

function drawdownSpan(spell: ResearchAnalytics["risk"]["longest_drawdown"]): string | undefined {
  const start = plainTime(spell.start_ts_ms).iso;
  const end = plainTime(spell.end_ts_ms).iso;
  return start === null || end === null ? undefined : `${start} to ${end}`;
}

function buildRiskCells(risk: ResearchAnalytics["risk"]): MetricCell[] {
  const volatility = formatDecimalPercent(risk.volatility_pct);
  const sharpe = formatRatio(risk.sharpe);
  const sortino = formatRatio(risk.sortino);
  const winRate = formatDecimalPercent(risk.win_rate_pct);
  const profitFactor = formatRatio(risk.profit_factor);
  const expectancy = formatDecimalAmount(risk.expectancy);
  const perYear =
    risk.bars_per_year === null ? "" : `, ${risk.bars_per_year} bars a year`;
  return [
    {
      label: "Volatility, annualized (%)",
      testId: "research-analytics-volatility",
      value: volatility,
      title: exactWhenRounded(risk.volatility_pct, volatility),
      source: `risk.volatility_pct · sample standard deviation of per-bar returns${perYear}`,
    },
    {
      label: "Sharpe ratio",
      testId: "research-analytics-sharpe",
      value: sharpe,
      title: exactWhenRounded(risk.sharpe, sharpe),
      source: "risk.sharpe · mean over sample standard deviation of per-bar returns, risk-free rate 0",
    },
    {
      label: "Sortino ratio",
      testId: "research-analytics-sortino",
      value: sortino,
      title: exactWhenRounded(risk.sortino, sortino),
      source: "risk.sortino · mean over downside deviation across all bars, risk-free rate 0",
    },
    {
      label: "Longest drawdown",
      testId: "research-analytics-longest-drawdown",
      value: describeLongestDrawdown(risk.longest_drawdown),
      title: drawdownSpan(risk.longest_drawdown),
      source: "risk.longest_drawdown · bars from the last bar at a peak until equity is back at it, or to the end",
    },
    {
      label: "Round trips",
      testId: "research-analytics-round-trips",
      value: risk.trade_count === null ? "unavailable" : String(risk.trade_count),
      source: "risk.trade_count · closed round trips; an open position is not one",
    },
    {
      label: "Win rate (%)",
      testId: "research-analytics-win-rate",
      value: winRate,
      title: exactWhenRounded(risk.win_rate_pct, winRate),
      source: "risk.win_rate_pct · share of round trips with a net profit after fees",
    },
    {
      label: "Profit factor",
      testId: "research-analytics-profit-factor",
      value: profitFactor,
      title: exactWhenRounded(risk.profit_factor, profitFactor),
      source: "risk.profit_factor · gross profit / gross loss of round trips, after fees",
    },
    {
      label: "Expectancy",
      testId: "research-analytics-expectancy",
      value: expectancy,
      title: exactWhenRounded(risk.expectancy, expectancy),
      source: "risk.expectancy · mean net profit per round trip after fees, quote currency",
    },
  ];
}

/**
 * An export button's state for the result on screen. A run belongs to the
 * result it exports: once another result shows, it neither keeps the button
 * busy nor reports, though its file, named by its job, is still handed over.
 * A run is complete only once its file is handed to the browser.
 */
function useResultExport(storedResult: StoredResult | null) {
  const [run, setRun] = useState<{ result: StoredResult; busy: boolean; error: string | null } | null>(null);
  // Set before any await, so a second activation before React commits is ignored.
  const inFlight = useRef<StoredResult | null>(null);
  const shown = run !== null && run.result === storedResult ? run : null;
  const start = async (
    download: () => Promise<Response>,
    name: string,
    failure: (err: unknown) => string,
  ): Promise<void> => {
    const exported = storedResult;
    if (exported === null || inFlight.current === exported) return;
    inFlight.current = exported;
    setRun({ result: exported, busy: true, error: null });
    let error: string | null = null;
    try {
      const url = URL.createObjectURL(await (await download()).blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = name;
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      URL.revokeObjectURL(url);
    } catch (err) {
      error = failure(err);
    } finally {
      if (inFlight.current === exported) inFlight.current = null;
    }
    setRun((prev) => (prev?.result === exported ? { result: exported, busy: false, error } : prev));
  };
  return { busy: shown?.busy === true, error: shown?.error ?? null, done: shown?.busy === false, start };
}

function exportStatus(state: { busy: boolean; error: string | null; done: boolean }, busyLabel: string): string {
  if (state.busy) return busyLabel;
  if (state.error !== null) return "Export failed";
  return state.done ? "Export complete" : "";
}

/** The opens of the first and last bars the loaded result's run scored, which may differ from the form; else `null`. */
function scoredWindow({ trace }: StoredResult): { fromMs: number; toMs: number } | null {
  const fromMs: unknown = trace[0]?.bar_ts;
  const toMs: unknown = trace.at(-1)?.bar_ts;
  return isBarTime(fromMs) && isBarTime(toMs) && fromMs <= toMs ? { fromMs, toMs } : null;
}

/** Whole milliseconds a date can hold (a JavaScript Date spans 8.64e15 ms either side of 1970). */
function isBarTime(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && Math.abs(value) <= 8.64e15;
}

/** A scored bar's open in UTC, to the minute unless it has seconds, as the From (UTC) and To (UTC) fields take it. */
function UtcBarOpen({ ms }: { ms: number }): JSX.Element {
  return <time dateTime={new Date(ms).toISOString()}>{msToUtcFieldValue(ms).replace("T", " ")}</time>;
}

/** An engine time as plain local words, with the exact UTC stamp kept (M40.9). */
function TradeTime({ ms }: { ms: number }): JSX.Element {
  const shown = plainTime(ms);
  if (shown.iso === null) {
    return <>{shown.text}</>;
  }
  return (
    <time dateTime={shown.iso} title={shown.iso}>
      {shown.text}
    </time>
  );
}

function priceText(value: string | null, missing = "unavailable"): string {
  return value === null ? missing : (formatPrice(value) ?? "unavailable");
}

/** A price in running text, with the exact wire value in its title when rounded. */
function ExactPrice({ exact, testId }: { exact: string | null; testId: string }): JSX.Element {
  const shown = priceText(exact);
  return (
    <span data-testid={testId} title={exactWhenRounded(exact, shown)}>
      {shown}
    </span>
  );
}

function TradeRow({ trade, index }: { trade: ResearchTrade; index: number }): JSX.Element {
  const id = `research-analytics-trade-${index}`;
  const fees = formatDecimalAmount(trade.fees);
  const net = formatDecimalAmount(trade.net_pnl);
  const cell = (
    key: string,
    value: string,
    exact: string | null = null,
  ): JSX.Element => (
    <td data-testid={`${id}-${key}`} title={exactWhenRounded(exact, value)}>
      {value}
    </td>
  );
  return (
    <tr data-testid={id}>
      <td data-testid={`${id}-entry`}>
        <TradeTime ms={trade.entry_ts_ms} />
      </td>
      <td data-testid={`${id}-exit`}>
        <TradeTime ms={trade.exit_ts_ms} />
      </td>
      {cell("bars", String(trade.bars_held))}
      {cell("entry-price", priceText(trade.entry_price), trade.entry_price)}
      {cell("exit-price", priceText(trade.exit_price), trade.exit_price)}
      {cell("exit-kind", trade.exit_kind === "stop" ? "Stop" : "Signal")}
      {cell("planned-stop", priceText(trade.planned_stop), trade.planned_stop)}
      {cell("stop-fill", priceText(trade.stop_fill, "not stopped"), trade.stop_fill)}
      {cell("fees", fees, trade.fees)}
      {cell("net", net, trade.net_pnl)}
      {cell("return", formatDecimalPercent(trade.return_pct), trade.return_pct)}
      {cell("mae", formatDecimalPercent(trade.mae_pct), trade.mae_pct)}
      {cell("mfe", formatDecimalPercent(trade.mfe_pct), trade.mfe_pct)}
    </tr>
  );
}

function AnalyticsBody({ analytics, jobId }: { analytics: ResearchAnalytics; jobId: string | null }): JSX.Element {
  const { trades, open_trade: open, missed_entries: missed } = analytics;
  return (
    <>
      <dl className="kbot-research__metrics">
        {buildRiskCells(analytics.risk).map((metric) => renderMetricCell(metric))}
      </dl>
      {trades !== null && trades.length > 0 ? <TradeCsvExport trades={trades} basis={analytics.basis} jobId={jobId} /> : null}
      {trades === null ? (
        <p
          className="kbot-research__status"
          data-testid="research-analytics-trades-unavailable"
        >
          Round trips unavailable: this run's fills did not reconcile with its ledger.
        </p>
      ) : trades.length === 0 ? (
        <p className="kbot-research__status" data-testid="research-analytics-no-trades">
          No round trips in this window.
        </p>
      ) : (
        <div
          className="kbot-research__per-year-scroll kbot-research__trade-scroll"
          data-testid="research-analytics-trades"
        >
          <table className="kbot-research__per-year-table kbot-research__trade-table">
            <thead>
              <tr>
                <th scope="col">Entry</th>
                <th scope="col">Exit</th>
                <th scope="col">Bars held</th>
                <th scope="col">Entry price</th>
                <th scope="col">Exit price</th>
                <th scope="col">Exit by</th>
                <th scope="col">Planned stop</th>
                <th scope="col">Stop fill</th>
                <th scope="col">Fees</th>
                <th scope="col">Net after fees</th>
                <th scope="col">Return on entry</th>
                <th scope="col">Lowest vs entry (MAE)</th>
                <th scope="col">Highest vs entry (MFE)</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((trade, index) => (
                <TradeRow key={`${trade.entry_ts_ms}-${index}`} trade={trade} index={index} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {open !== null ? (
        <p className="kbot-research__panel-note" data-testid="research-analytics-open-trade">
          Still open at the last bar: entered <TradeTime ms={open.entry_ts_ms} /> at{" "}
          <ExactPrice testId="research-analytics-open-entry-price" exact={open.entry_price} />, held{" "}
          {barsText(open.bars_held)}, planned stop{" "}
          <ExactPrice testId="research-analytics-open-planned-stop" exact={open.planned_stop} />. Not
          counted as a round trip.
        </p>
      ) : null}
      {missed !== null ? (
        <p className="kbot-research__panel-note" data-testid="research-analytics-missed">
          {missed.length === 0
            ? "Missed entries: none"
            : `Missed entries: ${missed.length} (the budget bought less than the smallest quantity)`}
        </p>
      ) : null}
    </>
  );
}

const UNCERTAINTY_PREFIX = "Simulated return per round trip";
const UNCERTAINTY_LOAD_LABEL = "Show uncertainty";
const UNCERTAINTY_LOADING_LABEL = "Loading uncertainty…";

function roundTripsText(count: number): string {
  return `${count} round trip${count === 1 ? "" : "s"}`;
}

/**
 * The uncertainty block in plain words, labelled simulated, each figure
 * rounded through `components/format` (two places for a percent):
 * "Simulated return per round trip, 64 round trips: mean 0.50%, standard
 * deviation 2.00%, standard error 0.25%; 95% interval for the mean 0.01% to
 * 0.99% (normal approximation)". Below 30 round trips the server's
 * "too few round trips for an interval (N)" stands in for the interval.
 */
function describeUncertainty(u: ResearchUncertainty): string {
  const head = `${UNCERTAINTY_PREFIX}, ${roundTripsText(u.round_trips)}`;
  const interval =
    u.interval === null
      ? (u.interval_note ?? "no interval")
      : `${u.interval.confidence_pct}% interval for the mean ` +
        `${formatDecimalPercent(u.interval.low_return_pct)} to ` +
        `${formatDecimalPercent(u.interval.high_return_pct)} (normal approximation)`;
  if (u.mean_return_pct === null) {
    return `${head}: no mean without a closed round trip; ${interval}`;
  }
  const mean = `mean ${formatDecimalPercent(u.mean_return_pct)}`;
  const spread =
    u.stdev_return_pct === null || u.stderr_return_pct === null
      ? "standard deviation and standard error need 2 round trips"
      : `standard deviation ${formatDecimalPercent(u.stdev_return_pct)}, ` +
        `standard error ${formatDecimalPercent(u.stderr_return_pct)}`;
  return `${head}: ${mean}, ${spread}; ${interval}`;
}

/** The exact wire values behind the rounded uncertainty line, for its title. */
function uncertaintyTitle(u: ResearchUncertainty): string {
  const parts: string[] = [];
  if (u.mean_return_pct !== null) parts.push(`mean ${u.mean_return_pct}`);
  if (u.stdev_return_pct !== null) parts.push(`sample standard deviation ${u.stdev_return_pct}`);
  if (u.stderr_return_pct !== null) parts.push(`standard error ${u.stderr_return_pct}`);
  if (u.interval !== null) {
    parts.push(
      `interval ${u.interval.low_return_pct} to ${u.interval.high_return_pct} (z = ${u.interval.z})`,
    );
  }
  return parts.join("; ");
}

type UncertaintyLineProps = {
  load: AnalyticsLoad | null;
  canLoad: boolean;
  onLoad: () => void;
};

/**
 * The uncertainty of the per-round-trip return, beside the round-trip sample
 * line (F20). It reads the job's analytics side-car on request, the same
 * read as Trades and risk; a side-car written before the block existed, or
 * none at all, reads unavailable.
 */
function UncertaintyLine({ load, canLoad, onLoad }: UncertaintyLineProps): JSX.Element {
  let text: string;
  let title: string | undefined;
  if (!canLoad || load?.status === "unavailable") {
    text = `${UNCERTAINTY_PREFIX}: uncertainty unavailable`;
  } else if (load === null) {
    text = `${UNCERTAINTY_PREFIX}: uncertainty not loaded`;
  } else if (load.status === "loading") {
    text = `${UNCERTAINTY_PREFIX}: uncertainty loading`;
  } else if (load.status === "failed") {
    text = `${UNCERTAINTY_PREFIX}: uncertainty read failed`;
  } else if (load.analytics.uncertainty == null) {
    text = `${UNCERTAINTY_PREFIX}: uncertainty unavailable`;
  } else {
    text = describeUncertainty(load.analytics.uncertainty);
    title = uncertaintyTitle(load.analytics.uncertainty) || undefined;
  }
  const showButton =
    canLoad && (load === null || load.status === "loading" || load.status === "failed");
  return (
    <div className="kbot-research__uncertainty" data-testid="research-result-uncertainty">
      <p
        className="kbot-research__panel-note kbot-research__uncertainty-text"
        data-testid="research-result-uncertainty-text"
        title={title}
      >
        {text}
      </p>
      {showButton ? (
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-result-uncertainty-load"
          aria-busy={load?.status === "loading"}
          disabled={load?.status === "loading"}
          onClick={onLoad}
        >
          {load?.status === "loading" ? UNCERTAINTY_LOADING_LABEL : UNCERTAINTY_LOAD_LABEL}
        </button>
      ) : null}
    </div>
  );
}

type AnalyticsPanelProps = {
  load: AnalyticsLoad | null;
  canLoad: boolean;
  onLoad: () => void;
  /** Names the round-trip CSV file. */
  jobId: string | null;
};

/**
 * The backtest trade list and risk metrics (KRELL-SIGNAL-20261010), collapsed
 * under an Advanced badge and labelled backtest. Read on request from the
 * job's analytics side-car; definitions are in docs/metrics.md.
 */
function AnalyticsPanel({ load, canLoad, onLoad, jobId }: AnalyticsPanelProps): JSX.Element {
  const showButton =
    canLoad &&
    (load === null || load.status === "loading" || load.status === "failed");
  const unavailable = !canLoad || load?.status === "unavailable";
  return (
    <section className="kbot-research__panel" data-testid="research-analytics">
      <DisclosureSection
        bare
        title={ANALYTICS_TITLE}
        summary={ANALYTICS_SUMMARY}
        badge="Advanced"
        badgeTone="advanced"
        forceOpen={load?.status === "failed"}
        data-testid="research-analytics-disclosure"
      >
        <p className="kbot-research__panel-note" data-testid="research-analytics-basis">
          {ANALYTICS_BASIS}
        </p>
        {load?.status === "loaded" ? <AnalyticsBody analytics={load.analytics} jobId={jobId} /> : null}
        {load?.status === "failed" ? (
          <p
            className="kbot-research__error"
            role="alert"
            data-testid="research-analytics-error"
          >
            Reading trades and risk failed ({load.message}) — use {ANALYTICS_LOAD_LABEL} to retry
          </p>
        ) : null}
        {unavailable ? (
          <p
            className="kbot-research__status"
            data-testid="research-analytics-unavailable"
          >
            Trades and risk unavailable for this job.
          </p>
        ) : null}
        {showButton ? (
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-analytics-load"
            aria-busy={load?.status === "loading"}
            disabled={load?.status === "loading"}
            onClick={onLoad}
          >
            {load?.status === "loading" ? ANALYTICS_LOADING_LABEL : ANALYTICS_LOAD_LABEL}
          </button>
        ) : null}
      </DisclosureSection>
    </section>
  );
}

type TraceListProps = {
  trace: TraceBar[];
  /** The one row whose detail shows; -1 for none. */
  selectedIndex: number;
  onSelectBar: (label: string, index: number | null) => void;
  /** A chart open: scroll this row into view, mounting it if needed. */
  reveal: { index: number } | null;
};

type TraceRowProps = {
  label: string;
  index: number;
  /** No time of its own: the row is picked by its position. */
  undated: boolean;
  active: boolean;
  height: number;
  register: (index: number, node: HTMLButtonElement | null) => void;
  navigate: (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => void;
  select: (label: string, index: number | null) => void;
};

// A selection changes at most two rows. Keep the mounted focus targets
// registered while the selection changes or a pending fill read settles.
const TraceRow = memo(function TraceRow({
  label, index, undated, active, height, register, navigate, select,
}: TraceRowProps) {
  const attach = useCallback((node: HTMLButtonElement | null) => register(index, node), [index, register]);
  return (
    <button
      type="button"
      className={"kbot-research__trace-button" + (active ? " kbot-research__trace-button--active" : "")}
      aria-pressed={active}
      ref={attach}
      onKeyDown={event => navigate(event, index)}
      onClick={() => select(label, undated ? index : null)}
      style={{ height }}
    >
      {label}
    </button>
  );
});

/**
 * Windowed trace list: a fixed-height scroll container with a tall
 * spacer behind a small slice of visible rows. The scroll handler
 * recomputes the start/end indices and React re-mounts only the
 * mounted rows; everything outside the slice is unmounted. No new
 * runtime dependency is required.
 */
function TraceList({
  trace,
  selectedIndex,
  onSelectBar,
  reveal,
}: TraceListProps): JSX.Element {
  const total = trace.length;
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const rowRefs = useRef(new Map<number, HTMLButtonElement>());
  const pendingFocus = useRef<number | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewportHeight, setViewportHeight] = useState(TRACE_VIEWPORT_HEIGHT);
  const [rowHeight, setRowHeight] = useState(TRACE_ROW_HEIGHT);

  // Only the resized spacer allows the browser to reach the new offset.
  useLayoutEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollTop;
  }, [rowHeight, viewportHeight]);

  // Measure and observe before the first paint, including narrow touch layouts.
  useLayoutEffect(() => {
    const node = scrollRef.current;
    if (!node) {
      return;
    }
    const update = (): void => {
      const height = node.clientHeight || TRACE_VIEWPORT_HEIGHT;
      const size = node.clientWidth > 0 && node.clientWidth <= 640 ? 44 : TRACE_ROW_HEIGHT;
      // Keep the focused button mounted while changing row heights.
      let top = node.scrollTop;
      if (size !== rowHeight || height !== viewportHeight) {
        for (const [index, row] of rowRefs.current) {
          if (row !== document.activeElement) continue;
          top = Math.max((index + 1) * size - height, Math.min(index * size, top));
          break;
        }
      }
      setScrollTop(Math.max(0, Math.min(top, total * size - height)));
      setViewportHeight(height);
      setRowHeight(size);
    };
    update();
    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver(update);
      observer.observe(node);
      return () => {
        observer.disconnect();
      };
    }
    return undefined;
  }, [total, rowHeight, viewportHeight]);

  const visibleCount = Math.max(
    1,
    Math.ceil(viewportHeight / rowHeight) + 1,
  );
  const startIndex = Math.max(
    0,
    Math.floor(scrollTop / rowHeight) - TRACE_OVERSCAN_ROWS,
  );
  const endIndex = Math.min(
    total,
    startIndex + visibleCount + TRACE_OVERSCAN_ROWS * 2,
  );
  const slice = useMemo(
    () => trace.slice(startIndex, endIndex).map((bar, offset) => ({
      label: readBarTs(bar, startIndex + offset),
      undated: !hasBarTime(bar),
    })),
    [trace, startIndex, endIndex],
  );

  // The DOM scrolls at full precision. Move the rendered window only
  // when the viewport reaches the edge of its existing overscan.
  const followScroll = useCallback((top: number): void => {
    setScrollTop(anchor => Math.abs(top - anchor) >= rowHeight * TRACE_OVERSCAN_ROWS ? top : anchor);
  }, [rowHeight]);

  const handleScroll = (event: React.UIEvent<HTMLDivElement>): void => {
    followScroll(event.currentTarget.scrollTop);
  };

  // Centre a chart-opened row that is out of view. Focus stays in the chart.
  useLayoutEffect(() => {
    const node = scrollRef.current;
    if (!node || reveal === null || reveal.index < 0 || reveal.index >= total) return;
    const height = node.clientHeight || viewportHeight;
    const top = reveal.index * rowHeight;
    if (top >= node.scrollTop && top + rowHeight <= node.scrollTop + height) return;
    node.scrollTop = Math.max(0, Math.min(top - Math.floor((height - rowHeight) / 2), total * rowHeight - height));
    setScrollTop(node.scrollTop);
  }, [reveal]);

  useLayoutEffect(() => {
    const target = pendingFocus.current;
    if (target === null) return;
    const row = rowRefs.current.get(target);
    if (row) {
      row.focus({ preventScroll: true });
      pendingFocus.current = null;
    }
  });

  const register = useCallback((index: number, node: HTMLButtonElement | null) => {
    if (node) rowRefs.current.set(index, node);
    else rowRefs.current.delete(index);
  }, []);

  const handleRowKeyDown = useCallback((
    event: React.KeyboardEvent<HTMLButtonElement>,
    index: number,
  ): void => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    let target: number;
    switch (event.key) {
      case "ArrowUp":
        target = Math.max(0, index - 1);
        break;
      case "ArrowDown":
        target = Math.min(total - 1, index + 1);
        break;
      case "Home":
        target = 0;
        break;
      case "End":
        target = total - 1;
        break;
      default:
        return;
    }
    const node = scrollRef.current;
    if (!node) return;
    event.preventDefault();
    const height = node.clientHeight || viewportHeight;
    const top = target * rowHeight;
    const bottom = top + rowHeight;
    // Manual scrolling can come before its scroll event, so start from the
    // real offset. Read it again only after a write the browser may clamp.
    let offset = node.scrollTop;
    const alignedTop = top < offset
      ? top
      : bottom > offset + height ? bottom - height : offset;
    const next = Math.max(0, Math.min(alignedTop, total * rowHeight - height));
    if (next !== offset) {
      node.scrollTop = next;
      offset = node.scrollTop;
    }
    pendingFocus.current = target;
    followScroll(offset);
    // Already-mounted targets need no render; other targets focus after commit.
    const row = rowRefs.current.get(target);
    if (row) {
      if (row.ownerDocument.activeElement !== row) row.focus({ preventScroll: true });
      pendingFocus.current = null;
    }
  }, [total, viewportHeight, rowHeight, followScroll]);

  const totalHeight = total * rowHeight;

  return (
    <>
      <p
        className="kbot-research__trace-count"
        data-testid="research-trace-count"
        aria-label="Trace rows in this result"
      >
        {total}
      </p>
      <div
        className="kbot-research__trace-scroll"
        data-testid="research-trace-scroll"
        ref={scrollRef}
        onScroll={handleScroll}
        style={{
          height: TRACE_VIEWPORT_HEIGHT,
          overflowY: "auto",
          position: "relative",
        }}
      >
        <div
          aria-hidden="true"
          style={{
            height: totalHeight,
            pointerEvents: "none",
          }}
        />
        <div
          style={{
            position: "absolute",
            top: startIndex * rowHeight,
            left: 0,
            right: 0,
          }}
        >
          {slice.map(({ label, undated }, offset) => {
            const index = startIndex + offset;
            // Exactly the row whose detail shows, even when rows repeat a time.
            const active = index === selectedIndex;
            return (
              <TraceRow
                key={`bar-${label}-${index}`}
                label={label}
                index={index}
                undated={undated}
                active={active}
                height={rowHeight}
                register={register}
                navigate={handleRowKeyDown}
                select={onSelectBar}
              />
            );
          })}
        </div>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Batch over fixed dates (F21)
// ---------------------------------------------------------------------------

const BATCH_TITLE = "Batch over fixed dates";
const BATCH_NOTE =
  "Run this strategy over up to 8 fixed windows, one after another. Each window " +
  "takes the dataset path, From and To set above, and the venue, pair and " +
  "timeframe set here. Fee, slippage and holdout come from the setup. Every " +
  "window is recorded, refused ones included.";
const BATCH_NO_STRATEGY_ERROR = "Enter a pack path above, or open a saved revision, to run a batch.";
const BATCH_EMPTY_COPY = "No windows yet. Set a dataset and window above, then add it.";
const BATCH_SUBMIT_BUSY_LABEL = "Submitting batch…";
const BATCH_LOADING_LABEL = "Loading batch…";
const BATCH_POLL_MS = 250;
/**
 * Reads of the batch job that may fail in a row (about ten seconds) before
 * the panel stops following it. A job that answers is followed for as long
 * as it runs, however long that is.
 */
const BATCH_UNREADABLE_LIMIT = 40;
const BATCH_TERMINAL_STATES: ReadonlySet<string> = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "interrupted",
]);
/** The engine's honesty labels, in words; an unknown label is not shown. */
const BATCH_LABEL_WORDS: Readonly<Record<string, string>> = { simulated: "Simulated" };
const BATCH_STATE_WORDS: Readonly<Record<string, string>> = {
  queued: "Batch queued",
  running: "Batch running",
  cancelling: "Batch cancelling",
  succeeded: "Batch finished",
  failed: "Batch failed",
  cancelled: "Batch cancelled",
  interrupted: "Batch stopped by a restart",
};
/**
 * The four M28.10 result cells a batch row shows (`buildMetricCells`), each
 * under its own per-row test id.
 */
const BATCH_METRIC_CELLS: ReadonlyArray<{ testId: string; key: string }> = [
  { testId: "research-result-total-return-pct", key: "total-return-pct" },
  { testId: "research-result-max-drawdown", key: "max-drawdown" },
  { testId: "research-result-trade-count", key: "trade-count" },
  { testId: "research-result-buy-and-hold-return-pct", key: "buy-and-hold-return-pct" },
];

/** A member's four result cells, read from its receipt by the single result's own readers. */
function batchMetricCells(receipt: Record<string, unknown> | null): MetricCell[] {
  const cells = buildMetricCells(receipt ?? {});
  return BATCH_METRIC_CELLS.map(
    ({ testId }) => cells.find((cell) => cell.testId === testId) as MetricCell,
  );
}

/** The engine's code for a member whose run ended after the batch was cancelled. */
const BATCH_MEMBER_CANCELLED = "cancelled";

function isCancelledMember(member: ResearchBatchMember): boolean {
  return member.status === "refused" && member.code === BATCH_MEMBER_CANCELLED;
}

function batchMemberResult(member: ResearchBatchMember): string {
  if (member.status === "ok") {
    return "Scored";
  }
  if (member.status === "not_run") {
    return "Not run";
  }
  if (isCancelledMember(member)) {
    return `Cancelled: ${member.message ?? "The batch was cancelled before this member's result was kept."}`;
  }
  const code = member.code ?? "refused";
  return `Refused (${code}): ${member.message ?? "This member was refused."}`;
}

function describeBatch(batch: ResearchBatch): string {
  const count = (status: ResearchBatchMember["status"]): number =>
    batch.members.filter((member) => member.status === status).length;
  const cancelled = batch.members.filter(isCancelledMember).length;
  const state = BATCH_STATE_WORDS[batch.state] ?? `Batch ${batch.state}`;
  const parts = [`${count("ok")} of ${batch.members.length} scored`, `${count("refused") - cancelled} refused`];
  if (cancelled > 0) {
    parts.push(`${cancelled} cancelled`);
  }
  parts.push(`${count("not_run")} not run`);
  return `${state}: ${parts.join(", ")}.`;
}

function describeBatchProgress(
  progress: { done: number; total: number; unit: string } | null,
): string {
  if (progress === null || progress.unit !== "member") {
    return "Waiting for the batch…";
  }
  return `Running the batch: ${progress.done} of ${progress.total} windows done…`;
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

const BATCH_RESULT_COLUMN = "Result";
const BATCH_COVERAGE_COLUMN = "Data coverage";
const BATCH_RUN_ID_COLUMN = "Run id";

/** The batch members' run labels (GET /api/v1/jobs/{id}/label), read once the batch is shown. */
type MemberLabelsLoad =
  | { status: "loading" }
  | { status: "loaded"; labels: Array<string | null> }
  | { status: "unavailable" }
  | { status: "failed" };

/**
 * A member's development or confirmation label, as the server derived it
 * from the member's own run record; `null` for a member that never ran
 * (it has no record, so no label).
 */
function batchMemberLabel(labels: MemberLabelsLoad | null, index: number): string | null {
  if (labels === null || labels.status === "unavailable") {
    return "label unavailable";
  }
  switch (labels.status) {
    case "loading":
      return "label loading";
    case "failed":
      return "label read failed";
    case "loaded":
      return index < labels.labels.length ? labels.labels[index] : "label unavailable";
  }
}

/**
 * One member's row: its window, result, the four result cells, coverage and
 * run id. Each cell carries its column's name in `data-label`, which the
 * phone layout shows beside the value; the explicit table roles keep the
 * row a table row when that layout stops drawing it as one. The member's
 * development or confirmation label sits in its row header, under the
 * window, so the table keeps its columns.
 */
function BatchMemberRow({
  member,
  label,
}: {
  member: ResearchBatchMember;
  label: string | null;
}): JSX.Element {
  const id = `research-batch-member-${member.index}`;
  const coverage = member.coverage === null ? "unavailable" : researchCoverageLine(member.coverage);
  return (
    <tr
      role="row"
      data-testid={id}
      className={`kbot-research__batch-row kbot-research__batch-row--${member.status}`}
    >
      <th scope="row" role="rowheader" data-testid={`${id}-window`}>
        <span className="kbot-research__batch-member-market">
          {`${member.index + 1}. ${member.venue} ${member.pair} ${member.timeframe}`}
        </span>
        <span className="kbot-research__batch-member-window">
          <TradeTime ms={member.from_ms} /> to <TradeTime ms={member.to_ms} />
        </span>
        {label !== null ? (
          <span className="kbot-research__batch-member-run-label" data-testid={`${id}-label`}>
            {label}
          </span>
        ) : null}
      </th>
      <td
        role="cell"
        data-testid={`${id}-result`}
        data-label={BATCH_RESULT_COLUMN}
        className="kbot-research__batch-wrap kbot-research__batch-result-cell"
      >
        {batchMemberResult(member)}
      </td>
      {batchMetricCells(member.receipt).map((cell, position) => (
        <td
          role="cell"
          key={BATCH_METRIC_CELLS[position].key}
          data-testid={`${id}-${BATCH_METRIC_CELLS[position].key}`}
          data-label={cell.label}
          title={cell.title}
          className={cell.value === "unavailable" ? "kbot-research__per-year-value--unavailable" : undefined}
        >
          {cell.value}
        </td>
      ))}
      <td
        role="cell"
        data-testid={`${id}-coverage`}
        data-label={BATCH_COVERAGE_COLUMN}
        className="kbot-research__batch-wrap"
        title={member.coverage === null ? undefined : researchCoverageMissingTitle(member.coverage)}
      >
        {coverage}
      </td>
      <td
        role="cell"
        data-testid={`${id}-run-id`}
        data-label={BATCH_RUN_ID_COLUMN}
        className="kbot-research__batch-run-id"
      >
        {member.run_id ?? "unavailable"}
      </td>
    </tr>
  );
}

/** Every member of a batch, one row each, labelled simulated (KRELL-SIGNAL-20261010). */
function BatchTable({
  batch,
  memberLabels,
}: {
  batch: ResearchBatch;
  memberLabels: MemberLabelsLoad | null;
}): JSX.Element {
  const labels = batch.labels
    .map((label) => BATCH_LABEL_WORDS[label])
    .filter((label): label is string => label !== undefined);
  const headers = batchMetricCells(null);
  return (
    <div className="kbot-research__batch-result" data-testid="research-batch-result">
      {labels.length > 0 ? (
        <ul className="kbot-research__batch-labels" aria-label="Result labels">
          {labels.map((label) => (
            <li key={label} className="kbot-research__batch-label" data-testid="research-batch-label">
              {label}
            </li>
          ))}
        </ul>
      ) : null}
      <p className="kbot-research__result-honesty" data-testid="research-batch-honesty">
        {RESULT_HONESTY_COPY}
      </p>
      <ScoredModels values={batch.fill_models} />
      <p className="kbot-research__status" data-testid="research-batch-summary">
        {describeBatch(batch)}
      </p>
      <div className="kbot-research__per-year-scroll kbot-research__batch-scroll">
        <table
          role="table"
          className="kbot-research__per-year-table kbot-research__batch-table"
          data-testid="research-batch-table"
          aria-label="Batch members"
        >
          <thead role="rowgroup">
            <tr role="row">
              <th scope="col" role="columnheader">Window</th>
              <th scope="col" role="columnheader">{BATCH_RESULT_COLUMN}</th>
              {headers.map((cell) => (
                <th scope="col" role="columnheader" key={cell.testId} title={cell.source}>
                  {cell.label}
                </th>
              ))}
              <th scope="col" role="columnheader">{BATCH_COVERAGE_COLUMN}</th>
              <th scope="col" role="columnheader">{BATCH_RUN_ID_COLUMN}</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            {batch.members.map((member) => (
              <BatchMemberRow
                key={member.index}
                member={member}
                label={batchMemberLabel(memberLabels, member.index)}
              />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type BatchLoad =
  | { status: "waiting"; progress: { done: number; total: number; unit: string } | null }
  | { status: "loading" }
  | { status: "loaded"; batch: ResearchBatch }
  | { status: "unavailable" }
  | { status: "failed"; message: string };

type BatchPanelProps = {
  client: ResearchClient;
  revisionId: string | null;
  packPath: string;
  datasetPath: string;
  fromMs: string;
  toMs: string;
  feeBps: string;
  slippageBps: string;
  holdoutFrom: string;
  holdoutTo: string;
  market: PackMarket | undefined;
};

// Adding a window leaves the windows already listed alone. Removing one
// renumbers the windows after it and moves their Remove targets, so those
// render again. `localYear` is not shown: when it changes, the short dates
// gain or lose their year.
const BatchDraftWindow = memo(function BatchDraftWindow({
  member,
  index,
  onRemove,
}: {
  member: BatchMemberRequest;
  index: number;
  onRemove: (index: number) => void;
  localYear: number;
}): JSX.Element {
  return (
    <li className="kbot-research__batch-draft-item" data-testid={`research-batch-draft-${index}`}>
      <span className="kbot-research__batch-draft-text">
        <span>{`${index + 1}. ${member.venue} ${member.pair} ${member.timeframe}`}</span>
        <span>
          <TradeTime ms={member.fromMs} /> to <TradeTime ms={member.toMs} />
        </span>
        <span className="kbot-research__batch-draft-dataset">{member.datasetPath}</span>
      </span>
      <button
        type="button"
        className="kbot-research__action"
        aria-label={`Remove window ${index + 1}`}
        onClick={() => onRemove(index)}
      >
        Remove
      </button>
    </li>
  );
});

/**
 * Batch research over fixed dates (F21, KRELL-SIGNAL-20261010). Each window
 * added here is one member of a research.batch job: the setup's dataset path
 * and window, with this panel's venue, pair and timeframe. The batch runs the
 * members one after another on this machine and records every one, refused
 * ones included; the table shows each from its own receipt.
 */
function BatchPanel({
  client,
  revisionId,
  packPath,
  datasetPath,
  fromMs,
  toMs,
  feeBps,
  slippageBps,
  holdoutFrom,
  holdoutTo,
  market,
}: BatchPanelProps): JSX.Element {
  const [venue, setVenue] = useState("");
  const [pair, setPair] = useState("");
  const [timeframe, setTimeframe] = useState("");
  const [members, setMembers] = useState<BatchMemberRequest[]>([]);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const submitInFlight = useRef(false);
  const [jobId, setJobId] = useState<string | null>(null);
  // The batch job the panel follows; a newer batch or unmount stops the old poll.
  const followed = useRef<string | null>(null);
  const [load, setLoad] = useState<BatchLoad | null>(null);
  const [memberLabels, setMemberLabels] = useState<MemberLabelsLoad | null>(null);
  const [jobError, setJobError] = useState<{ code: string; message: string } | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);

  // The strategy's own market fills the venue and pair; either can be changed.
  // A new market sets both while this render runs, so no screen shows the
  // new market beside the old venue and pair. With no market, the fields
  // keep what they hold and the next market fills them again.
  const marketVenue = market?.venue;
  const marketPair = market?.pair;
  const [source, setSource] = useState<{ venue?: string; pair?: string }>({});
  if (marketVenue !== source.venue || marketPair !== source.pair) {
    setSource({ venue: marketVenue, pair: marketPair });
    if (marketVenue !== undefined && marketPair !== undefined) {
      setVenue(RESEARCH_BATCH_VENUES.includes(marketVenue) ? marketVenue : "");
      setPair(marketPair);
    }
  }

  useEffect(
    () => () => {
      followed.current = null;
    },
    [],
  );

  const handleAdd = (): void => {
    if (members.length >= RESEARCH_BATCH_MAX_MEMBERS) {
      setFormError(`A batch holds at most ${RESEARCH_BATCH_MAX_MEMBERS} windows.`);
      return;
    }
    if (datasetPath.trim() === "") {
      setFormError("Enter a dataset path above to add this window.");
      return;
    }
    const from = parseRequiredIntegerField(fromMs, "From must be an integer timestamp");
    if (!from.ok) {
      setFormError(from.error);
      return;
    }
    const to = parseRequiredIntegerField(toMs, "To must be an integer timestamp");
    if (!to.ok) {
      setFormError(to.error);
      return;
    }
    if (from.value < 0 || to.value < 0) {
      setFormError("From and To must be 0 or later for a batch window.");
      return;
    }
    if (from.value > to.value) {
      setFormError("From must be less than or equal to To for the inclusive scored window");
      return;
    }
    if (!RESEARCH_BATCH_VENUES.includes(venue)) {
      setFormError(`Pick the window's venue: ${RESEARCH_BATCH_VENUES.join(" or ")}.`);
      return;
    }
    if (pair.trim() === "") {
      setFormError("Enter the window's pair, for example SUIUSD.");
      return;
    }
    if (timeframe.trim() === "") {
      setFormError("Enter the window's timeframe, for example 1h.");
      return;
    }
    setFormError(null);
    setMembers((previous) => [
      ...previous,
      {
        datasetPath,
        fromMs: from.value,
        toMs: to.value,
        venue,
        pair: pair.trim(),
        timeframe: timeframe.trim(),
      },
    ]);
  };

  // Each member's development or confirmation label, from the server.
  const readMemberLabels = async (id: string): Promise<void> => {
    const getRunLabel = client.getRunLabel;
    if (getRunLabel === undefined) {
      setMemberLabels({ status: "unavailable" });
      return;
    }
    setMemberLabels({ status: "loading" });
    try {
      const read = await getRunLabel.call(client, id);
      if (followed.current === id) {
        setMemberLabels(
          read === null || read.members === null
            ? { status: "unavailable" }
            : { status: "loaded", labels: read.members },
        );
      }
    } catch {
      if (followed.current === id) {
        setMemberLabels({ status: "failed" });
      }
    }
  };

  const readBatch = async (id: string): Promise<void> => {
    const getBatch = client.getBatch;
    if (getBatch === undefined) {
      return;
    }
    setLoad({ status: "loading" });
    try {
      const batch = await getBatch.call(client, id);
      if (followed.current === id) {
        setLoad(batch === null ? { status: "unavailable" } : { status: "loaded", batch });
        if (batch !== null) {
          void readMemberLabels(id);
        }
      }
    } catch (err) {
      if (followed.current === id) {
        setLoad({ status: "failed", message: errorText(err) });
      }
    }
  };

  const follow = async (id: string): Promise<void> => {
    let unreadable = 0;
    for (;;) {
      if (followed.current !== id) {
        return;
      }
      let snap: Awaited<ReturnType<ResearchClient["getJob"]>> = null;
      try {
        snap = await client.getJob(id);
      } catch {
        snap = null;
      }
      if (followed.current !== id) {
        return;
      }
      if (snap !== null && BATCH_TERMINAL_STATES.has(snap.state)) {
        if (snap.state === "failed") {
          setJobError(snap.error ?? { code: "job_failed", message: "job failed" });
        }
        // Members already done stay recorded, whatever state the batch ended in.
        await readBatch(id);
        return;
      }
      if (snap === null) {
        unreadable += 1;
        if (unreadable >= BATCH_UNREADABLE_LIMIT) {
          setLoad({ status: "failed", message: "the batch job could not be read" });
          return;
        }
      } else {
        unreadable = 0;
        // Still running: keep following it, with Cancel batch on offer.
        setLoad({ status: "waiting", progress: snap.progress ?? null });
      }
      await new Promise((resolve) => setTimeout(resolve, BATCH_POLL_MS));
    }
  };

  const handleRun = async (): Promise<void> => {
    const submitBatch = client.submitBatch;
    if (submitInFlight.current || submitBatch === undefined) {
      return;
    }
    if (members.length === 0) {
      setFormError("Add at least one window to run a batch.");
      return;
    }
    // A batch runs one strategy: the saved revision, or else the typed pack path.
    if (!revisionId && packPath.trim() === "") {
      setFormError(BATCH_NO_STRATEGY_ERROR);
      return;
    }
    const fee = parseRequiredIntegerField(feeBps, "Fee basis points must be a nonnegative integer");
    if (!fee.ok || fee.value < 0) {
      setFormError("Fee basis points must be a nonnegative integer");
      return;
    }
    const request: BatchRunRequest = { feeBps: fee.value, members };
    if (slippageBps.trim() !== "") {
      const slippage = parseRequiredIntegerField(slippageBps, SLIPPAGE_ERROR);
      if (!slippage.ok || slippage.value < 0) {
        setFormError(SLIPPAGE_ERROR);
        return;
      }
      request.slippageBps = slippage.value;
    }
    const holdoutFromText = holdoutFrom.trim();
    const holdoutToText = holdoutTo.trim();
    if ((holdoutFromText === "") !== (holdoutToText === "")) {
      setFormError("holdout bounds must both be set");
      return;
    }
    if (holdoutFromText !== "") {
      const fromField = parseRequiredIntegerField(holdoutFromText, "Holdout from must be a finite safe integer");
      if (!fromField.ok) {
        setFormError(fromField.error);
        return;
      }
      const toField = parseRequiredIntegerField(holdoutToText, "Holdout to must be a finite safe integer");
      if (!toField.ok) {
        setFormError(toField.error);
        return;
      }
      request.holdoutFromMs = fromField.value;
      request.holdoutToMs = toField.value;
    }
    if (revisionId) {
      request.revisionId = revisionId;
    } else {
      request.packPath = packPath;
    }
    setFormError(null);
    setJobError(null);
    setCancelError(null);
    setMemberLabels(null);
    submitInFlight.current = true;
    setSubmitting(true);
    try {
      const summary = await submitBatch.call(client, request);
      followed.current = summary.id;
      setJobId(summary.id);
      setLoad({ status: "waiting", progress: null });
      void follow(summary.id);
    } catch (err) {
      setJobError({
        code: "submit_failed",
        message: `Could not submit the batch (${errorText(err)}) — check the workstation is running.`,
      });
    } finally {
      submitInFlight.current = false;
      setSubmitting(false);
    }
  };

  const handleCancel = async (): Promise<void> => {
    if (jobId === null) {
      return;
    }
    setCancelError(null);
    try {
      await client.cancelJob(jobId);
    } catch (err) {
      setCancelError(
        `Cancel batch failed: ${errorText(err)} — the batch may still be running; check its state before retrying`,
      );
    }
  };

  const removeWindow = useCallback((index: number) => {
    setMembers((previous) => previous.filter((_, at) => at !== index));
  }, []);
  // Editing the next window leaves a loaded result alone. A new read of the
  // batch, member labels that arrive later, or a new local year draws it again.
  const localYear = new Date(Date.now()).getFullYear();
  const resultTable = useMemo(
    () => (load?.status === "loaded" ? <BatchTable batch={load.batch} memberLabels={memberLabels} /> : null),
    [load, memberLabels, localYear],
  );
  const waiting = load?.status === "waiting";
  return (
    <section
      className="kbot-research__panel kbot-research__batch"
      data-testid="research-batch"
      aria-labelledby="kbot-research-batch-title"
    >
      <h2 className="kbot-research__panel-title" id="kbot-research-batch-title">
        {BATCH_TITLE}
      </h2>
      <p className="kbot-research__panel-note">{BATCH_NOTE}</p>
      <div className="kbot-research__batch-market">
        <label className="kbot-research__field" htmlFor="kbot-research-batch-venue">
          <span className="kbot-research__field-label">Venue</span>
          <select
            id="kbot-research-batch-venue"
            className="kbot-research__input"
            value={venue}
            onChange={(event: ChangeEvent<HTMLSelectElement>) => setVenue(event.target.value)}
          >
            <option value="">Choose a venue</option>
            {RESEARCH_BATCH_VENUES.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label className="kbot-research__field" htmlFor="kbot-research-batch-pair">
          <span className="kbot-research__field-label">Pair</span>
          <input
            id="kbot-research-batch-pair"
            className="kbot-research__input"
            type="text"
            value={pair}
            onChange={(event: ChangeEvent<HTMLInputElement>) => setPair(event.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
        </label>
        <label className="kbot-research__field" htmlFor="kbot-research-batch-timeframe">
          <span className="kbot-research__field-label">Timeframe</span>
          <input
            id="kbot-research-batch-timeframe"
            className="kbot-research__input"
            type="text"
            placeholder="1h"
            value={timeframe}
            onChange={(event: ChangeEvent<HTMLInputElement>) => setTimeframe(event.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
        </label>
      </div>
      {members.length === 0 ? (
        <p className="kbot-research__hint" data-testid="research-batch-empty">
          {BATCH_EMPTY_COPY}
        </p>
      ) : (
        <ol
          className="kbot-research__batch-draft"
          data-testid="research-batch-draft"
          aria-label="Windows in this batch"
        >
          {members.map((member, index) => (
            <BatchDraftWindow
              key={`${index}-${member.fromMs}-${member.toMs}`}
              member={member}
              index={index}
              localYear={localYear}
              onRemove={removeWindow}
            />
          ))}
        </ol>
      )}
      <div className="kbot-research__runbar kbot-research__batch-actions">
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-batch-add"
          onClick={handleAdd}
        >
          Add this window
        </button>
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-batch-run"
          aria-busy={submitting}
          disabled={submitting}
          onClick={() => {
            void handleRun();
          }}
        >
          {submitting
            ? BATCH_SUBMIT_BUSY_LABEL
            : `Run batch (${members.length} of ${RESEARCH_BATCH_MAX_MEMBERS} windows)`}
        </button>
        {jobId !== null && waiting ? (
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-batch-cancel"
            onClick={() => {
              void handleCancel();
            }}
          >
            Cancel batch
          </button>
        ) : null}
        {jobId !== null ? (
          <p className="kbot-research__job" data-testid="research-batch-job-id">
            <b>batch job</b> {jobId}
          </p>
        ) : null}
      </div>
      {formError !== null ? (
        <p className="kbot-research__error" role="alert" data-testid="research-batch-error">
          {formError}
        </p>
      ) : null}
      {cancelError !== null ? (
        <p className="kbot-research__error" role="alert" data-testid="research-batch-cancel-error">
          {cancelError}
        </p>
      ) : null}
      {jobError !== null ? (
        <p className="kbot-research__error" role="alert" data-testid="research-batch-job-error">
          {summarizeResearchJobError(jobError).label}: {jobError.message}
        </p>
      ) : null}
      {load?.status === "waiting" || load?.status === "loading" ? (
        <p className="kbot-research__status" data-testid="research-batch-status" aria-live="polite">
          <span className="kbot-research__status-dot" aria-hidden="true" />
          {load.status === "waiting" ? describeBatchProgress(load.progress) : BATCH_LOADING_LABEL}
        </p>
      ) : null}
      {load?.status === "unavailable" ? (
        <p className="kbot-research__status" data-testid="research-batch-unavailable">
          This batch has no recorded members.
        </p>
      ) : null}
      {load?.status === "failed" ? (
        <>
          <p className="kbot-research__error" role="alert" data-testid="research-batch-read-error">
            Reading the batch failed ({load.message}) — use Load batch to retry
          </p>
          {jobId !== null ? (
            <button
              type="button"
              className="kbot-research__action"
              data-testid="research-batch-load"
              onClick={() => {
                void readBatch(jobId);
              }}
            >
              Load batch
            </button>
          ) : null}
        </>
      ) : null}
      {resultTable}
    </section>
  );
}
// ---------------------------------------------------------------------------
// Parameter and cost sweep (F24)
// ---------------------------------------------------------------------------

const SWEEP_TITLE = "Parameter and cost sweep";
const SWEEP_SUMMARY = "Backtest · simulated · every trial on record";
const SWEEP_NOTE =
  "Runs every value the strategy's pack declares under parameters, at each cost scenario: " +
  `at most ${RESEARCH_SWEEP_MAX_TRIALS} trials and 15 minutes. The dataset, window, ` +
  "market and holdout come from the setup. The best trial is picked on the setup's window only; " +
  "a locked holdout is then scored once, for that trial, and recorded as a reveal. " +
  "With more than one research worker, trials can run in separate processes. A completed sweep's results are the same, " +
  "unless its dataset or holdout lock changes while it runs. A holdout declared in the setup makes every trial run " +
  "one at a time.";
const SWEEP_BASIS = "Backtest, simulated: never market performance.";
const SWEEP_SEARCH_NOTE =
  "Runs only a budget of the declared variants, chosen one at a time from the development results " +
  "so far. It adapts to those results, so its best trial is optimistic and is not shown to be a better " +
  "strategy. No holdout is scored and no reveal is recorded.";
const SWEEP_SEARCH_LIMITS_NOTE =
  "Runs up to the variant budget of the values the strategy's pack declares under parameters, each at " +
  `every cost scenario, one trial at a time: at most ${RESEARCH_SWEEP_MAX_TRIALS} trials and 15 minutes. ` +
  "The dataset, window, market and holdout come from the setup. Declared holdout bounds are locked " +
  "once a trial succeeds, but the search never scores a holdout.";
const SWEEP_BUDGET_NOTE =
  `From 1 to ${RESEARCH_SWEEP_MAX_TRIALS} variants. A grid with fewer variants runs each of them once.`;
const SWEEP_BUDGET_ERROR = `Choose a variant budget from 1 to ${RESEARCH_SWEEP_MAX_TRIALS}.`;
const SWEEP_SEARCH_RESULT_NOTE =
  "Each proposal is the untried variant with the highest estimate plus 1.5 times its uncertainty, from " +
  "the development scores under the first cost scenario so far. Scores are rescaled at each proposal, so " +
  "figures cannot be compared between proposals. Variants the search did not propose never ran, and one " +
  "of them could score better. The search scored no holdout.";
// Shown beside a search's best, outside the proposals' disclosure.
const SWEEP_SEARCH_CAVEAT =
  "Each best here was picked from the same development results that steered the search, so it is optimistic.";
const SWEEP_COSTS_NOTE =
  "Without cost scenarios the sweep runs at the setup's fee and slippage. The best trial is picked " +
  "under the first scenario; the others show which parameters win under them.";
const SWEEP_NO_STRATEGY_ERROR = "Enter a pack path above, or open a saved revision, to run a sweep.";
const SWEEP_NO_DATASET_ERROR = "Enter a dataset path above to run a sweep.";
const SWEEP_SUBMIT_BUSY_LABEL = "Submitting sweep…";
const SWEEP_LOADING_LABEL = "Loading sweep…";
const SWEEP_POLL_MS = 250;
/** Reads of the sweep job that may fail in a row (about ten seconds) before the panel stops following it. */
const SWEEP_UNREADABLE_LIMIT = 40;
const SWEEP_LABEL_WORDS: Readonly<Record<string, string>> = { simulated: "Simulated" };
const SWEEP_STATE_WORDS: Readonly<Record<string, string>> = {
  queued: "Sweep queued",
  running: "Sweep running",
  cancelling: "Sweep cancelling",
  succeeded: "Sweep finished",
  failed: "Sweep failed",
  cancelled: "Sweep cancelled",
  interrupted: "Sweep stopped by a restart",
};
const SWEEP_TRIAL_STATE_WORDS: Readonly<Record<string, string>> = {
  succeeded: "Scored",
  failed: "Failed",
  cancelled: "Cancelled",
  not_run: "Not run",
};
const SWEEP_SCENARIO_BPS_ERROR = `Scenario fee and slippage must be whole basis points from 0 to ${RESEARCH_SWEEP_MAX_SCENARIO_BPS}.`;

function sweepMetric(key: string): (typeof RESEARCH_SWEEP_SELECTION_METRICS)[number] | undefined {
  return RESEARCH_SWEEP_SELECTION_METRICS.find((metric) => metric.key === key);
}

/** A selection metric's value on screen, rounded through the shared format helpers; its exact value is the title. */
function sweepMetricText(metricKey: string, value: number | null): { text: string; title: string | undefined } {
  if (value === null) {
    return { text: "unavailable", title: undefined };
  }
  const percent = sweepMetric(metricKey)?.percent ?? false;
  const shown = percent ? formatPercent(value) : roundHalfEven(String(value), 2);
  return { text: shown ?? "unavailable", title: String(value) };
}

function sweepParametersText(parameters: Record<string, number>): string {
  const entries = Object.entries(parameters);
  return entries.length === 0 ? "the pack as written" : entries.map(([path, value]) => `${path} ${value}`).join(", ");
}

function sweepCostsText(fee: number | null, slippage: number | null): string {
  const feeText = fee === null ? "the default fee" : `fee ${fee} bps`;
  const slippageText = slippage === null ? "the default slippage" : `slippage ${slippage} bps`;
  return `${feeText}, ${slippageText}`;
}

function sweepScenarioText(scenario: ResearchSweepScenario): string {
  return `Scenario ${scenario.index + 1} (${sweepCostsText(scenario.fee_bps, scenario.slippage_bps)})`;
}

/** A trial's result in plain words; its code stays under Details (`SweepCodeDetails`). */
function sweepTrialResult(trial: ResearchSweepTrial): string {
  const state = SWEEP_TRIAL_STATE_WORDS[trial.state] ?? trial.state;
  if (trial.state === "succeeded" || trial.state === "not_run") {
    return state;
  }
  return `${state}: ${trial.message ?? "This trial did not score."}`;
}

/** The engine's code for a result, one click away under Details, never in the words themselves. */
function SweepCodeDetails({ code, testId }: { code: string | null; testId: string }): JSX.Element | null {
  if (code === null) {
    return null;
  }
  return (
    <details className="kbot-research__sweep-code" data-testid={testId}>
      <summary>Details</summary>
      <span>
        Code <code>{code}</code>
      </span>
    </details>
  );
}

function describeSweepProgress(progress: { done: number; total: number; unit: string } | null): string {
  if (progress === null || progress.unit !== "trial") {
    return "Waiting for the sweep…";
  }
  return `Running the sweep: ${progress.done} of ${progress.total} trials done…`;
}

/** Why a neighbour has no trial: none is declared there, or (in a Bayesian search) none was proposed. */
function sweepMissingStepText(
  sweep: ResearchSweep,
  neighbour: ResearchSweep["neighbours"][number],
  side: "lower" | "higher",
): string {
  const values = sweep.parameters.find((entry) => entry.path === neighbour.path)?.values ?? [];
  const at = values.indexOf(neighbour.best_value);
  const declared = at !== -1 && (side === "lower" ? at > 0 : at < values.length - 1);
  return sweep.optimizer && declared ? "not proposed by the search" : "none declared";
}

function SweepSearchRecord({ search }: { search: NonNullable<ResearchSweep["optimizer"]> }): JSX.Element {
  const planned = Math.min(search.budget, search.candidates);
  return (
    <details className="kbot-research__disclosure" data-testid="research-sweep-search">
      <summary>
        {`Bayesian search: ${search.proposals.length} of ${planned} variants proposed (budget ${search.budget}, ${search.candidates} declared)`}
      </summary>
      <p className="kbot-research__panel-note" data-testid="research-sweep-search-note">
        {SWEEP_SEARCH_RESULT_NOTE}
      </p>
      <ol className="kbot-research__sweep-list" data-testid="research-sweep-proposals">
        {search.proposals.map((step, index) => (
          <li key={step.trial_id} data-testid={`research-sweep-proposal-${step.trial_id}`}>
            {`Proposal ${index + 1}, trial ${step.trial_id}: from ${step.prior_scores} earlier development ` +
              `score${step.prior_scores === 1 ? "" : "s"}, estimate ${step.mean}, uncertainty ${step.spread}, ` +
              `upper bound ${step.upper_bound}.`}
          </li>
        ))}
      </ol>
    </details>
  );
}

function SweepRefText({
  metricKey,
  reference,
  testId,
}: {
  metricKey: string;
  reference: ResearchSweepRef;
  testId: string;
}): JSX.Element {
  const metric = sweepMetricText(metricKey, reference.metric_value);
  return (
    <span data-testid={testId}>
      {`${reference.trial_id} · ${sweepParametersText(reference.parameters)} · `}
      <span title={metric.title} data-testid={`${testId}-value`}>
        {metric.text}
      </span>
    </span>
  );
}

/** The sweep's result: labels, the best beside the trial count, the holdout, the neighbours, the best per scenario and every trial. */
function SweepResult({ sweep }: { sweep: ResearchSweep }): JSX.Element {
  const labels = sweep.labels
    .map((label) => SWEEP_LABEL_WORDS[label])
    .filter((label): label is string => label !== undefined);
  const metric = sweepMetric(sweep.selection.metric);
  const metricLabel = metric?.label ?? sweep.selection.metric;
  const direction = sweep.selection.direction === "lower" ? "lower is better" : "higher is better";
  const ran = sweep.trials.filter((trial) => trial.state !== "not_run").length;
  const state = SWEEP_STATE_WORDS[sweep.state] ?? `Sweep ${sweep.state}`;
  const holdout = sweep.holdout;
  const holdoutMetric = holdout === null ? null : sweepMetricText(sweep.selection.metric, holdout.metric_value);
  return (
    <div className="kbot-research__sweep-result" data-testid="research-sweep-result">
      <ul className="kbot-research__batch-labels" aria-label="Result labels">
        {labels.map((label) => (
          <li key={label} className="kbot-research__batch-label" data-testid="research-sweep-label">
            {label}
          </li>
        ))}
        <li className="kbot-research__batch-label" data-testid="research-sweep-basis">
          {sweep.basis === "backtest" ? "Backtest" : sweep.basis}
        </li>
      </ul>
      <p className="kbot-research__result-honesty" data-testid="research-sweep-honesty">
        {RESULT_HONESTY_COPY}
      </p>
      <ScoredModels values={sweep.fill_models} />
      <p className="kbot-research__status" data-testid="research-sweep-summary">
        {`${state}: ${ran} of ${sweep.trial_count} trials on record.`}
      </p>
      {sweep.optimizer ? <SweepSearchRecord search={sweep.optimizer} /> : null}
      {sweep.note !== null ? (
        <p className="kbot-research__sweep-note" data-testid="research-sweep-note">
          {sweep.note}
        </p>
      ) : null}
      <p className="kbot-research__sweep-best" data-testid="research-sweep-best-line">
        <span className="kbot-research__sweep-count" data-testid="research-sweep-trial-count">
          {`${sweep.trial_count} trials`}
        </span>
        <span aria-hidden="true"> · </span>
        {sweep.best !== null ? (
          <span>
            {"Best: "}
            <SweepRefText metricKey={sweep.selection.metric} reference={sweep.best} testId="research-sweep-best" />
          </span>
        ) : (
          <span data-testid="research-sweep-best">
            {sweep.complete
              ? `No trial has a ${metricLabel} to rank, so none is best.`
              : "No best trial: the sweep did not run every trial."}
          </span>
        )}
      </p>
      {sweep.optimizer && (sweep.best !== null || sweep.best_by_cost_scenario.some((row) => row.best !== null)) ? (
        <p className="kbot-research__sweep-note" data-testid="research-sweep-search-caveat">
          {SWEEP_SEARCH_CAVEAT}
        </p>
      ) : null}
      <p className="kbot-research__panel-note" data-testid="research-sweep-selection">
        {`Picked by ${metricLabel} (${direction}) under scenario ${sweep.selection.cost_scenario + 1}, on the setup's window only. A tie goes to the earliest trial.`}
        {sweep.optimizer ? " Only the variants the search proposed were ranked." : ""}
      </p>
      {holdout !== null ? (
        <div className="kbot-research__sweep-holdout" data-testid="research-sweep-holdout">
          {holdout.status === "scored" && holdoutMetric !== null ? (
            <>
              {`Holdout scored once, for ${holdout.trial_id ?? "the best trial"}: ${metricLabel} `}
              <span title={holdoutMetric.title} data-testid="research-sweep-holdout-value">
                {holdoutMetric.text}
              </span>
              {holdout.label !== null ? (
                <span className="kbot-research__batch-member-run-label" data-testid="research-sweep-holdout-label">
                  {holdout.label}
                </span>
              ) : null}
            </>
          ) : (
            <>
              <span data-testid="research-sweep-holdout-words">
                {holdout.message ?? "The holdout was not scored."}
              </span>
              <SweepCodeDetails code={holdout.code} testId="research-sweep-holdout-details" />
            </>
          )}
        </div>
      ) : null}
      {sweep.neighbours.length > 0 ? (
        <div className="kbot-research__sweep-group" role="group" aria-labelledby="kbot-research-sweep-neighbours-title">
          <p className="kbot-research__sweep-heading" id="kbot-research-sweep-neighbours-title">
            One declared step from the best
          </p>
          <ul className="kbot-research__sweep-list" data-testid="research-sweep-neighbours">
            {sweep.neighbours.map((neighbour) => (
              <li key={neighbour.path} data-testid={`research-sweep-neighbour-${neighbour.path}`}>
                <span className="kbot-research__sweep-path">{`${neighbour.path} (best ${neighbour.best_value})`}</span>
                {(["lower", "higher"] as const).map((side) => {
                  const step = neighbour[side];
                  const testId = `research-sweep-neighbour-${neighbour.path}-${side}`;
                  return (
                    <span key={side} className="kbot-research__sweep-step">
                      {`${side === "lower" ? "One step lower" : "One step higher"}: `}
                      {step === null ? (
                        <span data-testid={testId}>{sweepMissingStepText(sweep, neighbour, side)}</span>
                      ) : (
                        <SweepRefText metricKey={sweep.selection.metric} reference={step} testId={testId} />
                      )}
                    </span>
                  );
                })}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {sweep.best_by_cost_scenario.length > 0 ? (
        <div className="kbot-research__sweep-group" role="group" aria-labelledby="kbot-research-sweep-cost-title">
          <p className="kbot-research__sweep-heading" id="kbot-research-sweep-cost-title">
            Best under each cost scenario
          </p>
          <ul className="kbot-research__sweep-list" data-testid="research-sweep-cost-best">
            {sweep.best_by_cost_scenario.map((row) => (
              <li key={row.index} data-testid={`research-sweep-cost-best-${row.index}`}>
                <span className="kbot-research__sweep-path">{sweepScenarioText(row)}</span>
                {row.best === null ? (
                  <span data-testid={`research-sweep-cost-best-${row.index}-trial`}>no trial to rank</span>
                ) : (
                  <SweepRefText
                    metricKey={sweep.selection.metric}
                    reference={row.best}
                    testId={`research-sweep-cost-best-${row.index}-trial`}
                  />
                )}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="kbot-research__per-year-scroll kbot-research__batch-scroll">
        <table
          role="table"
          className="kbot-research__per-year-table kbot-research__batch-table kbot-research__sweep-table"
          data-testid="research-sweep-trials"
          aria-label="Sweep trials"
        >
          <thead role="rowgroup">
            <tr role="row">
              <th scope="col" role="columnheader">Trial</th>
              <th scope="col" role="columnheader">Parameters</th>
              <th scope="col" role="columnheader">Costs</th>
              <th scope="col" role="columnheader">Result</th>
              <th scope="col" role="columnheader">{metricLabel}</th>
              <th scope="col" role="columnheader">Run id</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            {sweep.trials.map((trial) => {
              const id = `research-sweep-trial-${trial.trial_id}`;
              const value = sweepMetricText(sweep.selection.metric, trial.metric_value);
              return (
                <tr
                  role="row"
                  key={trial.trial_id}
                  data-testid={id}
                  className={`kbot-research__batch-row kbot-research__sweep-row--${trial.state}`}
                >
                  <th scope="row" role="rowheader" data-testid={`${id}-id`}>
                    <span className="kbot-research__batch-member-market">{trial.trial_id}</span>
                    {trial.label !== null ? (
                      <span className="kbot-research__batch-member-run-label" data-testid={`${id}-label`}>
                        {trial.label}
                      </span>
                    ) : null}
                  </th>
                  <td
                    role="cell"
                    data-testid={`${id}-parameters`}
                    data-label="Parameters"
                    className="kbot-research__batch-wrap"
                  >
                    {sweepParametersText(trial.parameters)}
                  </td>
                  <td role="cell" data-testid={`${id}-costs`} data-label="Costs" className="kbot-research__batch-wrap">
                    {sweepCostsText(trial.fee_bps, trial.slippage_bps)}
                  </td>
                  <td
                    role="cell"
                    data-testid={`${id}-result`}
                    data-label="Result"
                    className="kbot-research__batch-wrap kbot-research__batch-result-cell"
                  >
                    <span data-testid={`${id}-result-words`}>{sweepTrialResult(trial)}</span>
                    {trial.state === "failed" || trial.state === "cancelled" ? (
                      <SweepCodeDetails code={trial.code} testId={`${id}-details`} />
                    ) : null}
                  </td>
                  <td
                    role="cell"
                    data-testid={`${id}-metric`}
                    data-label={metricLabel}
                    title={value.title}
                    className={value.text === "unavailable" ? "kbot-research__per-year-value--unavailable" : undefined}
                  >
                    {value.text}
                  </td>
                  <td
                    role="cell"
                    data-testid={`${id}-run-id`}
                    data-label="Run id"
                    className="kbot-research__batch-run-id"
                  >
                    {trial.run_id ?? "unavailable"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type JobProgress = { done: number; total: number; unit: string };

/**
 * Follow a sweep or walk-forward job until it ends: `onWaiting` with its
 * progress while it runs, `onEnded` once it reaches a terminal state, and
 * `onUnreadable` after `SWEEP_UNREADABLE_LIMIT` failed reads in a row. It
 * stops as soon as `isFollowed` reads false (a newer job, or unmount).
 */
async function followMultiRunJob(
  client: ResearchClient,
  id: string,
  handlers: {
    isFollowed: () => boolean;
    onWaiting: (progress: JobProgress | null) => void;
    onEnded: (snap: NonNullable<Awaited<ReturnType<ResearchClient["getJob"]>>>) => Promise<void>;
    onUnreadable: () => void;
  },
): Promise<void> {
  let unreadable = 0;
  for (;;) {
    if (!handlers.isFollowed()) {
      return;
    }
    let snap: Awaited<ReturnType<ResearchClient["getJob"]>> = null;
    try {
      snap = await client.getJob(id);
    } catch {
      snap = null;
    }
    if (!handlers.isFollowed()) {
      return;
    }
    if (snap !== null && BATCH_TERMINAL_STATES.has(snap.state)) {
      await handlers.onEnded(snap);
      return;
    }
    if (snap === null) {
      unreadable += 1;
      if (unreadable >= SWEEP_UNREADABLE_LIMIT) {
        handlers.onUnreadable();
        return;
      }
    } else {
      unreadable = 0;
      handlers.onWaiting(snap.progress ?? null);
    }
    await new Promise((resolve) => setTimeout(resolve, SWEEP_POLL_MS));
  }
}

type SweepLoad =
  | { status: "waiting"; progress: { done: number; total: number; unit: string } | null }
  | { status: "loading" }
  | { status: "loaded"; sweep: ResearchSweep }
  | { status: "unavailable" }
  | { status: "failed"; message: string };

type SweepPanelProps = {
  client: ResearchClient;
  revisionId: string | null;
  packPath: string;
  datasetPath: string;
  fromMs: string;
  toMs: string;
  feeBps: string;
  slippageBps: string;
  holdoutFrom: string;
  holdoutTo: string;
  market: PackMarket | undefined;
};

type OptionalInteger = { ok: true; value: number | undefined } | { ok: false; error: string };

/** A blank field is unset; anything else must be a safe integer. */
function parseOptionalIntegerField(raw: string, errorText: string): OptionalInteger {
  if (raw.trim() === "") {
    return { ok: true, value: undefined };
  }
  const parsed = parseRequiredIntegerField(raw, errorText);
  return parsed.ok ? { ok: true, value: parsed.value } : parsed;
}

/**
 * Parameter and cost sweep (F24, KRELL-SIGNAL-20261010), behind Advanced. One
 * research.sweep job runs every variant of the pack's declared parameters at
 * each cost scenario, records every trial in the planned order, picks the
 * best by the chosen receipt metric on the setup's window only, and scores a
 * locked holdout once for it. Every figure is a simulated backtest.
 */
function SweepPanel({
  client,
  revisionId,
  packPath,
  datasetPath,
  fromMs,
  toMs,
  feeBps,
  slippageBps,
  holdoutFrom,
  holdoutTo,
  market,
}: SweepPanelProps): JSX.Element {
  const [metric, setMetric] = useState(RESEARCH_SWEEP_SELECTION_METRICS[0].key);
  const [bayesian, setBayesian] = useState(false);
  const [budget, setBudget] = useState("8");
  const [scenarioFee, setScenarioFee] = useState("");
  const [scenarioSlippage, setScenarioSlippage] = useState("");
  const [scenarios, setScenarios] = useState<SweepCostScenario[]>([]);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const submitInFlight = useRef(false);
  const [jobId, setJobId] = useState<string | null>(null);
  // The sweep job the panel follows; a newer sweep or unmount stops the old poll.
  const followed = useRef<string | null>(null);
  const [load, setLoad] = useState<SweepLoad | null>(null);
  const [jobError, setJobError] = useState<{ code: string; message: string } | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);

  useEffect(
    () => () => {
      followed.current = null;
    },
    [],
  );

  const handleAddScenario = (): void => {
    if (scenarios.length >= RESEARCH_SWEEP_MAX_COST_SCENARIOS) {
      setFormError(`A sweep takes at most ${RESEARCH_SWEEP_MAX_COST_SCENARIOS} cost scenarios.`);
      return;
    }
    const fee = parseRequiredIntegerField(scenarioFee, SWEEP_SCENARIO_BPS_ERROR);
    const slippage = parseRequiredIntegerField(scenarioSlippage, SWEEP_SCENARIO_BPS_ERROR);
    if (
      !fee.ok ||
      !slippage.ok ||
      fee.value < 0 ||
      slippage.value < 0 ||
      fee.value > RESEARCH_SWEEP_MAX_SCENARIO_BPS ||
      slippage.value > RESEARCH_SWEEP_MAX_SCENARIO_BPS
    ) {
      setFormError(SWEEP_SCENARIO_BPS_ERROR);
      return;
    }
    if (scenarios.some((s) => s.feeBps === fee.value && s.slippageBps === slippage.value)) {
      setFormError("This cost scenario is already in the list.");
      return;
    }
    setFormError(null);
    setScenarios((previous) => [...previous, { feeBps: fee.value, slippageBps: slippage.value }]);
  };

  const readSweep = async (id: string): Promise<void> => {
    const getSweep = client.getSweep;
    if (getSweep === undefined) {
      return;
    }
    setLoad({ status: "loading" });
    try {
      const sweep = await getSweep.call(client, id);
      if (followed.current === id) {
        setLoad(sweep === null ? { status: "unavailable" } : { status: "loaded", sweep });
      }
    } catch (err) {
      if (followed.current === id) {
        setLoad({ status: "failed", message: errorText(err) });
      }
    }
  };

  const follow = (id: string): Promise<void> =>
    followMultiRunJob(client, id, {
      isFollowed: () => followed.current === id,
      // Still running: keep following it, with Cancel sweep on offer.
      onWaiting: (progress) => setLoad({ status: "waiting", progress }),
      onEnded: async (snap) => {
        if (snap.state === "failed") {
          setJobError(snap.error ?? { code: "job_failed", message: "job failed" });
        }
        // Trials already done stay recorded, whatever state the sweep ended in.
        await readSweep(id);
      },
      onUnreadable: () => setLoad({ status: "failed", message: "the sweep job could not be read" }),
    });

  const handleRun = async (): Promise<void> => {
    const submitSweep = client.submitSweep;
    if (submitInFlight.current || submitSweep === undefined) {
      return;
    }
    if (!revisionId && packPath.trim() === "") {
      setFormError(SWEEP_NO_STRATEGY_ERROR);
      return;
    }
    if (datasetPath.trim() === "") {
      setFormError(SWEEP_NO_DATASET_ERROR);
      return;
    }
    const request: SweepRunRequest = { selectionMetric: metric, datasetPath };
    if (bayesian) {
      const variants = budget.trim();
      if (!/^[1-9][0-9]?$/.test(variants) || Number(variants) > RESEARCH_SWEEP_MAX_TRIALS) {
        setFormError(SWEEP_BUDGET_ERROR);
        return;
      }
      request.optimizer = { model: "gp_ucb_v1", budget: Number(variants) };
    }
    const fields: Array<[OptionalInteger, (value: number | undefined) => void]> = [
      [parseOptionalIntegerField(fromMs, "From must be an integer timestamp"), (v) => (request.fromMs = v)],
      [parseOptionalIntegerField(toMs, "To must be an integer timestamp"), (v) => (request.toMs = v)],
    ];
    if (scenarios.length > 0) {
      request.costScenarios = scenarios;
    } else {
      fields.push(
        [
          parseOptionalIntegerField(feeBps, "Fee basis points must be a nonnegative integer"),
          (v) => (request.feeBps = v),
        ],
        [parseOptionalIntegerField(slippageBps, SLIPPAGE_ERROR), (v) => (request.slippageBps = v)],
      );
    }
    const holdoutFromText = holdoutFrom.trim();
    const holdoutToText = holdoutTo.trim();
    if ((holdoutFromText === "") !== (holdoutToText === "")) {
      setFormError("holdout bounds must both be set");
      return;
    }
    fields.push(
      [
        parseOptionalIntegerField(holdoutFromText, "Holdout from must be a finite safe integer"),
        (v) => (request.holdoutFromMs = v),
      ],
      [
        parseOptionalIntegerField(holdoutToText, "Holdout to must be a finite safe integer"),
        (v) => (request.holdoutToMs = v),
      ],
    );
    for (const [field, assign] of fields) {
      if (!field.ok) {
        setFormError(field.error);
        return;
      }
      assign(field.value);
    }
    if (revisionId) {
      request.revisionId = revisionId;
    } else {
      request.packPath = packPath;
    }
    if (market !== undefined) {
      request.venue = market.venue;
      request.pair = market.pair;
    }
    setFormError(null);
    setJobError(null);
    setCancelError(null);
    submitInFlight.current = true;
    setSubmitting(true);
    try {
      const summary = await submitSweep.call(client, request);
      followed.current = summary.id;
      setJobId(summary.id);
      setLoad({ status: "waiting", progress: null });
      void follow(summary.id);
    } catch (err) {
      setJobError(
        err instanceof SweepRefused
          ? { code: err.code, message: err.message }
          : {
              code: "submit_failed",
              message: `Could not submit the sweep (${errorText(err)}) — check the workstation is running.`,
            },
      );
    } finally {
      submitInFlight.current = false;
      setSubmitting(false);
    }
  };

  const handleCancel = async (): Promise<void> => {
    if (jobId === null) {
      return;
    }
    setCancelError(null);
    try {
      await client.cancelJob(jobId);
    } catch (err) {
      setCancelError(
        `Cancel sweep failed: ${errorText(err)} — the sweep may still be running; check its state before retrying`,
      );
    }
  };

  const waiting = load?.status === "waiting";
  return (
    <section className="kbot-research__panel kbot-research__sweep" data-testid="research-sweep">
      <DisclosureSection
        bare
        title={SWEEP_TITLE}
        summary={SWEEP_SUMMARY}
        badge="Advanced"
        badgeTone="advanced"
        forceOpen={load !== null || jobError !== null || formError !== null}
        data-testid="research-sweep-disclosure"
      >
        <p className="kbot-research__panel-note">{bayesian ? SWEEP_SEARCH_LIMITS_NOTE : SWEEP_NOTE}</p>
        <label className="kbot-research__confirm" htmlFor="kbot-research-sweep-search">
          <input
            id="kbot-research-sweep-search"
            type="checkbox"
            data-testid="research-sweep-search-toggle"
            aria-describedby="kbot-research-sweep-search-note"
            checked={bayesian}
            onChange={(event: ChangeEvent<HTMLInputElement>) => setBayesian(event.target.checked)}
          />
          <span className="kbot-research__confirm-copy">
            <span className="kbot-research__confirm-title">Bayesian search</span>
            <span
              className="kbot-research__hint"
              id="kbot-research-sweep-search-note"
              data-testid="research-sweep-search-toggle-note"
            >
              {SWEEP_SEARCH_NOTE}
            </span>
          </span>
        </label>
        {bayesian ? (
          <>
            <label className="kbot-research__field" htmlFor="kbot-research-sweep-budget">
              <span className="kbot-research__field-label">Variant budget</span>
              <input
                id="kbot-research-sweep-budget"
                className="kbot-research__input"
                type="text"
                inputMode="numeric"
                aria-describedby="kbot-research-sweep-budget-note"
                value={budget}
                onChange={(event: ChangeEvent<HTMLInputElement>) => setBudget(event.target.value)}
                autoComplete="off"
              />
            </label>
            <p className="kbot-research__hint" id="kbot-research-sweep-budget-note">
              {SWEEP_BUDGET_NOTE}
            </p>
          </>
        ) : null}
        <p className="kbot-research__panel-note" data-testid="research-sweep-basis-note">
          {SWEEP_BASIS}
        </p>
        <label className="kbot-research__field" htmlFor="kbot-research-sweep-metric">
          <span className="kbot-research__field-label">Pick the best by</span>
          <select
            id="kbot-research-sweep-metric"
            className="kbot-research__input"
            value={metric}
            onChange={(event: ChangeEvent<HTMLSelectElement>) => setMetric(event.target.value)}
          >
            {RESEARCH_SWEEP_SELECTION_METRICS.map((option) => (
              <option key={option.key} value={option.key}>
                {`${option.label} (${option.direction} is better)`}
              </option>
            ))}
          </select>
        </label>
        <p className="kbot-research__panel-note">{SWEEP_COSTS_NOTE}</p>
        <div className="kbot-research__sweep-scenario">
          <label className="kbot-research__field" htmlFor="kbot-research-sweep-fee">
            <span className="kbot-research__field-label">Scenario fee (bps)</span>
            <input
              id="kbot-research-sweep-fee"
              className="kbot-research__input"
              type="text"
              inputMode="numeric"
              value={scenarioFee}
              onChange={(event: ChangeEvent<HTMLInputElement>) => setScenarioFee(event.target.value)}
              autoComplete="off"
            />
          </label>
          <label className="kbot-research__field" htmlFor="kbot-research-sweep-slippage">
            <span className="kbot-research__field-label">Scenario slippage (bps)</span>
            <input
              id="kbot-research-sweep-slippage"
              className="kbot-research__input"
              type="text"
              inputMode="numeric"
              value={scenarioSlippage}
              onChange={(event: ChangeEvent<HTMLInputElement>) => setScenarioSlippage(event.target.value)}
              autoComplete="off"
            />
          </label>
        </div>
        {scenarios.length > 0 ? (
          <ol className="kbot-research__batch-draft" data-testid="research-sweep-scenarios" aria-label="Cost scenarios">
            {scenarios.map((scenario, index) => (
              <li
                key={`${scenario.feeBps}-${scenario.slippageBps}`}
                className="kbot-research__batch-draft-item"
                data-testid={`research-sweep-scenario-${index}`}
              >
                <span className="kbot-research__batch-draft-text">
                  {`Scenario ${index + 1}: ${sweepCostsText(scenario.feeBps, scenario.slippageBps)}`}
                </span>
                <button
                  type="button"
                  className="kbot-research__action"
                  aria-label={`Remove cost scenario ${index + 1}`}
                  onClick={() => setScenarios((previous) => previous.filter((_, at) => at !== index))}
                >
                  Remove
                </button>
              </li>
            ))}
          </ol>
        ) : null}
        <div className="kbot-research__runbar kbot-research__batch-actions">
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-sweep-add-scenario"
            onClick={handleAddScenario}
          >
            Add cost scenario
          </button>
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-sweep-run"
            aria-busy={submitting}
            disabled={submitting}
            onClick={() => {
              void handleRun();
            }}
          >
            {submitting ? SWEEP_SUBMIT_BUSY_LABEL : "Run sweep"}
          </button>
          {jobId !== null && waiting ? (
            <button
              type="button"
              className="kbot-research__action"
              data-testid="research-sweep-cancel"
              onClick={() => {
                void handleCancel();
              }}
            >
              Cancel sweep
            </button>
          ) : null}
          {jobId !== null ? (
            <p className="kbot-research__job" data-testid="research-sweep-job-id">
              <b>sweep job</b> {jobId}
            </p>
          ) : null}
        </div>
        {formError !== null ? (
          <p className="kbot-research__error" role="alert" data-testid="research-sweep-error">
            {formError}
          </p>
        ) : null}
        {cancelError !== null ? (
          <p className="kbot-research__error" role="alert" data-testid="research-sweep-cancel-error">
            {cancelError}
          </p>
        ) : null}
        {jobError !== null ? (
          <p className="kbot-research__error" role="alert" data-testid="research-sweep-job-error">
            {summarizeResearchJobError(jobError).label}: {jobError.message}
          </p>
        ) : null}
        {load?.status === "waiting" || load?.status === "loading" ? (
          <p className="kbot-research__status" data-testid="research-sweep-status" aria-live="polite">
            <span className="kbot-research__status-dot" aria-hidden="true" />
            {load.status === "waiting" ? describeSweepProgress(load.progress) : SWEEP_LOADING_LABEL}
          </p>
        ) : null}
        {load?.status === "unavailable" ? (
          <p className="kbot-research__status" data-testid="research-sweep-unavailable">
            This sweep has no recorded trials.
          </p>
        ) : null}
        {load?.status === "failed" ? (
          <>
            <p className="kbot-research__error" role="alert" data-testid="research-sweep-read-error">
              Reading the sweep failed ({load.message}) — use Load sweep to retry
            </p>
            {jobId !== null ? (
              <button
                type="button"
                className="kbot-research__action"
                data-testid="research-sweep-load"
                onClick={() => {
                  void readSweep(jobId);
                }}
              >
                Load sweep
              </button>
            ) : null}
          </>
        ) : null}
        {load?.status === "loaded" ? <SweepResult sweep={load.sweep} /> : null}
      </DisclosureSection>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Walk-forward evaluation (M29.10)
// ---------------------------------------------------------------------------

const WALK_FORWARD_TITLE = "Walk-forward";
const WALK_FORWARD_SUMMARY = "Backtest · simulated · folds roll forward";
// The panel's note names only the limits that apply: the default ones, or the expanded profile's once it is ticked.
const walkForwardNote = (folds: number, trials: number): string =>
  "Splits the setup's window into folds. Each fold runs every value the pack declares on its in-sample bars, " +
  "picks the best, then scores that pick once on the out-of-sample bars right after them. " +
  `At most ${folds} folds, ${trials} trials a fold and 15 minutes in all. ` +
  "The dataset, window, market, costs and holdout come from the setup. No fold may touch a locked holdout.";
const WALK_FORWARD_NOTE = walkForwardNote(RESEARCH_WALK_FORWARD_MAX_FOLDS, RESEARCH_SWEEP_MAX_TRIALS);
const WALK_FORWARD_EXPANDED_LIMITS_NOTE = walkForwardNote(
  RESEARCH_WALK_FORWARD_EXPANDED_MAX_FOLDS,
  RESEARCH_WALK_FORWARD_EXPANDED_MAX_TRIALS,
);
const WALK_FORWARD_BASIS = "Backtest, simulated: never market performance, and never a holdout confirmation.";
const WALK_FORWARD_EXPANDED_NOTE =
  `Allows up to ${RESEARCH_WALK_FORWARD_EXPANDED_MAX_FOLDS} folds and ${RESEARCH_WALK_FORWARD_EXPANDED_MAX_TRIALS} ` +
  "trials a fold. It takes much longer, and it still stops at 15 minutes. " +
  "More trials raise the chance that the best one won by luck.";
const WALK_FORWARD_PAIRS_NOTE =
  "Leave blank to use the setup's costs. Each pair runs every variant, so 64 variants and 4 pairs make 256 trials. " +
  "The first pair picks each fold's choice.";
// Trial workers (ADR 0711): a completed study's results never depend on them, so the note says when they apply and nothing more.
const WALK_FORWARD_WORKERS_NOTE =
  "With more than one research worker, trials can run in separate processes. A completed study's results are the same. " +
  "A holdout declared in the setup makes every trial run one at a time.";
const WALK_FORWARD_PAIRS_ERROR =
  `Enter up to ${RESEARCH_SWEEP_MAX_COST_SCENARIOS} different fee/slippage pairs from 0 to ` +
  `${RESEARCH_SWEEP_MAX_SCENARIO_BPS}, separated by commas, such as 10/5, 20/10.`;
// A fee/slippage pair in whole basis points, 0 to RESEARCH_SWEEP_MAX_SCENARIO_BPS (1000) each, no leading zero.
const WALK_FORWARD_PAIR = /^(0|[1-9][0-9]{0,2}|1000)\/(0|[1-9][0-9]{0,2}|1000)$/;
const WALK_FORWARD_NO_STRATEGY_ERROR = "Enter a pack path above, or open a saved revision, to run a walk-forward.";
const WALK_FORWARD_NO_DATASET_ERROR = "Enter a dataset path above to run a walk-forward.";
const WALK_FORWARD_BARS_ERROR = "Fold lengths must be whole numbers of bars, 1 or more.";
const WALK_FORWARD_SUBMIT_BUSY_LABEL = "Submitting walk-forward…";
const WALK_FORWARD_LOADING_LABEL = "Loading walk-forward…";
const WALK_FORWARD_STATE_WORDS: Readonly<Record<string, string>> = {
  queued: "Walk-forward queued",
  running: "Walk-forward running",
  cancelling: "Walk-forward cancelling",
  succeeded: "Walk-forward finished",
  failed: "Walk-forward failed",
  cancelled: "Walk-forward cancelled",
  interrupted: "Walk-forward stopped by a restart",
};
/** A fold's out-of-sample run that did not score, in words; its message follows. */
const WALK_FORWARD_RESULT_WORDS: Readonly<Record<string, string>> = {
  refused: "Refused",
  not_scored: "Not scored",
  not_run: "Not run yet",
};
const NO_VALUE = "—";

function sentenceCase(text: string): string {
  return text === "" ? text : `${text.charAt(0).toUpperCase()}${text.slice(1)}`;
}

/** A fold window as plain local times and its bar count; the exact UTC stamps are the title. */
function walkForwardWindowText(window: ResearchWalkForwardWindow): { text: string; title: string } {
  const from = plainTime(window.from_ms);
  const to = plainTime(window.to_ms);
  return {
    text: `${from.text} – ${to.text} · ${window.bars} bars`,
    title: `${from.iso ?? NO_VALUE} to ${to.iso ?? NO_VALUE}`,
  };
}

/** Exact decimal text from the engine, rounded only for the screen; the exact text is the title. */
function walkForwardDecimalText(metricKey: string, value: string | null): { text: string; title: string | undefined } {
  if (value === null) {
    return { text: "unavailable", title: undefined };
  }
  const percent = sweepMetric(metricKey)?.percent ?? false;
  const shown = percent ? formatPercent(value) : roundHalfEven(value, 2);
  return { text: shown ?? "unavailable", title: value };
}

function describeWalkForwardProgress(progress: JobProgress | null): string {
  if (progress === null || progress.unit !== "trial") {
    return "Waiting for the walk-forward…";
  }
  return `Running the walk-forward: ${progress.done} of ${progress.total} trials done…`;
}

/** One fold row of the table: its windows, its choice, both values and the gap. */
function WalkForwardFoldRow({ fold, metricKey }: { fold: ResearchWalkForwardFold; metricKey: string }): JSX.Element {
  const id = `research-walk-forward-fold-${fold.fold}`;
  const inWindow = walkForwardWindowText(fold.in_sample);
  const outWindow = walkForwardWindowText(fold.out_of_sample);
  const inValue = sweepMetricText(metricKey, fold.in_sample_value);
  const result = fold.out_of_sample_result;
  const scored = result.status === "scored";
  const outValue = sweepMetricText(metricKey, result.value);
  const gap = walkForwardDecimalText(metricKey, fold.gap);
  return (
    <tr
      role="row"
      data-testid={id}
      className={`kbot-research__batch-row kbot-research__walk-forward-row--${result.status}`}
    >
      <th scope="row" role="rowheader" data-testid={`${id}-name`}>
        <span className="kbot-research__batch-member-market">{`Fold ${fold.fold}`}</span>
        <span className="kbot-research__walk-forward-trials" data-testid={`${id}-trials`}>
          {`${fold.trials_recorded} of ${fold.trial_count} trials on record`}
        </span>
      </th>
      <td
        role="cell"
        data-testid={`${id}-in-window`}
        data-label="In-sample"
        title={inWindow.title}
        className="kbot-research__batch-wrap"
      >
        {inWindow.text}
      </td>
      <td
        role="cell"
        data-testid={`${id}-out-window`}
        data-label="Out-of-sample"
        title={outWindow.title}
        className="kbot-research__batch-wrap"
      >
        {outWindow.text}
      </td>
      <td role="cell" data-testid={`${id}-chosen`} data-label="Chosen" className="kbot-research__batch-wrap">
        {fold.chosen === null
          ? "None chosen"
          : `${fold.chosen.trial_id} · ${sweepParametersText(fold.chosen.parameters)}`}
      </td>
      <td
        role="cell"
        data-testid={`${id}-in-value`}
        data-label="In-sample value"
        title={inValue.title}
        className={inValue.text === "unavailable" ? "kbot-research__per-year-value--unavailable" : undefined}
      >
        {inValue.text}
      </td>
      <td
        role="cell"
        data-testid={`${id}-out-value`}
        data-label="Out-of-sample value (simulated)"
        className="kbot-research__batch-wrap kbot-research__batch-result-cell"
      >
        {scored ? (
          <>
            <span title={outValue.title} data-testid={`${id}-out-value-number`}>
              {outValue.text}
            </span>
            {result.label !== null ? (
              <span className="kbot-research__batch-member-run-label" data-testid={`${id}-label`}>
                {result.label}
              </span>
            ) : null}
          </>
        ) : (
          <>
            <span data-testid={`${id}-out-words`}>
              {`${WALK_FORWARD_RESULT_WORDS[result.status] ?? sentenceCase(result.status)}${
                result.message !== null ? `: ${result.message}` : "."
              }`}
            </span>
            <SweepCodeDetails code={result.code} testId={`${id}-details`} />
          </>
        )}
      </td>
      <td
        role="cell"
        data-testid={`${id}-gap`}
        data-label="Gap"
        title={gap.title}
        className={gap.text === "unavailable" ? "kbot-research__per-year-value--unavailable" : undefined}
      >
        {gap.text}
      </td>
    </tr>
  );
}

/** The walk-forward's result: labels, the plan, the fold table and its aggregate row. */
function WalkForwardResult({ walkForward }: { walkForward: ResearchWalkForward }): JSX.Element {
  const labels = walkForward.labels
    .map((label) => SWEEP_LABEL_WORDS[label])
    .filter((label): label is string => label !== undefined);
  const metricKey = walkForward.selection.metric;
  const metricLabel = sweepMetric(metricKey)?.label ?? metricKey;
  const direction = walkForward.selection.direction === "lower" ? "lower is better" : "higher is better";
  const state = WALK_FORWARD_STATE_WORDS[walkForward.state] ?? `Walk-forward ${walkForward.state}`;
  const scored = walkForward.folds.filter((fold) => fold.out_of_sample_result.status === "scored").length;
  const recorded = walkForward.folds.reduce((sum, fold) => sum + fold.trials_recorded, 0);
  const plan = walkForward.plan;
  const aggregate = walkForward.aggregate;
  return (
    <div className="kbot-research__sweep-result" data-testid="research-walk-forward-result">
      <ul className="kbot-research__batch-labels" aria-label="Result labels">
        {labels.map((label) => (
          <li key={label} className="kbot-research__batch-label" data-testid="research-walk-forward-label">
            {label}
          </li>
        ))}
        <li className="kbot-research__batch-label" data-testid="research-walk-forward-basis">
          {walkForward.basis === "backtest" ? "Backtest" : walkForward.basis}
        </li>
        <li className="kbot-research__batch-label" data-testid="research-walk-forward-out-of-sample-label">
          {sentenceCase(walkForward.out_of_sample_label)}
        </li>
      </ul>
      <p className="kbot-research__result-honesty" data-testid="research-walk-forward-honesty">
        {RESULT_HONESTY_COPY}
      </p>
      <ScoredModels values={walkForward.fill_models} />
      <p className="kbot-research__panel-note" data-testid="research-walk-forward-note">
        {walkForward.out_of_sample_note}
      </p>
      <p className="kbot-research__status" data-testid="research-walk-forward-summary">
        {`${state}: ${scored} of ${plan.fold_count} folds scored out-of-sample; ${recorded} of ${walkForward.trial_count} trials on record.`}
      </p>
      <p className="kbot-research__panel-note" data-testid="research-walk-forward-plan">
        {`Each fold has ${plan.in_sample_bars} in-sample bars, then ${plan.out_of_sample_bars} out-of-sample bars that start right after them. Each fold starts ${plan.step_bars} bars after the one before.`}
        {plan.unused_bars === 1 ? " The last bar of the window fills no whole fold, so it was not used." : ""}
        {plan.unused_bars > 1
          ? ` The last ${plan.unused_bars} bars of the window fill no whole fold, so they were not used.`
          : ""}
      </p>
      <p className="kbot-research__panel-note" data-testid="research-walk-forward-selection">
        {`Each fold picks by ${metricLabel} (${direction}) on its in-sample bars only. A tie goes to the earliest trial. The gap is in-sample less out-of-sample.`}
      </p>
      {plan.in_sample_bars !== plan.out_of_sample_bars ? (
        <p className="kbot-research__panel-note" data-testid="research-walk-forward-length-note">
          {`In-sample and out-of-sample windows differ in length (${plan.in_sample_bars} vs ${plan.out_of_sample_bars} bars), so their figures are not like for like.`}
        </p>
      ) : null}
      {walkForward.note !== null ? (
        <p className="kbot-research__sweep-note" data-testid="research-walk-forward-cancel-note">
          {walkForward.note}
        </p>
      ) : null}
      {walkForward.stopped !== null ? (
        <div className="kbot-research__sweep-note" data-testid="research-walk-forward-stopped">
          <span data-testid="research-walk-forward-stopped-words">{walkForward.stopped.message}</span>
          <SweepCodeDetails code={walkForward.stopped.code} testId="research-walk-forward-stopped-details" />
        </div>
      ) : null}
      <div className="kbot-research__per-year-scroll kbot-research__batch-scroll">
        <table
          role="table"
          className="kbot-research__per-year-table kbot-research__batch-table kbot-research__sweep-table kbot-research__walk-forward-table"
          data-testid="research-walk-forward-folds"
          aria-label="Walk-forward folds"
        >
          <thead role="rowgroup">
            <tr role="row">
              <th scope="col" role="columnheader">
                Fold
              </th>
              <th scope="col" role="columnheader">
                In-sample
              </th>
              <th scope="col" role="columnheader">
                Out-of-sample
              </th>
              <th scope="col" role="columnheader">
                Chosen
              </th>
              <th scope="col" role="columnheader">{`In-sample ${metricLabel}`}</th>
              <th scope="col" role="columnheader">{`Out-of-sample ${metricLabel} (simulated)`}</th>
              <th scope="col" role="columnheader">
                Gap
              </th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            {walkForward.folds.map((fold) => (
              <WalkForwardFoldRow key={fold.fold} fold={fold} metricKey={metricKey} />
            ))}
            <tr
              role="row"
              data-testid="research-walk-forward-aggregate"
              className="kbot-research__batch-row kbot-research__walk-forward-aggregate"
            >
              <th scope="row" role="rowheader">
                <span className="kbot-research__batch-member-market">All folds (mean)</span>
              </th>
              {aggregate === null ? (
                <td
                  role="cell"
                  colSpan={6}
                  data-label="All folds"
                  data-testid="research-walk-forward-aggregate-words"
                  className="kbot-research__batch-wrap"
                >
                  No aggregate: the walk-forward did not run every fold.
                </td>
              ) : (
                <>
                  <td role="cell" data-label="In-sample" data-testid="research-walk-forward-aggregate-folds">
                    {`Mean of ${aggregate.folds_paired} of ${aggregate.folds} folds`}
                  </td>
                  <td role="cell" data-label="Out-of-sample" data-testid="research-walk-forward-aggregate-scored">
                    {`${aggregate.folds_scored} of ${aggregate.folds} folds scored`}
                  </td>
                  <td role="cell" data-label="Chosen">
                    {NO_VALUE}
                  </td>
                  {(
                    [
                      ["in-value", "In-sample value", aggregate.in_sample_mean],
                      ["out-value", "Out-of-sample value (simulated)", aggregate.out_of_sample_mean],
                      ["gap", "Gap", aggregate.gap_mean],
                    ] as const
                  ).map(([key, label, value]) => {
                    const shown = walkForwardDecimalText(metricKey, value);
                    return (
                      <td
                        key={key}
                        role="cell"
                        data-label={label}
                        data-testid={`research-walk-forward-aggregate-${key}`}
                        title={shown.title}
                        className={
                          shown.text === "unavailable" ? "kbot-research__per-year-value--unavailable" : undefined
                        }
                      >
                        {shown.text}
                      </td>
                    );
                  })}
                </>
              )}
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}

type WalkForwardLoad =
  | { status: "waiting"; progress: JobProgress | null }
  | { status: "loading" }
  | { status: "loaded"; walkForward: ResearchWalkForward }
  | { status: "unavailable" }
  | { status: "failed"; message: string };

/**
 * Walk-forward evaluation (M29.10, KRELL-SIGNAL-20261010), behind Advanced,
 * beside the sweep. One research.walk_forward job rolls in-sample /
 * out-of-sample folds over the setup's window: each fold runs the sweep's
 * grid on its in-sample bars, picks by the chosen receipt metric, and scores
 * that pick once on the bars right after. Every figure is a simulated
 * backtest; the out-of-sample figures are never a holdout confirmation.
 */
function WalkForwardPanel({
  client,
  revisionId,
  packPath,
  datasetPath,
  fromMs,
  toMs,
  feeBps,
  slippageBps,
  holdoutFrom,
  holdoutTo,
  market,
}: SweepPanelProps): JSX.Element {
  const [metric, setMetric] = useState(RESEARCH_SWEEP_SELECTION_METRICS[0].key);
  const [expanded, setExpanded] = useState(false);
  const [pairs, setPairs] = useState("");
  const [inSampleBars, setInSampleBars] = useState("");
  const [outOfSampleBars, setOutOfSampleBars] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const submitInFlight = useRef(false);
  const [jobId, setJobId] = useState<string | null>(null);
  // The walk-forward job the panel follows; a newer one or unmount stops the old poll.
  const followed = useRef<string | null>(null);
  const [load, setLoad] = useState<WalkForwardLoad | null>(null);
  const [jobError, setJobError] = useState<{ code: string; message: string } | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);

  useEffect(
    () => () => {
      followed.current = null;
    },
    [],
  );

  const readWalkForward = async (id: string): Promise<void> => {
    const getWalkForward = client.getWalkForward;
    if (getWalkForward === undefined) {
      return;
    }
    setLoad({ status: "loading" });
    try {
      const walkForward = await getWalkForward.call(client, id);
      if (followed.current === id) {
        setLoad(walkForward === null ? { status: "unavailable" } : { status: "loaded", walkForward });
      }
    } catch (err) {
      if (followed.current === id) {
        setLoad({ status: "failed", message: errorText(err) });
      }
    }
  };

  const follow = (id: string): Promise<void> =>
    followMultiRunJob(client, id, {
      isFollowed: () => followed.current === id,
      // Still running: keep following it, with Cancel walk-forward on offer.
      onWaiting: (progress) => setLoad({ status: "waiting", progress }),
      onEnded: async (snap) => {
        if (snap.state === "failed") {
          setJobError(snap.error ?? { code: "job_failed", message: "job failed" });
        }
        // The folds already run stay on record, whatever state the walk-forward ended in.
        await readWalkForward(id);
      },
      onUnreadable: () => setLoad({ status: "failed", message: "the walk-forward job could not be read" }),
    });

  const handleRun = async (): Promise<void> => {
    const submitWalkForward = client.submitWalkForward;
    if (submitInFlight.current || submitWalkForward === undefined) {
      return;
    }
    if (!revisionId && packPath.trim() === "") {
      setFormError(WALK_FORWARD_NO_STRATEGY_ERROR);
      return;
    }
    if (datasetPath.trim() === "") {
      setFormError(WALK_FORWARD_NO_DATASET_ERROR);
      return;
    }
    const inBars = parseRequiredIntegerField(inSampleBars, WALK_FORWARD_BARS_ERROR);
    const outBars = parseRequiredIntegerField(outOfSampleBars, WALK_FORWARD_BARS_ERROR);
    if (!inBars.ok || !outBars.ok || inBars.value < 1 || outBars.value < 1) {
      setFormError(WALK_FORWARD_BARS_ERROR);
      return;
    }
    const request: WalkForwardRunRequest = {
      selectionMetric: metric,
      datasetPath,
      inSampleBars: inBars.value,
      outOfSampleBars: outBars.value,
    };
    if (expanded) {
      request.profile = RESEARCH_WALK_FORWARD_EXPANDED_PROFILE;
      if (pairs.trim() !== "") {
        const scenarios = pairs.split(",").map((pair) => pair.trim());
        if (
          scenarios.length > RESEARCH_SWEEP_MAX_COST_SCENARIOS ||
          new Set(scenarios).size !== scenarios.length ||
          scenarios.some((pair) => !WALK_FORWARD_PAIR.test(pair))
        ) {
          setFormError(WALK_FORWARD_PAIRS_ERROR);
          return;
        }
        request.costScenarios = scenarios.map((pair) => {
          const [feeBps, slippageBps] = pair.split("/").map(Number);
          return { feeBps, slippageBps };
        });
      }
    }
    const holdoutFromText = holdoutFrom.trim();
    const holdoutToText = holdoutTo.trim();
    if ((holdoutFromText === "") !== (holdoutToText === "")) {
      setFormError("holdout bounds must both be set");
      return;
    }
    const fields: Array<[OptionalInteger, (value: number | undefined) => void]> = [
      [parseOptionalIntegerField(fromMs, "From must be an integer timestamp"), (v) => (request.fromMs = v)],
      [parseOptionalIntegerField(toMs, "To must be an integer timestamp"), (v) => (request.toMs = v)],
      [
        parseOptionalIntegerField(feeBps, "Fee basis points must be a nonnegative integer"),
        (v) => (request.feeBps = v),
      ],
      [parseOptionalIntegerField(slippageBps, SLIPPAGE_ERROR), (v) => (request.slippageBps = v)],
      [
        parseOptionalIntegerField(holdoutFromText, "Holdout from must be a finite safe integer"),
        (v) => (request.holdoutFromMs = v),
      ],
      [
        parseOptionalIntegerField(holdoutToText, "Holdout to must be a finite safe integer"),
        (v) => (request.holdoutToMs = v),
      ],
    ];
    for (const [field, assign] of fields) {
      if (!field.ok) {
        setFormError(field.error);
        return;
      }
      assign(field.value);
    }
    if (revisionId) {
      request.revisionId = revisionId;
    } else {
      request.packPath = packPath;
    }
    if (market !== undefined) {
      request.venue = market.venue;
      request.pair = market.pair;
    }
    setFormError(null);
    setJobError(null);
    setCancelError(null);
    submitInFlight.current = true;
    setSubmitting(true);
    try {
      const summary = await submitWalkForward.call(client, request);
      followed.current = summary.id;
      setJobId(summary.id);
      setLoad({ status: "waiting", progress: null });
      void follow(summary.id);
    } catch (err) {
      setJobError(
        err instanceof WalkForwardRefused
          ? { code: err.code, message: err.message }
          : {
              code: "submit_failed",
              message: `Could not submit the walk-forward (${errorText(err)}). Check the workstation is running.`,
            },
      );
    } finally {
      submitInFlight.current = false;
      setSubmitting(false);
    }
  };

  const handleCancel = async (): Promise<void> => {
    if (jobId === null) {
      return;
    }
    setCancelError(null);
    try {
      await client.cancelJob(jobId);
    } catch (err) {
      setCancelError(
        `Cancel walk-forward failed: ${errorText(err)}. It may still be running; check its state before you try again.`,
      );
    }
  };

  const waiting = load?.status === "waiting";
  return (
    <section
      className="kbot-research__panel kbot-research__sweep kbot-research__walk-forward"
      data-testid="research-walk-forward"
    >
      <DisclosureSection
        bare
        title={WALK_FORWARD_TITLE}
        summary={WALK_FORWARD_SUMMARY}
        badge="Advanced"
        badgeTone="advanced"
        forceOpen={load !== null || jobError !== null || formError !== null}
        data-testid="research-walk-forward-disclosure"
      >
        <p className="kbot-research__panel-note" data-testid="research-walk-forward-limits-note">
          {expanded ? WALK_FORWARD_EXPANDED_LIMITS_NOTE : WALK_FORWARD_NOTE}
        </p>
        <label className="kbot-research__confirm" htmlFor="kbot-research-walk-forward-expanded">
          <input
            id="kbot-research-walk-forward-expanded"
            type="checkbox"
            data-testid="research-walk-forward-expanded"
            aria-describedby="kbot-research-walk-forward-expanded-note"
            checked={expanded}
            onChange={(event: ChangeEvent<HTMLInputElement>) => setExpanded(event.target.checked)}
          />
          <span className="kbot-research__confirm-copy">
            <span className="kbot-research__confirm-title">Expanded walk-forward</span>
            <span
              className="kbot-research__hint"
              id="kbot-research-walk-forward-expanded-note"
              data-testid="research-walk-forward-expanded-note"
            >
              {WALK_FORWARD_EXPANDED_NOTE}
            </span>
          </span>
        </label>
        {expanded ? (
          <>
            <label className="kbot-research__field" htmlFor="kbot-research-walk-forward-pairs">
              <span className="kbot-research__field-label">Fee and slippage pairs in basis points</span>
              <input
                id="kbot-research-walk-forward-pairs"
                className="kbot-research__input"
                type="text"
                aria-describedby="kbot-research-walk-forward-pairs-note"
                value={pairs}
                onChange={(event: ChangeEvent<HTMLInputElement>) => setPairs(event.target.value)}
                placeholder="10/5, 10/10, 20/5, 20/10"
                autoComplete="off"
              />
            </label>
            <p className="kbot-research__hint" id="kbot-research-walk-forward-pairs-note">
              {WALK_FORWARD_PAIRS_NOTE}
            </p>
            <p className="kbot-research__hint" data-testid="research-walk-forward-workers-note">
              {WALK_FORWARD_WORKERS_NOTE}
            </p>
          </>
        ) : null}
        <p className="kbot-research__panel-note" data-testid="research-walk-forward-basis-note">
          {WALK_FORWARD_BASIS}
        </p>
        <div className="kbot-research__sweep-scenario">
          <label className="kbot-research__field" htmlFor="kbot-research-walk-forward-in">
            <span className="kbot-research__field-label">In-sample bars</span>
            <input
              id="kbot-research-walk-forward-in"
              className="kbot-research__input"
              type="text"
              inputMode="numeric"
              value={inSampleBars}
              onChange={(event: ChangeEvent<HTMLInputElement>) => setInSampleBars(event.target.value)}
              autoComplete="off"
            />
          </label>
          <label className="kbot-research__field" htmlFor="kbot-research-walk-forward-out">
            <span className="kbot-research__field-label">Out-of-sample bars</span>
            <input
              id="kbot-research-walk-forward-out"
              className="kbot-research__input"
              type="text"
              inputMode="numeric"
              value={outOfSampleBars}
              onChange={(event: ChangeEvent<HTMLInputElement>) => setOutOfSampleBars(event.target.value)}
              autoComplete="off"
            />
          </label>
        </div>
        <label className="kbot-research__field" htmlFor="kbot-research-walk-forward-metric">
          <span className="kbot-research__field-label">Each fold picks the best by</span>
          <select
            id="kbot-research-walk-forward-metric"
            className="kbot-research__input"
            value={metric}
            onChange={(event: ChangeEvent<HTMLSelectElement>) => setMetric(event.target.value)}
          >
            {RESEARCH_SWEEP_SELECTION_METRICS.map((option) => (
              <option key={option.key} value={option.key}>
                {`${option.label} (${option.direction} is better)`}
              </option>
            ))}
          </select>
        </label>
        <div className="kbot-research__runbar kbot-research__batch-actions">
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-walk-forward-run"
            aria-busy={submitting}
            disabled={submitting}
            onClick={() => {
              void handleRun();
            }}
          >
            {submitting ? WALK_FORWARD_SUBMIT_BUSY_LABEL : "Run walk-forward"}
          </button>
          {jobId !== null && waiting ? (
            <button
              type="button"
              className="kbot-research__action"
              data-testid="research-walk-forward-cancel"
              onClick={() => {
                void handleCancel();
              }}
            >
              Cancel walk-forward
            </button>
          ) : null}
          {jobId !== null ? (
            <p className="kbot-research__job" data-testid="research-walk-forward-job-id">
              <b>walk-forward job</b> {jobId}
            </p>
          ) : null}
        </div>
        {formError !== null ? (
          <p className="kbot-research__error" role="alert" data-testid="research-walk-forward-error">
            {formError}
          </p>
        ) : null}
        {cancelError !== null ? (
          <p className="kbot-research__error" role="alert" data-testid="research-walk-forward-cancel-error">
            {cancelError}
          </p>
        ) : null}
        {jobError !== null ? (
          <div className="kbot-research__error" role="alert" data-testid="research-walk-forward-job-error">
            <span data-testid="research-walk-forward-job-error-words">{jobError.message}</span>
            <SweepCodeDetails code={jobError.code} testId="research-walk-forward-job-error-details" />
          </div>
        ) : null}
        {load?.status === "waiting" || load?.status === "loading" ? (
          <p className="kbot-research__status" data-testid="research-walk-forward-status" aria-live="polite">
            <span className="kbot-research__status-dot" aria-hidden="true" />
            {load.status === "waiting" ? describeWalkForwardProgress(load.progress) : WALK_FORWARD_LOADING_LABEL}
          </p>
        ) : null}
        {load?.status === "unavailable" ? (
          <p className="kbot-research__status" data-testid="research-walk-forward-unavailable">
            This walk-forward has no recorded folds.
          </p>
        ) : null}
        {load?.status === "failed" ? (
          <>
            <p className="kbot-research__error" role="alert" data-testid="research-walk-forward-read-error">
              Reading the walk-forward failed ({load.message}). Use Load walk-forward to try again.
            </p>
            {jobId !== null ? (
              <button
                type="button"
                className="kbot-research__action"
                data-testid="research-walk-forward-load"
                onClick={() => {
                  void readWalkForward(jobId);
                }}
              >
                Load walk-forward
              </button>
            ) : null}
          </>
        ) : null}
        {load?.status === "loaded" ? <WalkForwardResult walkForward={load.walkForward} /> : null}
      </DisclosureSection>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Shared-capital backtest (M30.8)
// ---------------------------------------------------------------------------

const PORTFOLIO_TITLE = "Shared-capital backtest";
const PORTFOLIO_NOTE =
  `Run up to ${RESEARCH_PORTFOLIO_MAX_PACKS} saved revisions against one starting balance, bar by bar. ` +
  "Each pack runs over its own dataset, and every dataset needs the same bars between From and To above. " +
  "The packs share one venue and one quote currency, each on its own pair. Fee and slippage come from the setup.";
const PORTFOLIO_BASIS = "Backtest, simulated: not live P&L and never market performance.";
const PORTFOLIO_ORDER_RULE =
  "Packs act in this order, one after another on every bar, so an earlier pack's entry is funded first. " +
  "An earlier pack's exit or stop frees cash for a later pack's entry on the same bar, even a stop that " +
  "filled after the bar opened: a simplification. A later pack's exit never funds an earlier pack's entry.";
const POOLS_NOTE =
  `Run up to ${MAX_POOL_PACKS} saved revisions in separately funded pools. Save one pool per venue, quote ` +
  "currency and interval: its packs share its balance, in its own quote currency, and need the same bars " +
  "between From and To. Packs not yet saved run as the last pool. No currency conversion, no transfers " +
  "between pools and no combined return.";
const POOLS_TOGGLE_NOTE =
  "Each pool is its own ledger. Fee, slippage and the window are shared; capital and currency are not.";
const POOLS_TOGGLE_LOCKED_BY_POOLS = "Remove every saved pool to turn this off.";
const POOLS_TOGGLE_LOCKED_BY_PACKS = `Remove packs until ${RESEARCH_PORTFOLIO_MAX_PACKS} are left to turn this off.`;

/** The words for a pack past the limit: the pools' 16 in all, or one shared ledger's 8. */
function packLimitWords(separate: boolean): string {
  return separate
    ? `Separately funded pools hold at most ${MAX_POOL_PACKS} packs in all.`
    : `A shared-capital backtest holds at most ${RESEARCH_PORTFOLIO_MAX_PACKS} packs.`;
}

function packWords(count: number): string {
  return `${count} ${count === 1 ? "pack" : "packs"}`;
}
const POOLS_RESULT_NOTE =
  "Each pool kept its own balance in its own quote currency. No currency conversion, no transfers between " +
  "pools and no combined return: compare pools side by side, never as one sum.";
const POOLS_ORDER_RULE =
  "Each pool funds only its own packs, from its own balance. Within a pool, packs act in this order on every " +
  "bar, so an earlier pack's entry is funded first.";
const PORTFOLIO_EMPTY_COPY = "No packs yet. Enter a saved revision and the CSV path of its data, then add it.";
const PORTFOLIO_REVISION_ERROR = "Enter a saved revision id: 64 characters, 0 to 9 and a to f.";
const PORTFOLIO_DATASET_ERROR = "Enter the CSV path of the data this pack runs over.";
const PORTFOLIO_CAPITAL_ERROR =
  "Starting capital must be a plain number with no leading zero, such as 10000 or 2500.50.";
const PORTFOLIO_WINDOW_ERROR = "Set From and To above: every pack runs over the same bars between them.";
const PORTFOLIO_SUBMIT_BUSY_LABEL = "Submitting…";
const PORTFOLIO_LOADING_LABEL = "Loading the shared-capital result…";
const PORTFOLIO_REVISION_ID = /^[0-9a-f]{64}$/;
// The server's canonical capital text: no sign, no exponent, no leading zero.
const PORTFOLIO_CAPITAL = /^(0|[1-9]\d*)(\.\d+)?$/;
/**
 * At most this many attempts per pack, and refusals in all, are drawn; the
 * rest are counted. Every one stays in the stored result.
 */
const PORTFOLIO_LIST_CAP = 200;
const PORTFOLIO_LABEL_WORDS: Readonly<Record<string, string>> = { simulated: "Simulated" };
/** The engine's code for an entry the shared cash could not fund; shown only under Details. */
const PORTFOLIO_INSUFFICIENT_CASH = "insufficient_cash";

function describePortfolioProgress(progress: JobProgress | null): string {
  if (progress === null || progress.unit !== "step") {
    return "Waiting for the shared-capital backtest…";
  }
  return `Running the shared-capital backtest: ${progress.done} of ${progress.total} steps done…`;
}

/**
 * A refusal amount as its exact Decimal text, the way exact values show
 * elsewhere (`formatFillLeg(leg).exact`): these sit below one lot's cost,
 * where any rounding (cents, or 8 places at low prices) reads the three
 * columns as equal. The exact text stays the title too.
 */
function PortfolioAmount({ exact, quote, testId }: { exact: string; quote: string; testId: string }): JSX.Element {
  const shown = quote === "" ? exact : `${exact} ${quote}`;
  return (
    <span data-testid={testId} title={shown}>
      {shown}
    </span>
  );
}

/** Words for a list drawn short of its full count; `null` when every entry is drawn. */
function cappedNote(drawn: number, total: number, noun: string): string | null {
  return total > drawn ? `Showing the first ${drawn} of ${total} ${noun}. Every one is in the stored result.` : null;
}

/**
 * The bars a misaligned window differs at, in local time; the raw epoch
 * milliseconds stay under a closed Details.
 */
function PortfolioSeriesTimes({ series, testId }: { series: PortfolioSeriesMismatch; testId: string }): JSX.Element {
  const words =
    series.ts_ms !== null && series.expected_ts_ms !== null ? (
      <>
        {`Pack ${series.pack}'s bar ${series.bar} opens `}
        <TradeTime ms={series.ts_ms} />
        {`; pack 1's bar ${series.bar} opens `}
        <TradeTime ms={series.expected_ts_ms} />.
      </>
    ) : series.ts_ms !== null ? (
      <>
        {`Pack ${series.pack} has a bar at `}
        <TradeTime ms={series.ts_ms} />
        {" that pack 1 does not have."}
      </>
    ) : series.expected_ts_ms !== null ? (
      <>
        {"Pack 1 has a bar at "}
        <TradeTime ms={series.expected_ts_ms} />
        {` that pack ${series.pack} does not have.`}
      </>
    ) : null;
  const pool = series.pool !== undefined ? `In pool ${series.pool}: ` : "";
  return (
    <div className="kbot-research__portfolio-series" data-testid={testId}>
      {words !== null ? (
        <span data-testid={`${testId}-words`}>
          {pool}
          {words}
        </span>
      ) : null}
      <details className="kbot-research__sweep-code" data-testid={`${testId}-details`}>
        <summary>Details</summary>
        <span>
          {pool}
          {`Pack ${series.pack}, bar ${series.bar}: `}
          <code>{series.ts_ms === null ? "no bar" : `${series.ts_ms} ms`}</code>
          {"; pack 1: "}
          <code>{series.expected_ts_ms === null ? "no bar" : `${series.expected_ts_ms} ms`}</code>
          {`. Bars inside the window: ${series.bars} and ${series.expected_bars}.`}
        </span>
      </details>
    </div>
  );
}

/** Money in the portfolio's quote, rounded on screen; the exact wire value is the title. */
function PortfolioMoney({ exact, quote, testId }: { exact: string; quote: string; testId?: string }): JSX.Element {
  const shown = formatMoney(exact, quote) ?? "unavailable";
  return (
    <span data-testid={testId} title={exactTitle(exact, quote, shown)}>
      {shown}
    </span>
  );
}

function portfolioPackName(index: number, packId: string | null): string {
  return `${index + 1}. ${packId ?? "pack not read"}`;
}

function attemptWords(attempt: ResearchPortfolioAttempt): string {
  if (attempt.intent === "stop") {
    return "Stop";
  }
  if (attempt.intent === "exit") {
    return "Signal exit";
  }
  return attempt.outcome === PORTFOLIO_INSUFFICIENT_CASH ? "Entry not funded: not enough free cash" : "Entry filled";
}

function portfolioStateWords(portfolio: ResearchPortfolio): string {
  switch (portfolio.state) {
    case "succeeded": {
      const refused = portfolio.refusal_count ?? 0;
      const packs = portfolio.declared_order.length;
      const entries =
        refused === 0
          ? "every entry was funded"
          : `${refused} ${refused === 1 ? "entry" : "entries"} the shared cash could not fund`;
      return `Finished: ${packs} ${packs === 1 ? "pack" : "packs"} on one balance, ${entries}.`;
    }
    case "cancelled":
      return "Cancelled. No result was kept.";
    case "interrupted":
      return "The workstation stopped before this backtest finished. No result was kept.";
    case "failed":
      return "Did not run. No result was kept.";
    default:
      return "Not finished yet.";
  }
}

/** One declared-order entry: the pack, its market and revision. `number` counts from 1 within its ledger. */
function PortfolioOrderItem({ entry, number }: { entry: ResearchPortfolioOrderEntry; number: number }): JSX.Element {
  return (
    <li className="kbot-research__batch-draft-item" data-testid={`research-portfolio-order-${entry.index}`}>
      <span className="kbot-research__batch-draft-text">
        <span className="kbot-research__portfolio-pack-name">{portfolioPackName(number - 1, entry.pack_id)}</span>
        <span>
          {entry.venue !== null && entry.pair !== null
            ? `${entry.venue} ${entry.pair}${entry.timeframe !== null ? ` · ${entry.timeframe}` : ""}${
                entry.bar_count !== null ? ` · ${entry.bar_count} bars` : ""
              }`
            : "market not read"}
        </span>
        <span className="kbot-research__batch-draft-dataset" title={entry.revision_id ?? undefined}>
          {entry.revision_id !== null ? `revision ${entry.revision_id.slice(0, 12)}…` : "revision unavailable"}
        </span>
      </span>
    </li>
  );
}

/** A separately funded study that did not score: each pool's packs in their own order, numbered within it. */
function PoolOrder({ order, sizes }: { order: ResearchPortfolioOrderEntry[]; sizes: number[] }): JSX.Element {
  const starts = sizes.map((_, index) => sizes.slice(0, index).reduce((total, size) => total + size, 0));
  return (
    <div className="kbot-research__portfolio-group" data-testid="research-portfolio-order">
      <h3 className="kbot-research__portfolio-heading">Declared order</h3>
      <p className="kbot-research__panel-note" data-testid="research-portfolio-order-rule">
        {POOLS_ORDER_RULE}
      </p>
      {sizes.map((size, pool) => (
        <section key={pool} aria-labelledby={`kbot-research-portfolio-pool-order-${pool}`}>
          <h4 className="kbot-research__portfolio-heading" id={`kbot-research-portfolio-pool-order-${pool}`}>
            {`Pool ${pool + 1}`}
          </h4>
          <ol className="kbot-research__batch-draft" data-testid={`research-portfolio-pool-order-${pool}`}>
            {order.slice(starts[pool], starts[pool] + size).map((entry, position) => (
              <PortfolioOrderItem key={entry.index} entry={entry} number={position + 1} />
            ))}
          </ol>
        </section>
      ))}
    </div>
  );
}

/** The declared order: each pack as the run resolved it, in the order the packs act. */
function PortfolioOrder({ portfolio }: { portfolio: ResearchPortfolio }): JSX.Element {
  if (portfolio.pool_sizes) {
    return <PoolOrder order={portfolio.declared_order} sizes={portfolio.pool_sizes} />;
  }
  return (
    <div className="kbot-research__portfolio-group" data-testid="research-portfolio-order">
      <h3 className="kbot-research__portfolio-heading">Declared order</h3>
      <p className="kbot-research__panel-note" data-testid="research-portfolio-order-rule">
        {PORTFOLIO_ORDER_RULE}
      </p>
      <ol className="kbot-research__batch-draft" aria-label="Declared order">
        {portfolio.declared_order.map((entry) => (
          <PortfolioOrderItem key={entry.index} entry={entry} number={entry.index + 1} />
        ))}
      </ol>
    </div>
  );
}

/**
 * Each pack's attempts, counted: entries filled and not funded, signal exits
 * and stops. Counts come from the server's full `pack_counts`, since the
 * route sends at most `list_cap` of each list; a server without them is
 * counted from the lists it sent.
 */
function PortfolioAttemptsTable({
  result,
  counts,
}: {
  result: ResearchPortfolioResult;
  counts: ResearchPortfolioPackCounts[] | null;
}): JSX.Element {
  const full = (pack: ResearchPortfolioPack): ResearchPortfolioPackCounts =>
    counts?.[pack.index] ?? {
      index: pack.index,
      attempts: pack.attempts.length,
      entries_filled: pack.attempts.filter((a) => a.intent === "entry" && a.outcome !== PORTFOLIO_INSUFFICIENT_CASH)
        .length,
      entries_not_funded: pack.refusals.length,
      exits: pack.attempts.filter((a) => a.intent === "exit").length,
      stops: pack.attempts.filter((a) => a.intent === "stop").length,
      fills: pack.fills.length,
    };
  const columns: ReadonlyArray<{ key: string; label: string; count: (pack: ResearchPortfolioPack) => number }> = [
    { key: "entries", label: "Entries filled", count: (pack) => full(pack).entries_filled },
    { key: "not-funded", label: "Entries not funded", count: (pack) => full(pack).entries_not_funded },
    { key: "exits", label: "Signal exits", count: (pack) => full(pack).exits },
    { key: "stops", label: "Stops", count: (pack) => full(pack).stops },
    { key: "trades", label: "Trade count", count: (pack) => pack.trade_count },
  ];
  return (
    <div className="kbot-research__portfolio-group">
      <h3 className="kbot-research__portfolio-heading">Attempts by pack</h3>
      <div className="kbot-research__per-year-scroll kbot-research__batch-scroll">
        <table
          role="table"
          className="kbot-research__per-year-table kbot-research__batch-table"
          data-testid="research-portfolio-packs"
          aria-label="Attempts by pack"
        >
          <thead role="rowgroup">
            <tr role="row">
              <th scope="col" role="columnheader">
                Pack
              </th>
              {columns.map((column) => (
                <th scope="col" role="columnheader" key={column.key}>
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody role="rowgroup">
            {result.packs.map((pack) => (
              <tr role="row" key={pack.index} data-testid={`research-portfolio-pack-${pack.index}`}>
                <th scope="row" role="rowheader">
                  <span className="kbot-research__batch-member-market">{portfolioPackName(pack.index, pack.pack_id)}</span>
                  <span className="kbot-research__batch-member-window">{pack.pair}</span>
                </th>
                {columns.map((column) => (
                  <td
                    role="cell"
                    key={column.key}
                    data-label={column.label}
                    data-testid={`research-portfolio-pack-${pack.index}-${column.key}`}
                  >
                    {column.count(pack)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {result.packs.map((pack) => (
        <details
          key={pack.index}
          className="kbot-research__portfolio-attempts"
          data-testid={`research-portfolio-attempts-${pack.index}`}
        >
          <summary>{`Every attempt by ${portfolioPackName(pack.index, pack.pack_id)} (${full(pack).attempts})`}</summary>
          {pack.attempts.length === 0 ? (
            <p className="kbot-research__hint">This pack sent no order.</p>
          ) : (
            <>
              <ol className="kbot-research__portfolio-attempt-list">
                {pack.attempts.slice(0, PORTFOLIO_LIST_CAP).map((attempt, position) => (
                  <li key={`${attempt.bar}-${position}`}>
                    {attemptWords(attempt)} · <TradeTime ms={attempt.ts_ms} />
                  </li>
                ))}
              </ol>
              {cappedNote(Math.min(PORTFOLIO_LIST_CAP, pack.attempts.length), full(pack).attempts, "attempts") !==
              null ? (
                <p className="kbot-research__hint" data-testid={`research-portfolio-attempts-${pack.index}-more`}>
                  {cappedNote(Math.min(PORTFOLIO_LIST_CAP, pack.attempts.length), full(pack).attempts, "attempts")}
                </p>
              ) : null}
            </>
          )}
        </details>
      ))}
    </div>
  );
}

/** Every entry the shared cash could not fund: pack, bar time, the budget wanted, the cash free, one lot's cost. */
function PortfolioRefusalsTable({
  result,
  quote,
  total: counted,
}: {
  result: ResearchPortfolioResult;
  quote: string;
  total: number | null;
}): JSX.Element {
  const refusals = result.packs.flatMap((pack) => pack.refusals);
  // Counted in full by the server; the lists it sent may be cut at its cap.
  const total = Math.max(counted ?? 0, refusals.length);
  const drawn = Math.min(PORTFOLIO_LIST_CAP, refusals.length);
  return (
    <div className="kbot-research__portfolio-group" data-testid="research-portfolio-refusals">
      <h3 className="kbot-research__portfolio-heading">{`Entries the shared cash could not fund (${total})`}</h3>
      {total === 0 ? (
        <p className="kbot-research__hint" data-testid="research-portfolio-refusals-none">
          Every entry was funded.
        </p>
      ) : (
        <>
          <p className="kbot-research__panel-note">
            Each entry wanted its pack&apos;s share of the cash free at that moment, and that share could not buy the
            smallest lot, fee included. It was refused, never filled at zero.
          </p>
          <div className="kbot-research__per-year-scroll kbot-research__batch-scroll">
            <table
              role="table"
              className="kbot-research__per-year-table kbot-research__batch-table"
              data-testid="research-portfolio-refusals-table"
              aria-label="Entries the shared cash could not fund"
            >
              <thead role="rowgroup">
                <tr role="row">
                  <th scope="col" role="columnheader">
                    Pack
                  </th>
                  <th scope="col" role="columnheader">
                    Bar time
                  </th>
                  <th scope="col" role="columnheader">
                    Wanted
                  </th>
                  <th scope="col" role="columnheader">
                    Cash free
                  </th>
                  <th scope="col" role="columnheader">
                    Smallest entry cost
                  </th>
                </tr>
              </thead>
              <tbody role="rowgroup">
                {refusals.slice(0, PORTFOLIO_LIST_CAP).map((refusal, position) => {
                  const id = `research-portfolio-refusal-${position}`;
                  return (
                    <tr role="row" key={`${refusal.pack_index}-${refusal.bar}`} data-testid={id}>
                      <th scope="row" role="rowheader" data-testid={`${id}-pack`}>
                        <span className="kbot-research__batch-member-market">
                          {portfolioPackName(refusal.pack_index, refusal.pack_id)}
                        </span>
                        <span className="kbot-research__batch-member-window">{refusal.pair}</span>
                      </th>
                      <td role="cell" data-label="Bar time" data-testid={`${id}-time`}>
                        <TradeTime ms={refusal.ts_ms} />
                      </td>
                      <td role="cell" data-label="Wanted">
                        <PortfolioAmount exact={refusal.wanted_notional} quote={quote} testId={`${id}-wanted`} />
                      </td>
                      <td role="cell" data-label="Cash free">
                        <PortfolioAmount exact={refusal.available_cash} quote={quote} testId={`${id}-available`} />
                      </td>
                      <td role="cell" data-label="Smallest entry cost">
                        <PortfolioAmount exact={refusal.cost_minimum} quote={quote} testId={`${id}-minimum`} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {cappedNote(drawn, total, "entries not funded") !== null ? (
            <p className="kbot-research__hint" data-testid="research-portfolio-refusals-more">
              {cappedNote(drawn, total, "entries not funded")}
            </p>
          ) : null}
          <SweepCodeDetails code={PORTFOLIO_INSUFFICIENT_CASH} testId="research-portfolio-refusals-details" />
        </>
      )}
    </div>
  );
}

/** Return against total starting capital, and the equity line in brief. Simulated, never live P&L. */
function PortfolioReturn({
  portfolio,
  result,
  pooled = false,
}: {
  portfolio: ResearchPortfolio;
  result: ResearchPortfolioResult;
  /** One pool of a separately funded study: its figures are that pool's alone. */
  pooled?: boolean;
}): JSX.Element {
  const quote = portfolio.quote ?? "";
  const percent = formatPercent(result.total_return_pct) ?? "unavailable";
  const summary = portfolio.equity_summary;
  const capital = pooled ? "This pool's starting capital" : "Total starting capital";
  return (
    <dl className="kbot-research__portfolio-figures" data-testid="research-portfolio-return">
      <div>
        <dt>{pooled ? "Simulated return on this pool's starting capital" : "Simulated return on total starting capital"}</dt>
        <dd data-testid="research-portfolio-return-pct" title={percent === `${result.total_return_pct}%` ? undefined : result.total_return_pct}>
          {percent}
        </dd>
      </div>
      <div>
        <dt>{capital}</dt>
        <dd>
          <PortfolioMoney exact={result.starting_capital} quote={quote} testId="research-portfolio-capital" />
        </dd>
      </div>
      <div>
        <dt>Simulated final equity (backtest, not live P&amp;L)</dt>
        <dd>
          <PortfolioMoney exact={result.final_equity} quote={quote} testId="research-portfolio-final-equity" />
        </dd>
      </div>
      <div>
        <dt>Simulated cash left</dt>
        <dd>
          <PortfolioMoney exact={result.final_cash} quote={quote} testId="research-portfolio-final-cash" />
        </dd>
      </div>
      {summary !== null ? (
        <>
          <div>
            <dt>Lowest simulated equity (not live P&amp;L)</dt>
            <dd data-testid="research-portfolio-equity-low">
              <PortfolioMoney exact={summary.low.equity} quote={quote} /> at <TradeTime ms={summary.low.ts_ms} />
            </dd>
          </div>
          <div>
            <dt>Highest simulated equity (not live P&amp;L)</dt>
            <dd data-testid="research-portfolio-equity-high">
              <PortfolioMoney exact={summary.high.equity} quote={quote} /> at <TradeTime ms={summary.high.ts_ms} />
            </dd>
          </div>
        </>
      ) : null}
      <div>
        <dt>Bars</dt>
        <dd>{`${result.bar_count} ${result.timeframe} bars`}</dd>
      </div>
    </dl>
  );
}

/**
 * An amount in a pool's own currency, rounded as elsewhere. An option cannot carry the exact value as a
 * title, so an amount that rounds to nothing ("under 0.01 USDC") shows its exact text instead.
 */
function poolAmount(exact: string, quote: string): string {
  const shown = formatMoney(exact, quote);
  if (shown === null) {
    return "unavailable";
  }
  return shown.startsWith("under ") ? (quote === "" ? exact : `${exact} ${quote}`) : shown;
}

/** A pool as its venue, quote currency and interval, with its starting and final equity in that currency. */
function poolName(pool: ResearchPortfolio, index: number): string {
  const result = pool.result;
  const venue = pool.declared_order[0]?.venue ?? "venue not read";
  const quote = pool.quote ?? "";
  if (result === null) {
    return `Pool ${index + 1} · ${venue} · ${quote}`;
  }
  const start = poolAmount(result.starting_capital, quote);
  const end = poolAmount(result.final_equity, quote);
  return `Pool ${index + 1} · ${venue} · ${quote} · ${result.timeframe} · ${start} to ${end}`;
}

/**
 * A scored separately funded study: each pool is its own ledger, chosen one at a time and shown whole,
 * in its own quote currency. Nothing is converted, summed or moved between pools.
 */
function PoolResults({ pools }: { pools: ResearchPortfolio[] }): JSX.Element {
  const [pool, setPool] = useState(0);
  return (
    <>
      <p className="kbot-research__panel-note" data-testid="research-portfolio-pools-note">
        {POOLS_RESULT_NOTE}
      </p>
      <label className="kbot-research__field" htmlFor="kbot-research-portfolio-pool">
        <span className="kbot-research__field-label">Inspect pool</span>
        <select
          id="kbot-research-portfolio-pool"
          className="kbot-research__input"
          data-testid="research-portfolio-pool"
          value={pool}
          onChange={(event: ChangeEvent<HTMLSelectElement>) => setPool(Number(event.target.value))}
        >
          {pools.map((row, index) => (
            <option key={row.run_id ?? index} value={index}>
              {poolName(row, index)}
            </option>
          ))}
        </select>
      </label>
      <PortfolioResultView key={pool} portfolio={pools[pool]} pooled />
    </>
  );
}

/** The shared-capital result: labels, honesty, return, declared order, attempts and every refusal. */
function PortfolioResultView({ portfolio, pooled = false }: { portfolio: ResearchPortfolio; pooled?: boolean }): JSX.Element {
  if (portfolio.pools) {
    return (
      <div className="kbot-research__portfolio-result" data-testid="research-portfolio-study">
        <p className="kbot-research__panel-note kbot-research__portfolio-run-id" data-testid="research-portfolio-study-id">
          Study id <code>{portfolio.run_id}</code>. The same pools in the same order, each with the same packs,
          capital and data, over the same costs and window, give the same id.
        </p>
        <PoolResults key={portfolio.run_id} pools={portfolio.pools} />
      </div>
    );
  }
  const labels = portfolio.labels
    .map((label) => PORTFOLIO_LABEL_WORDS[label])
    .filter((label): label is string => label !== undefined);
  const result = portfolio.state === "succeeded" ? portfolio.result : null;
  return (
    <div className="kbot-research__portfolio-result" data-testid="research-portfolio-result">
      <ul className="kbot-research__batch-labels" aria-label="Result labels">
        {labels.map((label) => (
          <li key={label} className="kbot-research__batch-label" data-testid="research-portfolio-label">
            {label}
          </li>
        ))}
        <li className="kbot-research__batch-label" data-testid="research-portfolio-basis">
          {portfolio.basis === "backtest" ? "Backtest" : portfolio.basis}
        </li>
        {portfolio.label !== null ? (
          <li className="kbot-research__batch-label" data-testid="research-portfolio-run-label">
            {sentenceCase(portfolio.label)}
          </li>
        ) : null}
      </ul>
      <p className="kbot-research__result-honesty" data-testid="research-portfolio-honesty">
        {RESULT_HONESTY_COPY}
      </p>
      <ScoredModels values={portfolio.fill_models} />
      <p className="kbot-research__status" data-testid="research-portfolio-summary">
        {portfolioStateWords(portfolio)}
      </p>
      {portfolio.state === "failed" && portfolio.message !== null ? (
        <div className="kbot-research__sweep-note" data-testid="research-portfolio-refused">
          <span data-testid="research-portfolio-refused-words">{portfolio.message}</span>
          {portfolio.series !== null ? (
            <PortfolioSeriesTimes series={portfolio.series} testId="research-portfolio-refused-series" />
          ) : null}
          <SweepCodeDetails code={portfolio.code} testId="research-portfolio-refused-details" />
        </div>
      ) : null}
      {result !== null ? <PortfolioReturn portfolio={portfolio} result={result} pooled={pooled} /> : null}
      {portfolio.declared_order.length > 0 ? <PortfolioOrder portfolio={portfolio} /> : null}
      {result !== null ? <PortfolioAttemptsTable result={result} counts={portfolio.pack_counts} /> : null}
      {result !== null ? (
        <PortfolioRefusalsTable result={result} quote={portfolio.quote ?? ""} total={portfolio.refusal_count} />
      ) : null}
      {portfolio.run_id !== null && portfolio.pool_sizes ? (
        <p className="kbot-research__panel-note kbot-research__portfolio-run-id" data-testid="research-portfolio-study-id">
          Study id <code>{portfolio.run_id}</code>. The same pools in the same order, each with the same packs,
          capital and data, over the same costs and window, give the same id.
        </p>
      ) : portfolio.run_id !== null ? (
        <p className="kbot-research__panel-note kbot-research__portfolio-run-id" data-testid="research-portfolio-run-id">
          {pooled ? "Pool run id " : "Run id "}
          <code>{portfolio.run_id}</code>. The same packs in the same order, capital, costs, window and data
          give the same id.
        </p>
      ) : null}
    </div>
  );
}

type PortfolioLoad =
  | { status: "waiting"; progress: JobProgress | null }
  | { status: "loading" }
  | { status: "loaded"; portfolio: ResearchPortfolio }
  | { status: "unavailable" }
  | { status: "failed"; message: string };

type PortfolioPanelProps = {
  client: ResearchClient;
  revisionId: string | null;
  datasetPath: string;
  fromMs: string;
  toMs: string;
  feeBps: string;
  slippageBps: string;
};

/**
 * Shared-capital backtest (M30.8, KRELL-SIGNAL-20261010). Saved revisions,
 * each with its own dataset, run as one research.portfolio job against one
 * starting balance in the order listed here (decision 21). The result lists
 * the declared order, each pack's attempts, every entry the shared cash
 * could not fund, and the return against total starting capital. Every
 * figure is a simulated backtest, never market performance or live P&L.
 * With **Separate capital pools** (ADR 0713) each saved pool is its own
 * ledger in its own quote currency, shown one pool at a time and never summed.
 */
function PortfolioPanel({
  client,
  revisionId,
  datasetPath,
  fromMs,
  toMs,
  feeBps,
  slippageBps,
}: PortfolioPanelProps): JSX.Element {
  const [revision, setRevision] = useState(revisionId ?? "");
  const [dataset, setDataset] = useState(datasetPath);
  const [packs, setPacks] = useState<PortfolioPackRequest[]>([]);
  const [separate, setSeparate] = useState(false);
  const [pools, setPools] = useState<NonNullable<PortfolioRunRequest["pools"]>>([]);
  // What the last save or remove did, for the polite live region beside the saved pools.
  const [poolsNews, setPoolsNews] = useState("");
  const revisionField = useRef<HTMLInputElement>(null);
  const poolRemoveButtons = useRef(new Map<number, HTMLButtonElement>());
  // Where focus goes once a save or remove has painted: the control that had it is disabled or gone.
  const pendingFocus = useRef<{ kind: "revision" } | { kind: "remove"; index: number } | null>(null);
  const packCount = pools.reduce((total, pool) => total + pool.packs.length, packs.length);
  const maximum = separate ? MAX_POOL_PACKS : RESEARCH_PORTFOLIO_MAX_PACKS;
  const [capital, setCapital] = useState("10000");
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const submitInFlight = useRef(false);
  const [jobId, setJobId] = useState<string | null>(null);
  // The portfolio job the panel follows; a newer one or unmount stops the old poll.
  const followed = useRef<string | null>(null);
  const [load, setLoad] = useState<PortfolioLoad | null>(null);
  const [jobError, setJobError] = useState<{ code: string; message: string } | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);

  // The open revision and the setup's dataset fill the pack fields; either can be changed.
  useEffect(() => {
    if (revisionId) {
      setRevision(revisionId);
    }
  }, [revisionId]);
  useEffect(() => {
    setDataset(datasetPath);
  }, [datasetPath]);
  useEffect(
    () => () => {
      followed.current = null;
    },
    [],
  );
  useLayoutEffect(() => {
    const target = pendingFocus.current;
    if (target === null) {
      return;
    }
    pendingFocus.current = null;
    const element = target.kind === "remove" ? poolRemoveButtons.current.get(target.index) : revisionField.current;
    element?.focus();
  });

  const handleSavePool = (): void => {
    const capitalText = capital.trim();
    if (!PORTFOLIO_CAPITAL.test(capitalText)) {
      setFormError(PORTFOLIO_CAPITAL_ERROR);
      return;
    }
    setPools((previous) => [...previous, { packs, startingCapital: capitalText }]);
    setPacks([]);
    setFormError(null);
    // Save pool is disabled once its packs are saved: the next pool starts at the revision field.
    pendingFocus.current = { kind: "revision" };
    setPoolsNews(
      `Pool ${pools.length + 1} saved: ${packWords(packs.length)}, starting capital ${capitalText} in its quote ` +
        "currency. Add the next pool's packs, or run the study.",
    );
  };

  const handleRemovePool = (index: number): void => {
    const left = pools.length - 1;
    setPools((previous) => previous.filter((_, at) => at !== index));
    // The next pool's Remove takes the removed one's place; past the last pool, the one before it.
    pendingFocus.current = left > 0 ? { kind: "remove", index: Math.min(index, left - 1) } : { kind: "revision" };
    setPoolsNews(
      left > 0
        ? `Pool ${index + 1} removed. ${left} ${left === 1 ? "pool is" : "pools are"} saved, numbered from 1.`
        : `Pool ${index + 1} removed. No pools are saved.`,
    );
  };

  const handleAdd = (): void => {
    if (packCount >= maximum) {
      setFormError(packLimitWords(separate));
      return;
    }
    const revisionText = revision.trim();
    if (!PORTFOLIO_REVISION_ID.test(revisionText)) {
      setFormError(PORTFOLIO_REVISION_ERROR);
      return;
    }
    if (dataset.trim() === "") {
      setFormError(PORTFOLIO_DATASET_ERROR);
      return;
    }
    setFormError(null);
    setPacks((previous) => [...previous, { revisionId: revisionText, datasetPath: dataset.trim() }]);
  };

  const moveUp = (index: number): void => {
    setPacks((previous) => {
      const next = [...previous];
      [next[index - 1], next[index]] = [next[index], next[index - 1]];
      return next;
    });
  };

  const readPortfolio = async (id: string): Promise<void> => {
    const getPortfolio = client.getPortfolio;
    if (getPortfolio === undefined) {
      return;
    }
    setLoad({ status: "loading" });
    try {
      const portfolio = await getPortfolio.call(client, id);
      if (followed.current === id) {
        setLoad(portfolio === null ? { status: "unavailable" } : { status: "loaded", portfolio });
      }
    } catch (err) {
      if (followed.current === id) {
        setLoad({ status: "failed", message: errorText(err) });
      }
    }
  };

  const follow = (id: string): Promise<void> =>
    followMultiRunJob(client, id, {
      isFollowed: () => followed.current === id,
      // Still running: keep following it, with Cancel on offer.
      onWaiting: (progress) => setLoad({ status: "waiting", progress }),
      onEnded: async (snap) => {
        if (snap.state === "failed") {
          setJobError(snap.error ?? { code: "job_failed", message: "job failed" });
        }
        await readPortfolio(id);
      },
      onUnreadable: () => setLoad({ status: "failed", message: "the shared-capital job could not be read" }),
    });

  const handleRun = async (): Promise<void> => {
    const submitPortfolio = client.submitPortfolio;
    if (submitInFlight.current || submitPortfolio === undefined) {
      return;
    }
    if (packCount === 0) {
      setFormError("Add at least one pack to run a shared-capital backtest.");
      return;
    }
    const capitalText = capital.trim();
    if (packs.length && !PORTFOLIO_CAPITAL.test(capitalText)) {
      setFormError(PORTFOLIO_CAPITAL_ERROR);
      return;
    }
    const from = parseRequiredIntegerField(fromMs, PORTFOLIO_WINDOW_ERROR);
    const to = parseRequiredIntegerField(toMs, PORTFOLIO_WINDOW_ERROR);
    if (!from.ok || !to.ok || from.value < 0 || from.value > to.value) {
      setFormError(PORTFOLIO_WINDOW_ERROR);
      return;
    }
    const request: PortfolioRunRequest = { packs, startingCapital: capitalText, fromMs: from.value, toMs: to.value };
    if (separate) request.pools = packs.length ? [...pools, { packs, startingCapital: capitalText }] : pools;
    const fee = parseOptionalIntegerField(feeBps, "Fee basis points must be a nonnegative integer");
    if (!fee.ok || (fee.value !== undefined && fee.value < 0)) {
      setFormError("Fee basis points must be a nonnegative integer");
      return;
    }
    const slippage = parseOptionalIntegerField(slippageBps, SLIPPAGE_ERROR);
    if (!slippage.ok || (slippage.value !== undefined && slippage.value < 0)) {
      setFormError(SLIPPAGE_ERROR);
      return;
    }
    if (fee.value !== undefined) {
      request.feeBps = fee.value;
    }
    if (slippage.value !== undefined) {
      request.slippageBps = slippage.value;
    }
    setFormError(null);
    setJobError(null);
    setCancelError(null);
    submitInFlight.current = true;
    setSubmitting(true);
    try {
      const summary = await submitPortfolio.call(client, request);
      followed.current = summary.id;
      setJobId(summary.id);
      setLoad({ status: "waiting", progress: null });
      void follow(summary.id);
    } catch (err) {
      setJobError(
        err instanceof PortfolioRefused
          ? { code: err.code, message: err.message }
          : {
              code: "submit_failed",
              message: `Could not submit the shared-capital backtest (${errorText(err)}). Check the workstation is running.`,
            },
      );
    } finally {
      submitInFlight.current = false;
      setSubmitting(false);
    }
  };

  const handleCancel = async (): Promise<void> => {
    if (jobId === null) {
      return;
    }
    setCancelError(null);
    try {
      await client.cancelJob(jobId);
    } catch (err) {
      setCancelError(
        `Cancel failed: ${errorText(err)}. The backtest may still be running; check its state before you try again.`,
      );
    }
  };

  const waiting = load?.status === "waiting";
  // A failed job's words show once, in the result when it was read, else here.
  const showJobError = jobError !== null && !(load?.status === "loaded" && load.portfolio.state === "failed");
  return (
    <section
      className="kbot-research__panel kbot-research__portfolio"
      data-testid="research-portfolio"
      aria-labelledby="kbot-research-portfolio-title"
    >
      <h2 className="kbot-research__panel-title" id="kbot-research-portfolio-title">
        {PORTFOLIO_TITLE}
      </h2>
      <label className="kbot-research__confirm" htmlFor="kbot-research-portfolio-pools">
        <input
          id="kbot-research-portfolio-pools"
          type="checkbox"
          data-testid="research-portfolio-pools-toggle"
          aria-describedby="kbot-research-portfolio-pools-hint"
          checked={separate}
          disabled={pools.length > 0 || packs.length > RESEARCH_PORTFOLIO_MAX_PACKS}
          onChange={(event: ChangeEvent<HTMLInputElement>) => {
            // The limit the form quoted no longer applies once the mode changes.
            setFormError((current) => (current === packLimitWords(separate) ? null : current));
            setPoolsNews("");
            setSeparate(event.target.checked);
          }}
        />
        <span className="kbot-research__confirm-copy">
          <span className="kbot-research__confirm-title">Separate capital pools</span>
        </span>
      </label>
      <p className="kbot-research__hint" id="kbot-research-portfolio-pools-hint" data-testid="research-portfolio-pools-hint">
        {POOLS_TOGGLE_NOTE}
        {pools.length > 0
          ? ` ${POOLS_TOGGLE_LOCKED_BY_POOLS}`
          : packs.length > RESEARCH_PORTFOLIO_MAX_PACKS
            ? ` ${POOLS_TOGGLE_LOCKED_BY_PACKS}`
            : null}
      </p>
      <p className="kbot-research__panel-note">{separate ? POOLS_NOTE : PORTFOLIO_NOTE}</p>
      {separate ? (
        <p className="kbot-research__hint" role="status" aria-live="polite" data-testid="research-portfolio-pools-status">
          {poolsNews}
        </p>
      ) : null}
      {pools.length > 0 ? (
        <ol className="kbot-research__batch-draft" aria-label="Saved pools" data-testid="research-portfolio-pools">
          {pools.map((pool, index) => (
            <li
              key={`${index}-${pool.startingCapital}-${pool.packs.length}`}
              className="kbot-research__batch-draft-item"
              data-testid={`research-portfolio-saved-pool-${index}`}
            >
              <span className="kbot-research__batch-draft-text">
                <span className="kbot-research__portfolio-pack-name">{`Pool ${index + 1}`}</span>
                <span>{`Starting capital ${pool.startingCapital}, in this pool's quote currency`}</span>
                <span className="kbot-research__batch-draft-dataset">
                  {pool.packs.map((item) => `revision ${item.revisionId.slice(0, 12)}…`).join(", ")}
                </span>
              </span>
              <span className="kbot-research__portfolio-draft-actions">
                <button
                  type="button"
                  className="kbot-research__action"
                  aria-label={`Remove pool ${index + 1}`}
                  ref={(element) => {
                    if (element === null) {
                      poolRemoveButtons.current.delete(index);
                    } else {
                      poolRemoveButtons.current.set(index, element);
                    }
                  }}
                  onClick={() => handleRemovePool(index)}
                >
                  Remove
                </button>
              </span>
            </li>
          ))}
        </ol>
      ) : null}
      <p className="kbot-research__panel-note" data-testid="research-portfolio-basis-note">
        {PORTFOLIO_BASIS}
      </p>
      <div className="kbot-research__portfolio-fields">
        <label className="kbot-research__field" htmlFor="kbot-research-portfolio-revision">
          <span className="kbot-research__field-label">Saved revision</span>
          <input
            id="kbot-research-portfolio-revision"
            ref={revisionField}
            className="kbot-research__input"
            type="text"
            value={revision}
            onChange={(event: ChangeEvent<HTMLInputElement>) => setRevision(event.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
        </label>
        <label className="kbot-research__field" htmlFor="kbot-research-portfolio-dataset">
          <span className="kbot-research__field-label">This pack&apos;s data (CSV path)</span>
          <input
            id="kbot-research-portfolio-dataset"
            className="kbot-research__input"
            type="text"
            value={dataset}
            onChange={(event: ChangeEvent<HTMLInputElement>) => setDataset(event.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
        </label>
      </div>
      {packs.length === 0 ? (
        <p className="kbot-research__hint" data-testid="research-portfolio-empty">
          {PORTFOLIO_EMPTY_COPY}
        </p>
      ) : (
        <>
          <p className="kbot-research__panel-note" data-testid="research-portfolio-draft-rule">
            {PORTFOLIO_ORDER_RULE}
          </p>
          <ol className="kbot-research__batch-draft" data-testid="research-portfolio-draft" aria-label="Packs in order">
            {packs.map((pack, index) => (
              <li
                key={`${index}-${pack.revisionId}-${pack.datasetPath}`}
                className="kbot-research__batch-draft-item"
                data-testid={`research-portfolio-draft-${index}`}
              >
                <span className="kbot-research__batch-draft-text">
                  <span title={pack.revisionId}>{`${index + 1}. revision ${pack.revisionId.slice(0, 12)}…`}</span>
                  <span className="kbot-research__batch-draft-dataset">{pack.datasetPath}</span>
                </span>
                <span className="kbot-research__portfolio-draft-actions">
                  {index > 0 ? (
                    <button
                      type="button"
                      className="kbot-research__action"
                      aria-label={`Move pack ${index + 1} up`}
                      onClick={() => moveUp(index)}
                    >
                      Move up
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="kbot-research__action"
                    aria-label={`Remove pack ${index + 1}`}
                    onClick={() => setPacks((previous) => previous.filter((_, at) => at !== index))}
                  >
                    Remove
                  </button>
                </span>
              </li>
            ))}
          </ol>
        </>
      )}
      <label className="kbot-research__field" htmlFor="kbot-research-portfolio-capital">
        <span className="kbot-research__field-label">
          {separate ? "Pool starting capital, in this pool's quote currency" : "Total starting capital"}
        </span>
        <input
          id="kbot-research-portfolio-capital"
          className="kbot-research__input"
          type="text"
          inputMode="decimal"
          value={capital}
          onChange={(event: ChangeEvent<HTMLInputElement>) => setCapital(event.target.value)}
          autoComplete="off"
        />
      </label>
      <div className="kbot-research__runbar kbot-research__batch-actions">
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-portfolio-add"
          onClick={handleAdd}
        >
          Add this pack
        </button>
        {separate ? (
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-portfolio-save-pool"
            disabled={packs.length === 0}
            onClick={handleSavePool}
          >
            Save pool
          </button>
        ) : null}
        <button
          type="button"
          className="kbot-research__action"
          data-testid="research-portfolio-run"
          aria-busy={submitting}
          disabled={submitting}
          onClick={() => {
            void handleRun();
          }}
        >
          {submitting
            ? PORTFOLIO_SUBMIT_BUSY_LABEL
            : separate
              ? `Run separately funded pools (${packCount} of ${MAX_POOL_PACKS} packs)`
              : `Run shared-capital backtest (${packs.length} of ${RESEARCH_PORTFOLIO_MAX_PACKS} packs)`}
        </button>
        {jobId !== null && waiting ? (
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-portfolio-cancel"
            onClick={() => {
              void handleCancel();
            }}
          >
            Cancel shared-capital backtest
          </button>
        ) : null}
        {jobId !== null ? (
          <p className="kbot-research__job" data-testid="research-portfolio-job-id">
            <b>shared-capital job</b> {jobId}
          </p>
        ) : null}
      </div>
      {formError !== null ? (
        <p className="kbot-research__error" role="alert" data-testid="research-portfolio-error">
          {formError}
        </p>
      ) : null}
      {cancelError !== null ? (
        <p className="kbot-research__error" role="alert" data-testid="research-portfolio-cancel-error">
          {cancelError}
        </p>
      ) : null}
      {showJobError && jobError !== null ? (
        <div className="kbot-research__error" role="alert" data-testid="research-portfolio-job-error">
          <span data-testid="research-portfolio-job-error-words">{jobError.message}</span>
          <SweepCodeDetails code={jobError.code} testId="research-portfolio-job-error-details" />
        </div>
      ) : null}
      {load?.status === "waiting" || load?.status === "loading" ? (
        <p className="kbot-research__status" data-testid="research-portfolio-status" aria-live="polite">
          <span className="kbot-research__status-dot" aria-hidden="true" />
          {load.status === "waiting" ? describePortfolioProgress(load.progress) : PORTFOLIO_LOADING_LABEL}
        </p>
      ) : null}
      {load?.status === "unavailable" ? (
        <p className="kbot-research__status" data-testid="research-portfolio-unavailable">
          This shared-capital backtest has no record.
        </p>
      ) : null}
      {load?.status === "failed" ? (
        <>
          <p className="kbot-research__error" role="alert" data-testid="research-portfolio-read-error">
            Reading the shared-capital result failed ({load.message}). Use Load shared-capital result to try again.
          </p>
          {jobId !== null ? (
            <button
              type="button"
              className="kbot-research__action"
              data-testid="research-portfolio-load"
              onClick={() => {
                void readPortfolio(jobId);
              }}
            >
              Load shared-capital result
            </button>
          ) : null}
        </>
      ) : null}
      {load?.status === "loaded" ? <PortfolioResultView portfolio={load.portfolio} /> : null}
    </section>
  );
}

// ---- M31.7 · Fetch public candle history -----------------------------------
//
// Decision 19: a web job the user starts, limited to the public candle hosts
// the scheduled tick already contacts and research accepts, disclosed in
// docs/telemetry.md. The form posts one `data.fetch_history` job, waits for
// it, and offers the stored content-addressed dataset as the research data.
// Nothing is asked of the workstation until Fetch is pressed.

const HISTORY_TITLE = "Fetch public candles";
const HISTORY_SUMMARY = "Public market data · only when you press Fetch";
const HISTORY_NOTE =
  "Store the closed candles of one market and window on this computer, then use them as research data. " +
  "Only closed bars are stored, never the bar still forming.";
const HISTORY_POLL_MS = 250;
const HISTORY_JOB_KIND = "data.fetch_history";
const HISTORY_CORRELATION_ID = "research-history";
const HISTORY_TERMINAL_STATES: ReadonlySet<string> = new Set(["succeeded", "failed", "cancelled", "interrupted"]);
const HISTORY_TIMEFRAMES: readonly string[] = ["1h", "4h", "1d"];

type HistoryVenue = { venue: string; label: string; host: string; example: string; reach: string };

/** The venues the tick already fetches and research accepts, with the public host each request goes to. */
const HISTORY_VENUES: ReadonlyArray<HistoryVenue> = [
  {
    venue: "kraken",
    label: "Kraken",
    host: "api.kraken.com",
    example: "XBTUSD",
    reach: "Kraken serves only its latest 720 bars.",
  },
  {
    venue: "coinbase",
    label: "Coinbase",
    host: "api.coinbase.com",
    example: "BTC-USD",
    reach: "Coinbase is asked for at most 300 bars a request.",
  },
];

const HISTORY_DAY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const HISTORY_DAY_MS = 86_400_000;

/** Midnight UTC of a `YYYY-MM-DD` field, or `null`. */
function historyDayStartMs(text: string): number | null {
  const match = HISTORY_DAY_RE.exec(text);
  if (!match) {
    return null;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const ms = Date.UTC(year, month - 1, day);
  const check = new Date(ms);
  if (check.getUTCFullYear() !== year || check.getUTCMonth() !== month - 1 || check.getUTCDate() !== day) {
    return null;
  }
  return ms;
}

type HistoryDataset = {
  datasetId: string;
  datasetCsv: string;
  host: string;
  rows: number | null;
};

type HistoryFailure = { message: string; code: string | null };

type HistoryState =
  | { status: "idle" }
  | { status: "submitting" }
  | { status: "waiting"; jobId: string; host: string }
  | { status: "reading"; jobId: string }
  | { status: "stored"; jobId: string; dataset: HistoryDataset; coverage: ResearchCoverage | null }
  | { status: "cancelled" }
  | { status: "failed"; failure: HistoryFailure };

async function historyCall(path: string, init?: RequestInit): Promise<{ status: number; body: unknown }> {
  const response = await fetch(path, { credentials: "include", ...init });
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  return { status: response.status, body };
}

function historyPost(path: string, body: Record<string, unknown>): Promise<{ status: number; body: unknown }> {
  return historyCall(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
    body: JSON.stringify(body),
  });
}

function historyRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** A refusal or job error in the server's own words; the code goes under Details. */
function historyFailure(value: unknown, fallback: string): HistoryFailure {
  const record = historyRecord(value);
  const message = record !== null && typeof record.message === "string" && record.message ? record.message : fallback;
  const code = record !== null && typeof record.code === "string" && record.code ? record.code : null;
  return { message, code };
}

function readHistoryDataset(value: unknown): HistoryDataset | null {
  const record = historyRecord(value);
  if (
    record === null ||
    typeof record.dataset_id !== "string" ||
    typeof record.dataset_csv !== "string" ||
    typeof record.host !== "string" ||
    record.dataset_id === "" ||
    record.dataset_csv === ""
  ) {
    return null;
  }
  const rows = typeof record.rows === "number" && Number.isSafeInteger(record.rows) ? record.rows : null;
  return { datasetId: record.dataset_id, datasetCsv: record.dataset_csv, host: record.host, rows };
}

/** What was stored, in words: the bar count when the store names it. */
function historyStoredWords(dataset: HistoryDataset): string {
  if (dataset.rows === null) {
    return `Stored the closed bars from ${dataset.host}.`;
  }
  return `Stored ${dataset.rows} closed ${dataset.rows === 1 ? "bar" : "bars"} from ${dataset.host}.`;
}

function historyWait(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

// The fetch form owns its fields and polling. Its one prop is a state setter,
// so edits to the backtest setup around it do not render it again.
const HistoryFetchPanel = memo(function HistoryFetchPanel({
  onUseDataset,
}: { onUseDataset: (path: string) => void }): JSX.Element {
  const [venue, setVenue] = useState(HISTORY_VENUES[0].venue);
  const [pair, setPair] = useState("");
  const [timeframe, setTimeframe] = useState(HISTORY_TIMEFRAMES[0]);
  const [firstDay, setFirstDay] = useState("");
  const [lastDay, setLastDay] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [state, setState] = useState<HistoryState>({ status: "idle" });
  const [used, setUsed] = useState(false);
  // Each fetch gets a token; a newer fetch or an unmount ends an older one's polling.
  const runRef = useRef(0);

  useEffect(() => {
    return () => {
      runRef.current += 1;
    };
  }, []);

  const chosen = HISTORY_VENUES.find((v) => v.venue === venue) ?? HISTORY_VENUES[0];
  const busy = state.status === "submitting" || state.status === "waiting" || state.status === "reading";

  const follow = async (run: number, jobId: string, host: string): Promise<void> => {
    setState({ status: "waiting", jobId, host });
    for (;;) {
      if (runRef.current !== run) {
        return;
      }
      let snap: { status: number; body: unknown };
      try {
        snap = await historyCall(`/api/v1/jobs/${encodeURIComponent(jobId)}`);
      } catch {
        snap = { status: 0, body: null };
      }
      if (runRef.current !== run) {
        return;
      }
      const job = historyRecord(snap.body);
      const jobState = snap.status === 200 && job !== null && typeof job.state === "string" ? job.state : null;
      if (jobState === null) {
        setState({ status: "failed", failure: { message: "Reading the fetch job failed. Try again.", code: null } });
        return;
      }
      if (HISTORY_TERMINAL_STATES.has(jobState)) {
        if (jobState === "cancelled") {
          setState({ status: "cancelled" });
          return;
        }
        if (jobState !== "succeeded") {
          setState({
            status: "failed",
            failure: historyFailure(job?.error, "The fetch did not finish. Nothing was added to your datasets."),
          });
          return;
        }
        break;
      }
      await historyWait(HISTORY_POLL_MS);
    }
    setState({ status: "reading", jobId });
    const base = `/api/v1/jobs/${encodeURIComponent(jobId)}`;
    let dataset: HistoryDataset | null = null;
    let coverage: ResearchCoverage | null = null;
    try {
      const [datasetRead, coverageRead] = await Promise.all([
        historyCall(`${base}/dataset`),
        historyCall(`${base}/coverage`),
      ]);
      dataset = datasetRead.status === 200 ? readHistoryDataset(datasetRead.body) : null;
      coverage = coverageRead.status === 200 ? readResearchCoverage(coverageRead.body) : null;
    } catch {
      dataset = null;
    }
    if (runRef.current !== run) {
      return;
    }
    if (dataset === null) {
      setState({
        status: "failed",
        failure: { message: "The fetch finished, but its dataset could not be read. Try again.", code: null },
      });
      return;
    }
    setState({ status: "stored", jobId, dataset, coverage });
  };

  const handleFetch = async (): Promise<void> => {
    const symbol = pair.trim().toUpperCase();
    if (symbol === "") {
      setFormError(`Enter the market symbol, like ${chosen.example}.`);
      return;
    }
    const first = historyDayStartMs(firstDay);
    const last = historyDayStartMs(lastDay);
    if (first === null || last === null || first > last) {
      setFormError("Pick a first and a last day, the first on or before the last.");
      return;
    }
    setFormError(null);
    setUsed(false);
    runRef.current += 1;
    const run = runRef.current;
    setState({ status: "submitting" });
    let posted: { status: number; body: unknown };
    try {
      posted = await historyPost("/api/v1/data/jobs", {
        kind: HISTORY_JOB_KIND,
        correlation_id: HISTORY_CORRELATION_ID,
        venue: chosen.venue,
        pair: symbol,
        timeframe,
        from_ms: first,
        to_ms: last + HISTORY_DAY_MS - 1,
      });
    } catch {
      posted = { status: 0, body: null };
    }
    if (runRef.current !== run) {
      return;
    }
    const job = historyRecord(posted.body);
    if (posted.status !== 200 || job === null || typeof job.id !== "string" || job.id === "") {
      setState({
        status: "failed",
        failure:
          posted.status === 0
            ? { message: "The workstation did not answer. Nothing was fetched.", code: null }
            : historyFailure(posted.body, `The fetch was refused (${posted.status}). Nothing was fetched.`),
      });
      return;
    }
    await follow(run, job.id, chosen.host);
  };

  const handleCancel = async (jobId: string): Promise<void> => {
    try {
      await historyPost(`/api/v1/jobs/${encodeURIComponent(jobId)}/cancel`, {});
    } catch {
      // The job's own state says whether the cancel landed; polling reads it.
    }
  };

  return (
    <section className="kbot-research__history" data-testid="research-history-fetch">
      <DisclosureSection
        bare
        title={HISTORY_TITLE}
        summary={HISTORY_SUMMARY}
        forceOpen={state.status !== "idle" || formError !== null}
        data-testid="research-history-fetch-disclosure"
      >
        <p className="kbot-research__panel-note">{HISTORY_NOTE}</p>
        <div className="kbot-research__window-ms">
          <label className="kbot-research__field" htmlFor="kbot-research-history-venue">
            <span className="kbot-research__field-label">Exchange</span>
            <select
              id="kbot-research-history-venue"
              className="kbot-research__input"
              value={venue}
              disabled={busy}
              onChange={(event: ChangeEvent<HTMLSelectElement>) => setVenue(event.target.value)}
            >
              {HISTORY_VENUES.map((option) => (
                <option key={option.venue} value={option.venue}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label className="kbot-research__field" htmlFor="kbot-research-history-pair">
            <span className="kbot-research__field-label">Market symbol</span>
            <input
              id="kbot-research-history-pair"
              className="kbot-research__input"
              type="text"
              value={pair}
              placeholder={chosen.example}
              disabled={busy}
              onChange={(event: ChangeEvent<HTMLInputElement>) => setPair(event.target.value)}
              autoComplete="off"
              spellCheck={false}
            />
          </label>
        </div>
        <label className="kbot-research__field" htmlFor="kbot-research-history-timeframe">
          <span className="kbot-research__field-label">Bar interval</span>
          <select
            id="kbot-research-history-timeframe"
            className="kbot-research__input"
            value={timeframe}
            disabled={busy}
            onChange={(event: ChangeEvent<HTMLSelectElement>) => setTimeframe(event.target.value)}
          >
            {HISTORY_TIMEFRAMES.map((tf) => (
              <option key={tf} value={tf}>
                {tf}
              </option>
            ))}
          </select>
        </label>
        <div className="kbot-research__window-ms">
          <label className="kbot-research__field" htmlFor="kbot-research-history-first">
            <span className="kbot-research__field-label">First day (UTC)</span>
            <input
              id="kbot-research-history-first"
              className="kbot-research__input"
              type="date"
              value={firstDay}
              disabled={busy}
              onChange={(event: ChangeEvent<HTMLInputElement>) => setFirstDay(event.target.value)}
            />
          </label>
          <label className="kbot-research__field" htmlFor="kbot-research-history-last">
            <span className="kbot-research__field-label">Last day (UTC)</span>
            <input
              id="kbot-research-history-last"
              className="kbot-research__input"
              type="date"
              value={lastDay}
              disabled={busy}
              onChange={(event: ChangeEvent<HTMLInputElement>) => setLastDay(event.target.value)}
            />
          </label>
        </div>
        <p className="kbot-research__hint" data-testid="research-history-host">
          {`Fetch asks ${chosen.host} for public ${chosen.label} candles. ${chosen.reach} `}
          No keys or account details are sent.
        </p>
        <div className="kbot-research__runbar">
          <button
            type="button"
            className="kbot-research__action"
            data-testid="research-history-fetch-start"
            aria-busy={busy}
            disabled={busy}
            onClick={() => {
              void handleFetch();
            }}
          >
            {busy ? "Fetching…" : "Fetch candles"}
          </button>
          {state.status === "waiting" ? (
            <button
              type="button"
              className="kbot-research__action"
              data-testid="research-history-cancel"
              onClick={() => {
                void handleCancel(state.jobId);
              }}
            >
              Cancel fetch
            </button>
          ) : null}
        </div>
        {formError !== null ? (
          <p className="kbot-research__error" role="alert" data-testid="research-history-form-error">
            {formError}
          </p>
        ) : null}
        {state.status === "waiting" || state.status === "reading" ? (
          <p className="kbot-research__status" data-testid="research-history-status" aria-live="polite">
            <span className="kbot-research__status-dot" aria-hidden="true" />
            {state.status === "waiting" ? `Fetching from ${state.host}…` : "Reading the stored dataset…"}
          </p>
        ) : null}
        {state.status === "cancelled" ? (
          <p className="kbot-research__status" data-testid="research-history-cancelled">
            Fetch cancelled. Nothing was added to your datasets.
          </p>
        ) : null}
        {state.status === "failed" ? (
          <>
            <p className="kbot-research__error" role="alert" data-testid="research-history-error">
              {state.failure.message}
            </p>
            {state.failure.code !== null ? (
              <SweepCodeDetails code={state.failure.code} testId="research-history-error-code" />
            ) : null}
          </>
        ) : null}
        {state.status === "stored" ? (
          <div className="kbot-research__sweep-result" data-testid="research-history-result">
            <p className="kbot-research__sweep-best" data-testid="research-history-stored">
              {historyStoredWords(state.dataset)}
            </p>
            <p className="kbot-research__hint">
              Dataset id{" "}
              <code className="kbot-research__result-context-value" data-testid="research-history-dataset-id">
                {state.dataset.datasetId}
              </code>
            </p>
            <p className="kbot-research__hint" data-testid="research-history-coverage">
              {state.coverage === null ? "Coverage unavailable." : researchCoverageLine(state.coverage)}
            </p>
            <div className="kbot-research__runbar">
              <button
                type="button"
                className="kbot-research__action"
                data-testid="research-history-use"
                onClick={() => {
                  onUseDataset(state.dataset.datasetCsv);
                  setUsed(true);
                }}
              >
                Use as research data
              </button>
              {used ? (
                <span className="kbot-research__hint" data-testid="research-history-used" aria-live="polite">
                  Set as the dataset for the next run.
                </span>
              ) : null}
            </div>
          </div>
        ) : null}
      </DisclosureSection>
    </section>
  );
});

// ---- end M31.7 ---------------------------------------------------------------
