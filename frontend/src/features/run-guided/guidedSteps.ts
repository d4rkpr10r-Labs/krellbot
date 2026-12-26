/**
 * The Guided run's steps and the plain helpers behind them (M39.12).
 *
 * Every choice offered here comes from the same source the Advanced arm
 * form uses: runnable owned drafts, their `markets` on the paper arm's
 * venues, and the arm form's balance default and decimal check. Nothing is
 * invented: a value that cannot be read is said to be unreadable.
 *
 * M39.13: review arms the run, then the watch step shows it. Watch is not a
 * setup step, so "Step n of 4" still counts only the four decisions.
 */
import { formatMarket } from "../../components/format/marketName";
import type { PaperArmDraftSummary } from "../paper/client";
import { publicPair, publicVenue } from "../paper/marketAvailability";
import { isValidPaperBalance } from "../paper/StatusPanel";
import { VENUES } from "../strategies/ownedStrategy";
import { parsePackTerms } from "../strategies/packJson";

export const GUIDED_STEPS = ["strategy", "market", "limits", "review"] as const;

export type GuidedStepId = (typeof GUIDED_STEPS)[number];

/** The step after a confirmed arm, and the one shown while paper runs are going. */
export const WATCH_STEP = "watch";

/** What `data-guided-step` names: a setup step, the watch step, or the first runs read. */
export type GuidedViewId = GuidedStepId | typeof WATCH_STEP | "loading";

/**
 * The venues the Advanced arm form offers for any revision (pinned equal by a
 * test). A registry v2 public paper venue (Hyperliquid, HollaEx) is added
 * only beside a revision whose own market is on it, in both forms.
 */
export const GUIDED_VENUES: readonly string[] = VENUES;

export type GuidedMarket = { venue: string; pair: string };

/** What the person has chosen so far; Back keeps every field. */
export type GuidedChoices = {
  revisionId: string | null;
  market: GuidedMarket | null;
  balance: string;
  /** Percent of the paper balance; "" means no daily loss limit. */
  lossLimitPct: string;
};

/**
 * Runnable drafts, one per strategy. The engine lists the newest revision
 * first, so the first runnable revision of a strategy is the one kept.
 */
export function runnableStrategies(rows: readonly PaperArmDraftSummary[]): PaperArmDraftSummary[] {
  const seen = new Set<string>();
  const kept: PaperArmDraftSummary[] = [];
  for (const row of rows) {
    if (row.runnable !== true) {
      continue;
    }
    const key = row.strategy_id !== "" ? `s:${row.strategy_id}` : `r:${row.revision_id}`;
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    kept.push(row);
  }
  return kept;
}

/**
 * The draft's markets a paper run can use: one per paper arm venue.
 * `paper.arm` sends only the venue, and the engine arms that venue's first
 * market (`application/paper.py`), as the Advanced form's `find` shows, so
 * a later market on the same venue is never offered. On a public paper
 * venue that first market must be the one pair registry v2 lists there.
 */
export function armableMarkets(draft: PaperArmDraftSummary): GuidedMarket[] {
  const seen = new Set<string>();
  const offered: GuidedMarket[] = [];
  for (const { venue, pair } of draft.markets ?? []) {
    const isPublic = publicVenue(venue);
    if (!(GUIDED_VENUES.includes(venue) || isPublic) || seen.has(venue)) {
      continue;
    }
    seen.add(venue);
    if (pair !== "" && (!isPublic || publicPair(venue) === pair)) {
      offered.push({ venue, pair });
    }
  }
  return offered;
}

export function sameMarket(a: GuidedMarket | null, b: GuidedMarket | null): boolean {
  return a !== null && b !== null && a.venue === b.venue && a.pair === b.pair;
}

/** The market's one name, "Kraken · BTC/USD" (M41.15); its exact venue and pair stay in Details. */
export function marketText(market: GuidedMarket): string {
  return formatMarket(market);
}

