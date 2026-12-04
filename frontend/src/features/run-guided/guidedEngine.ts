/**
 * The two engine calls Guided makes beyond the paper client (M39.13), both
 * on existing routes with the loopback session (cookie + CSRF header), as
 * the Advanced panel and the first-run wizard make them:
 *
 * - `risk.set_daily_loss_limit` through `POST /api/v1/commands`, sent once
 *   after a confirmed arm when the person chose a limit (`paper.arm` takes
 *   none). Never retried.
 * - the armed run's timeframe from `GET /api/v1/paper/assumptions`.
 *
 * And one the person starts on the market step (M46.A8): "Load price data"
 * posts one `data.fetch_history` job through `POST /api/v1/data/jobs` for a
 * market with no scheduled prices, follows it on `GET /api/v1/jobs/{id}`,
 * and reads what it stored from `GET /api/v1/jobs/{id}/dataset`. It asks
 * only the public candle host the scheduled tick reads that venue from, and
 * only when pressed.
 */
import { getCsrf } from "../../session";
import type { PaperCommandResult, PaperStatusSelect } from "../paper/client";
import type { GuidedMarket } from "./guidedSteps";

export type SetDailyLossLimit = (venue: string, pair: string, pct: string) => Promise<PaperCommandResult>;

export type LoadTimeframe = (select: PaperStatusSelect) => Promise<string | null>;

export const setDailyLossLimit: SetDailyLossLimit = async (venue, pair, pct) => {
  const response = await fetch("/api/v1/commands", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify({
      schema_version: "1",
      command: "risk.set_daily_loss_limit",
      payload: { venue, pair, pct },
    }),
  });
  if (!response.ok) {
    throw new Error(`risk.set_daily_loss_limit failed: ${response.status}`);
  }
  return (await response.json()) as PaperCommandResult;
};

/** The armed record's pack timeframe, or null when the engine gives none. */
export const loadTimeframe: LoadTimeframe = async (select) => {
  const params = new URLSearchParams({ venue: select.venue, pair: select.pair });
  const response = await fetch(`/api/v1/paper/assumptions?${params.toString()}`, {
    method: "GET",
    credentials: "include",
    headers: { "X-Krellbot-CSRF": getCsrf() },
  });
  if (!response.ok) {
    throw new Error(`paper assumptions failed: ${response.status}`);
  }
  const body = (await response.json()) as { timeframe?: unknown };
  return typeof body.timeframe === "string" && body.timeframe !== "" ? body.timeframe : null;
};

/** The public candle host for each venue `data.fetch_history` serves; the scheduled tick reads the same one. */
export const PRICE_DATA_HOSTS: Readonly<Record<string, string>> = {
  kraken: "api.kraken.com",
  coinbase: "api.coinbase.com",
};

/** Timeframes `data.fetch_history` serves, with each bar's length. */
const PRICE_DATA_TIMEFRAME_MS: Readonly<Record<string, number>> = {
  "1h": 3_600_000,
  "4h": 14_400_000,
  "1d": 86_400_000,
};

/** How many recent closed bars "Load price data" asks for. */
export const PRICE_DATA_BARS = 100;

const PRICE_DATA_POLL_MS = 250;
const PRICE_DATA_TERMINAL_STATES: ReadonlySet<string> = new Set(["succeeded", "failed", "cancelled", "interrupted"]);

/** What a price data load came to. */
export type PriceDataOutcome =
  | { status: "stored"; rows: number | null; host: string }
  | { status: "failed"; message: string };

export type LoadPriceData = (market: GuidedMarket, timeframe: string) => Promise<PriceDataOutcome>;

/** True when "Load price data" can fetch this market's candles: a venue and timeframe the fetch serves. */
export function canLoadPriceData(market: GuidedMarket, timeframe: string): boolean {
  return market.venue in PRICE_DATA_HOSTS && timeframe in PRICE_DATA_TIMEFRAME_MS;
}

async function priceDataCall(path: string, init?: RequestInit): Promise<{ status: number; body: unknown }> {
  const response = await fetch(path, {
    credentials: "include",
    ...init,
    headers: { "X-Krellbot-CSRF": getCsrf(), ...(init?.headers ?? {}) },
  });
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  return { status: response.status, body };
}

function priceDataRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** The server's own words for a refusal or a failed job, or `fallback`. */
function priceDataMessage(value: unknown, fallback: string): string {
  const record = priceDataRecord(value);
  return record !== null && typeof record.message === "string" && record.message !== "" ? record.message : fallback;
}

function priceDataWait(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

/** Fetch the market's last `PRICE_DATA_BARS` closed bars as one `data.fetch_history` job, and say what was stored. */
export const loadPriceData: LoadPriceData = async (market, timeframe) => {
  const barMs = PRICE_DATA_TIMEFRAME_MS[timeframe];
  const host = PRICE_DATA_HOSTS[market.venue];
  if (barMs === undefined || host === undefined) {
    return { status: "failed", message: "Krellbot can't load prices for this market here." };
  }
  const now = Date.now();
  let posted: { status: number; body: unknown };
  try {
    posted = await priceDataCall("/api/v1/data/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        kind: "data.fetch_history",
        correlation_id: "guided-price-data",
        venue: market.venue,
        pair: market.pair,
        timeframe,
        from_ms: now - PRICE_DATA_BARS * barMs,
        to_ms: now,
      }),
    });
  } catch {
    return { status: "failed", message: "The workstation did not answer. Nothing was loaded." };
  }
  const job = priceDataRecord(posted.body);
  const jobId = job !== null && typeof job.id === "string" ? job.id : "";
  if (posted.status !== 200 || jobId === "") {
    return {
      status: "failed",
      message: priceDataMessage(posted.body, `The load was refused (${posted.status}). Nothing was loaded.`),
    };
  }
  const base = `/api/v1/jobs/${encodeURIComponent(jobId)}`;
  for (;;) {
    let snap: { status: number; body: unknown };
    try {
      snap = await priceDataCall(base);
    } catch {
      return { status: "failed", message: "Reading the load failed. Try again." };
    }
    const record = priceDataRecord(snap.body);
    const state = snap.status === 200 && record !== null && typeof record.state === "string" ? record.state : null;
    if (state === null) {
      return { status: "failed", message: "Reading the load failed. Try again." };
    }
    if (PRICE_DATA_TERMINAL_STATES.has(state)) {
      if (state !== "succeeded") {
        return {
          status: "failed",
          message: priceDataMessage(record?.error, "The load did not finish. Nothing was loaded."),
        };
      }
      break;
    }
    await priceDataWait(PRICE_DATA_POLL_MS);
  }
  let dataset: { status: number; body: unknown };
  try {
    dataset = await priceDataCall(`${base}/dataset`);
  } catch {
    dataset = { status: 0, body: null };
  }
  const stored = dataset.status === 200 ? priceDataRecord(dataset.body) : null;
  const rows = stored !== null && typeof stored.rows === "number" && Number.isSafeInteger(stored.rows) ? stored.rows : null;
  const storedHost = stored !== null && typeof stored.host === "string" && stored.host !== "" ? stored.host : host;
  return { status: "stored", rows, host: storedHost };
};
