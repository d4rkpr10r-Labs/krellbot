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
 * market with no scheduled prices, follows it on `GET /api/v1/jobs/{id}` for
 * up to `PRICE_DATA_WAIT_MS` (or until the person leaves its market), and
 * reads what it stored from `GET /api/v1/jobs/{id}/dataset`. "Check again"
 * follows the same job; it posts nothing. It asks only the public candle
 * host the scheduled tick reads that venue from, and only when pressed.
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
/** How long one press follows its job before it stops and offers Check again. */
export const PRICE_DATA_WAIT_MS = 60_000;
/** How long the post, and the dataset read, may take before Krellbot stops waiting for it. */
export const PRICE_DATA_READ_MS = 15_000;
const PRICE_DATA_TERMINAL_STATES: ReadonlySet<string> = new Set(["succeeded", "failed", "cancelled", "interrupted"]);

/**
 * What a price data load came to.
 *
 * - `stored`: the job succeeded and its dataset read back.
 * - `unconfirmed`: the job is still running when Krellbot stopped following
 *   it (`running`: the wait ran out, or the person left the market or the
 *   wizard), or its state or dataset could not be read in time
 *   (`unreadable`). Check again reads the same job; it posts nothing.
 * - `failed`: nothing is ready, and only a new load can change that.
 */
export type PriceDataOutcome =
  | { status: "stored"; rows: number | null; host: string }
  | { status: "unconfirmed"; reason: "running" | "unreadable"; jobId: string; host: string }
  | { status: "failed"; message: string };

/** Post one load for the market and follow it; `signal` stops the following, not the job. */
export type LoadPriceData = (market: GuidedMarket, timeframe: string, signal?: AbortSignal) => Promise<PriceDataOutcome>;

/** Follow a load already posted, and read what it stored. Posts nothing. */
export type CheckPriceData = (jobId: string, host: string, signal?: AbortSignal) => Promise<PriceDataOutcome>;

/** True when "Load price data" can fetch this market's candles: a venue and timeframe the fetch serves. */
export function canLoadPriceData(market: GuidedMarket, timeframe: string): boolean {
  return market.venue in PRICE_DATA_HOSTS && timeframe in PRICE_DATA_TIMEFRAME_MS;
}

/**
 * The window for the last `PRICE_DATA_BARS` bars closed at `nowMs`.
 *
 * The fetch keeps closed bars whose start is at or after `from_ms`, so the
 * window starts on the oldest wanted bar's start: the newest bar boundary at
 * or before `nowMs`, less `PRICE_DATA_BARS` bars. The bar forming at `nowMs`
 * is dropped by the fetch.
 */
export function priceDataWindow(nowMs: number, barMs: number): { from_ms: number; to_ms: number } {
  const closedEnd = Math.floor(nowMs / barMs) * barMs;
  return { from_ms: closedEnd - PRICE_DATA_BARS * barMs, to_ms: nowMs };
}

/** Thrown by `priceDataCall` when its read was stopped: the caller left, or its time ran out. */
class PriceDataStopped extends Error {}

/**
 * One request, stopped when `signal` aborts or at `deadline` (a `Date.now()`
 * time), whichever is first, including while its body is read.
 */
async function priceDataCall(
  path: string,
  init: RequestInit,
  signal: AbortSignal | undefined,
  deadline: number,
): Promise<{ status: number; body: unknown }> {
  const controller = new AbortController();
  const stop = (): void => controller.abort();
  const timer = setTimeout(stop, Math.max(0, deadline - Date.now()));
  if (signal?.aborted === true) {
    stop();
  } else {
    signal?.addEventListener("abort", stop, { once: true });
  }
  try {
    const response = await fetch(path, {
      credentials: "include",
      ...init,
      headers: { "X-Krellbot-CSRF": getCsrf(), ...(init.headers ?? {}) },
      signal: controller.signal,
    });
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      if (controller.signal.aborted) {
        throw new PriceDataStopped();
      }
      body = null;
    }
    return { status: response.status, body };
  } catch (error) {
    if (controller.signal.aborted) {
      throw new PriceDataStopped();
    }
    throw error;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", stop);
  }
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

