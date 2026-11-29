import { getCsrf } from "../../session";
import { adaptLeftInPlace, type PaperLeftInPlace } from "../paper/leftInPlace";

/**
 * Closed-shape body from ``GET /api/v1/portfolio/history``.
 * Series and cards quote journal + paper fills; empty when evidence
 * is missing — never fabricated sample bots or flat zero equity.
 */

export type PortfolioPnlPoint = {
  ts_ms: number;
  value: string;
};

export type PortfolioEquityPoint = {
  ts_ms: number;
  value: string;
};

export type PortfolioDeployment = {
  venue: string;
  pair: string;
  pack_id: string;
  mode: string;
  status: string;
  starting_cash: string | null;
  fills_total: number;
  first_ts_ms: number;
  last_ts_ms: number;
  last_pnl: string | null;
  pnl: PortfolioPnlPoint[];
  /** What a stopped paper run left in place; null (or absent) when nothing is left. */
  left_in_place?: PaperLeftInPlace | null;
};

export type PortfolioHistory = {
  schema_version: string;
  /**
   * The one currency's total equity while exactly one exists; empty with
   * several (a sum of USD and USDT means nothing) or none.
   */
  equity: PortfolioEquityPoint[];
  /**
   * Total equity per quote currency (``{"USD": [...], "USDT": [...]}``),
   * each counted from its runs' starting cash. Absent when no paper run has
   * a known starting cash.
   */
  equity_by_quote?: Record<string, PortfolioEquityPoint[]>;
  /**
   * Per currency, the times its total stepped up because a new run's
   * starting cash joined it after it began: not a gain. Absent when none.
   */
  equity_new_runs_by_quote?: Record<string, number[]>;
  deployments: PortfolioDeployment[];
};

export type PortfolioClient = {
  getHistory(): Promise<PortfolioHistory>;
};

function str(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function num(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function adaptPnlPoint(raw: unknown): PortfolioPnlPoint | null {
  if (raw === null || typeof raw !== "object") {
    return null;
  }
  const row = raw as Record<string, unknown>;
  const ts =
    typeof row.ts_ms === "number" && Number.isFinite(row.ts_ms)
      ? row.ts_ms
      : null;
  const value = typeof row.value === "string" ? row.value : null;
  if (ts === null || value === null) {
    return null;
  }
  return { ts_ms: ts, value };
}

function adaptDeployment(raw: unknown): PortfolioDeployment {
  const row = (raw ?? {}) as Record<string, unknown>;
  const pnlRaw = Array.isArray(row.pnl) ? row.pnl : [];
  const pnl: PortfolioPnlPoint[] = [];
  for (const item of pnlRaw) {
    const point = adaptPnlPoint(item);
    if (point !== null) {
      pnl.push(point);
    }
  }
  const starting =
    typeof row.starting_cash === "string"
      ? row.starting_cash
      : row.starting_cash === null
        ? null
        : null;
  const lastPnl =
    typeof row.last_pnl === "string"
      ? row.last_pnl
      : row.last_pnl === null
        ? null
        : null;
  return {
    venue: str(row.venue),
    pair: str(row.pair),
    pack_id: str(row.pack_id),
    mode: str(row.mode, "paper"),
    status: str(row.status, "closed"),
    starting_cash: starting,
    fills_total: num(row.fills_total),
    first_ts_ms: num(row.first_ts_ms),
    last_ts_ms: num(row.last_ts_ms),
    last_pnl: lastPnl,
    pnl,
    left_in_place: adaptLeftInPlace(row.left_in_place),
  };
}

function adaptEquitySeries(raw: unknown): PortfolioEquityPoint[] {
  if (!Array.isArray(raw)) {
    throw new Error("portfolio equity series malformed");
  }
  const series: PortfolioEquityPoint[] = [];
  for (const item of raw) {
    const point = adaptPnlPoint(item);
    if (point === null) {
      throw new Error("portfolio equity point malformed");
    }
    series.push(point);
  }
  return series;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function adaptHistory(raw: Record<string, unknown>): PortfolioHistory {
  const hasEquity = Array.isArray(raw.equity);
  const hasByQuote = isRecord(raw.equity_by_quote);
  if ((!hasEquity && !hasByQuote) || !Array.isArray(raw.deployments)) {
    throw new Error("portfolio history body missing series arrays");
  }
  const history: PortfolioHistory = {
    schema_version: str(raw.schema_version, "1"),
    equity: hasEquity ? adaptEquitySeries(raw.equity) : [],
    deployments: raw.deployments.map(adaptDeployment),
  };
  if (isRecord(raw.equity_by_quote)) {
    const byQuote: Record<string, PortfolioEquityPoint[]> = {};
    for (const [quote, series] of Object.entries(raw.equity_by_quote)) {
      if (quote.trim() === "") {
        throw new Error("portfolio equity currency malformed");
      }
      byQuote[quote] = adaptEquitySeries(series);
    }
    history.equity_by_quote = byQuote;
  }
  if (isRecord(raw.equity_new_runs_by_quote)) {
    // Labels only, never drawn: keep the finite times and drop anything else.
    const newRuns: Record<string, number[]> = {};
    for (const [quote, times] of Object.entries(raw.equity_new_runs_by_quote)) {
      const kept = Array.isArray(times)
        ? times.filter((ts): ts is number => typeof ts === "number" && Number.isFinite(ts))
        : [];
      if (quote.trim() !== "" && kept.length > 0) {
        newRuns[quote] = kept;
      }
    }
    history.equity_new_runs_by_quote = newRuns;
  }
  return history;
}

/**
 * GET ``/api/v1/portfolio/history``: cross-deployment equity + cards.
 * Same authenticated GET envelope as paper reads; no retry.
 */
export async function getPortfolioHistory(): Promise<PortfolioHistory> {
  const response = await fetch("/api/v1/portfolio/history", {
    method: "GET",
    credentials: "include",
    headers: {
      "X-Krellbot-CSRF": getCsrf(),
    },
  });
  if (!response.ok) {
    throw new Error(`portfolio history failed: ${response.status}`);
  }
  const raw = (await response.json()) as Record<string, unknown>;
  return adaptHistory(raw);
}

export function createPortfolioHttpClient(): PortfolioClient {
  return {
    getHistory(): Promise<PortfolioHistory> {
      return getPortfolioHistory();
    },
  };
}
