/**
 * Whether new buys are held, in one set of words for every screen (M39.36).
 *
 * A run's new buys stop for two reasons: the person paused them
 * (`entries_paused` on the status, fleet and armed reads), or the daily loss
 * limit holds them until 00:00 UTC. The hold comes from one engine read,
 * `GET /api/v1/paper/daily-loss-limit` (its `code`), the same read Paper
 * status's Daily loss limit control shows. Paper status, the fleet, the
 * armed records, Guided and Home read it here beside `entries_paused`, so a
 * held run never reads as active or on, and a pause with a hold shows both.
 *
 * A client without the read, or a read that fails, says nothing about a
 * hold: the screen shows what `entries_paused` says, as before.
 *
 * The words come from M39.33's refusal-words module (`refusalEntries`), the
 * same place as Paper status's present sentence and every history reason.
 */
import { useEffect, useRef, useState } from "react";
import type { PaperDailyLossLimit, PaperDailyLossLimitClient, PaperStatusSelect } from "./client";
import { refusalEntries } from "./refusalWords";

/** Why the daily loss limit holds new buys: the read's `code`. */
export type LossLimitHold = "daily_loss_limit" | "loss_limit_unavailable";

/** The hold a daily-loss-limit read reports for `select`, or null when none. */
export function lossLimitHold(
  read: PaperDailyLossLimit | null | undefined,
  select: PaperStatusSelect,
): LossLimitHold | null {
  if (!read || read.armed !== true || read.venue !== select.venue || read.pair !== select.pair) {
    return null;
  }
  return read.code === "daily_loss_limit" || read.code === "loss_limit_unavailable" ? read.code : null;
}

/** "New buys held until 00:00 UTC (daily loss limit)", or the unmeasured-loss hold. */
export function lossLimitHoldText(hold: LossLimitHold): string {
  // Both hold codes have live words in the module; the fallback is never reached.
  return refusalEntries(hold) ?? "New buys held";
}

/** Today's loss reached the limit: new buys wait for the next UTC day. */
export const LOSS_LIMIT_HELD = lossLimitHoldText("daily_loss_limit");

/** Paper status, the fleet and the armed records: a pause, a hold, or both. */
export function entriesStatusText(paused: boolean, hold: LossLimitHold | null): string {
  if (hold === null) {
    return paused ? "Entries paused" : "Entries active";
  }
  const held = lossLimitHoldText(hold);
  return paused ? `Entries paused. ${held}` : held;
}

/** One market's read: no reader, reading, answered, or failed (never a hold). */
export type LossLimitRead =
  | { status: "none" }
  | { status: "loading" }
  | { status: "ready"; value: PaperDailyLossLimit }
  | { status: "failed"; message: string };

type LossLimitReader = Partial<PaperDailyLossLimitClient> | null | undefined;

export function marketKey(select: PaperStatusSelect): string {
  return `${select.venue}\u0000${select.pair}`;
}

/**
 * One daily-loss-limit read per market, read on mount and again whenever
 * `refresh` (or the set of markets) changes. A re-read keeps each market's
 * last answer until the new one lands; a late answer from an earlier read
 * never lands. Keyed by `marketKey`.
 */
export function useDailyLossLimitReads(
  client: LossLimitReader,
  markets: readonly PaperStatusSelect[],
  refresh?: unknown,
): ReadonlyMap<string, LossLimitRead> {
  const wanted = JSON.stringify(markets.map((market) => [market.venue, market.pair]));
  const [reads, setReads] = useState<ReadonlyMap<string, LossLimitRead>>(() => new Map());
  // Reads follow the reader, not the object around it: a caller that rebuilds
  // its client each render with the same method never re-reads.
  const read = client?.getDailyLossLimit;
  const clientRef = useRef(client);
  clientRef.current = client;
  useEffect(() => {
    if (typeof read !== "function") {
      // Already empty stays the same state, so a reader-less client never re-renders.
      setReads((current) => (current.size === 0 ? current : new Map()));
      return;
    }
    let cancelled = false;
    const list = (JSON.parse(wanted) as Array<[string, string]>).map(([venue, pair]) => ({ venue, pair }));
    setReads((current) => {
      const next = new Map<string, LossLimitRead>();
      for (const market of list) {
        next.set(marketKey(market), current.get(marketKey(market)) ?? { status: "loading" });
      }
      return next;
    });
    const settle = (market: PaperStatusSelect, value: LossLimitRead): void => {
      if (cancelled) return;
      setReads((current) => new Map(current).set(marketKey(market), value));
    };
    for (const market of list) {
      read.call(clientRef.current, market).then(
        (value) => settle(market, { status: "ready", value }),
        (reason: unknown) =>
          settle(market, { status: "failed", message: reason instanceof Error ? reason.message : String(reason) }),
      );
    }
    return () => {
      cancelled = true;
    };
  }, [read, wanted, refresh]);
  return reads;
}

/** The hold for each market that has one, keyed by `marketKey`. */
export function useLossLimitHolds(
  client: LossLimitReader,
  markets: readonly PaperStatusSelect[],
  refresh?: unknown,
): ReadonlyMap<string, LossLimitHold> {
  const reads = useDailyLossLimitReads(client, markets, refresh);
  const holds = new Map<string, LossLimitHold>();
  for (const market of markets) {
    const read = reads.get(marketKey(market));
    const hold = read?.status === "ready" ? lossLimitHold(read.value, market) : null;
    if (hold !== null) {
      holds.set(marketKey(market), hold);
    }
  }
  return holds;
}

const NO_MARKETS: readonly PaperStatusSelect[] = [];

/** One market's daily-loss-limit read; `none` without a reader or a market. */
export function useDailyLossLimitRead(
  client: LossLimitReader,
  select: PaperStatusSelect | null | undefined,
  refresh?: unknown,
): LossLimitRead {
  const markets = select ? [select] : NO_MARKETS;
  const reads = useDailyLossLimitReads(client, markets, refresh);
  if (!select || typeof client?.getDailyLossLimit !== "function") {
    return { status: "none" };
  }
  return reads.get(marketKey(select)) ?? { status: "loading" };
}

/** One market's hold, or null while unread, unreadable or not held. */
export function useLossLimitHold(
  client: LossLimitReader,
  select: PaperStatusSelect | null | undefined,
  refresh?: unknown,
): LossLimitHold | null {
  const read = useDailyLossLimitRead(client, select, refresh);
  return select && read.status === "ready" ? lossLimitHold(read.value, select) : null;
}