/** Wait `ms`, or less when `signal` aborts. */
function priceDataWait(ms: number, signal: AbortSignal | undefined): Promise<void> {
  return new Promise((resolve) => {
    if (signal?.aborted === true) {
      resolve();
      return;
    }
    const done = (): void => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal?.addEventListener("abort", done, { once: true });
  });
}

const PRICE_DATA_GONE = "Krellbot no longer has this load (the workstation may have restarted).";

/** Follow job `jobId` until it ends, the wait runs out or `signal` aborts, then read what it stored. */
export const checkPriceData: CheckPriceData = async (jobId, host, signal) => {
  const running: PriceDataOutcome = { status: "unconfirmed", reason: "running", jobId, host };
  const unreadable: PriceDataOutcome = { status: "unconfirmed", reason: "unreadable", jobId, host };
  const base = `/api/v1/jobs/${encodeURIComponent(jobId)}`;
  const deadline = Date.now() + PRICE_DATA_WAIT_MS;
  for (;;) {
    if (signal?.aborted === true) {
      return running;
    }
    let snap: { status: number; body: unknown };
    try {
      snap = await priceDataCall(base, {}, signal, deadline);
    } catch (error) {
      return error instanceof PriceDataStopped ? running : unreadable;
    }
    if (snap.status === 404) {
      return { status: "failed", message: PRICE_DATA_GONE };
    }
    const record = priceDataRecord(snap.body);
    const state = snap.status === 200 && record !== null && typeof record.state === "string" ? record.state : null;
    if (state === null) {
      return unreadable;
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
    if (Date.now() >= deadline) {
      return running;
    }
    await priceDataWait(PRICE_DATA_POLL_MS, signal);
  }
  let dataset: { status: number; body: unknown };
  try {
    dataset = await priceDataCall(`${base}/dataset`, {}, signal, Date.now() + PRICE_DATA_READ_MS);
  } catch {
    return unreadable;
  }
  if (dataset.status === 404) {
    // A succeeded job whose dataset is no longer on record: nothing is ready, and checking again won't change that.
    return { status: "failed", message: "The load finished, but Krellbot can't find the prices it saved." };
  }
  const stored = dataset.status === 200 ? priceDataRecord(dataset.body) : null;
  if (stored === null) {
    return unreadable;
  }
  const rows = typeof stored.rows === "number" && Number.isSafeInteger(stored.rows) ? stored.rows : null;
  const storedHost = typeof stored.host === "string" && stored.host !== "" ? stored.host : host;
  return { status: "stored", rows, host: storedHost };
};

/** Fetch the market's last `PRICE_DATA_BARS` closed bars as one `data.fetch_history` job, and say what was stored. */
export const loadPriceData: LoadPriceData = async (market, timeframe, signal) => {
  const barMs = PRICE_DATA_TIMEFRAME_MS[timeframe];
  const host = PRICE_DATA_HOSTS[market.venue];
  if (barMs === undefined || host === undefined) {
    return { status: "failed", message: "Krellbot can't load prices for this market here." };
  }
  let posted: { status: number; body: unknown };
  try {
    posted = await priceDataCall(
      "/api/v1/data/jobs",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          kind: "data.fetch_history",
          correlation_id: "guided-price-data",
          venue: market.venue,
          pair: market.pair,
          timeframe,
          ...priceDataWindow(Date.now(), barMs),
        }),
      },
      signal,
      Date.now() + PRICE_DATA_READ_MS,
    );
  } catch (error) {
    return {
      status: "failed",
      message:
        error instanceof PriceDataStopped
          ? "The workstation did not answer in time."
          : "The workstation did not answer. Nothing was loaded.",
    };
  }
  const job = priceDataRecord(posted.body);
  const jobId = job !== null && typeof job.id === "string" ? job.id : "";
  if (posted.status !== 200 || jobId === "") {
    return {
      status: "failed",
      message: priceDataMessage(posted.body, `The load was refused (${posted.status}). Nothing was loaded.`),
    };
  }
  return checkPriceData(jobId, host, signal);
};