/** One plain line from the data the engine sends: markets and timeframe. */
export function strategyDescription(draft: PaperArmDraftSummary): string {
  const markets = armableMarkets(draft).map(marketText).join(", ");
  const timeframe = draft.timeframe ?? "";
  return [markets, timeframe].filter((part) => part !== "").join(" · ");
}

const UNITS: Record<string, [string, string]> = {
  m: ["minute", "minutes"],
  h: ["hour", "hours"],
  d: ["day", "days"],
  w: ["week", "weeks"],
};

/** "1h" → "one price bar every hour"; anything unknown is returned as is. */
export function timeframeWords(timeframe: string): string {
  const match = /^([1-9][0-9]*)([mhdw])$/.exec(timeframe);
  if (!match) {
    return timeframe;
  }
  const [one, many] = UNITS[match[2]];
  return match[1] === "1"
    ? `one price bar every ${one}`
    : `one price bar every ${match[1]} ${many}`;
}

/** Same key and rule as the Advanced arm form's remembered balance. */
const LAST_ARMED_BALANCE_STORAGE_KEY = "krellbot.paper.lastArmedBalance";
const DEFAULT_PAPER_BALANCE = "1000";

function isAboveZero(value: string): boolean {
  return /[1-9]/.test(value);
}

/** A plain decimal above zero: the arm form's check plus the engine's `> 0`. */
export function isUsableBalance(value: string): boolean {
  return isValidPaperBalance(value) && isAboveZero(value);
}

/** The Advanced arm form's default: the last armed balance, else 1000. */
export function initialGuidedBalance(): string {
  if (typeof window === "undefined") {
    return DEFAULT_PAPER_BALANCE;
  }
  try {
    const stored = window.localStorage.getItem(LAST_ARMED_BALANCE_STORAGE_KEY);
    if (stored !== null && isUsableBalance(stored)) {
      return stored;
    }
  } catch {
    // Storage may be unavailable; fall back to the default.
  }
  return DEFAULT_PAPER_BALANCE;
}

/** After a confirmed arm, offer this balance next time, as the Advanced form does. */
export function rememberArmedBalance(balance: string): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.setItem(LAST_ARMED_BALANCE_STORAGE_KEY, balance);
  } catch {
    // Best-effort only: storage may be unavailable, and it never blocks arming.
  }
}

const PLAIN_DECIMAL = /^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/;

function toScaled(value: string): { digits: bigint; scale: number } | null {
  if (!PLAIN_DECIMAL.test(value)) {
    return null;
  }
  const [whole, fraction = ""] = value.split(".");
  return { digits: BigInt(whole + fraction), scale: fraction.length };
}

/** `pct`% of `amount`, exactly, as a plain decimal string; null for bad input. */
export function percentOf(amount: string, pct: string): string | null {
  const a = toScaled(amount);
  const p = toScaled(pct);
  if (a === null || p === null) {
    return null;
  }
  const scale = a.scale + p.scale + 2;
  const text = (a.digits * p.digits).toString().padStart(scale + 1, "0");
  const whole = text.slice(0, text.length - scale);
  const fraction = text.slice(text.length - scale).replace(/0+$/, "");
  return fraction === "" ? whole : `${whole}.${fraction}`;
}

/** The pack's `risk.max_account_pct` (a whole percent, 1–100), or null, as for text that repeats a field (ADR 1117). */
export function riskCapFromPack(bytes: string): number | null {
  try {
    const pack: unknown = parsePackTerms(bytes);
    const risk =
      pack && typeof pack === "object" ? (pack as { risk?: unknown }).risk : undefined;
    const pct =
      risk && typeof risk === "object" ? (risk as { max_account_pct?: unknown }).max_account_pct : undefined;
    return typeof pct === "number" && Number.isInteger(pct) && pct >= 1 && pct <= 100 ? pct : null;
  } catch {
    return null;
  }
}
