/**
 * What your bot did and why (M41, Run and Home keep the site's promise):
 * which forward paper ledger records (`GET /api/v1/paper/ledger`) are one
 * Guided run's market checks, and which reasons the panel may show.
 *
 * A check counts the way the engine's health read counts one
 * (`application/alerts.current_arm_ticks`): a tick with the run's exchange,
 * strategy and pair, written strictly after the run's arm. An arm with no
 * start time claims no checks, and records the panel can't tie to the run
 * are said to be unmatched, never listed as its checks.
 *
 * What a check did is said in the forward ledger's own words
 * (`ledgerDetailSummary`). A reason is shown only where the record carries
 * one those words leave out: the strategy's signal behind a buy or a sale,
 * a reconciled order outcome, or the recorded reason a buy signal bought
 * nothing (`entry_skipped`). Nothing else is ever written as a reason.
 *
 * Amounts stay the engine's Decimal strings. `Number` only compares a
 * quantity with zero, as `ledgerDetail` does; it never makes a displayed
 * amount.
 */
import type { ForwardPaperLedger, ForwardPaperLedgerEvent } from "../paper/client";
import { ledgerDetailSummary } from "../paper/ledgerDetail";
import type { PaperHealth } from "../paper/paperHealth";
import { inLine, refusalHistory } from "../paper/refusalWords";
import type { GuidedMarket } from "./guidedSteps";

/** One market check, in the order the panel lists them. */
export type BotCheck = {
  /** The check's engine time, in epoch seconds. */
  ts: number;
  /** What the check did, in the forward ledger's words. */
  did: string;
  /** The reason the record carries that `did` leaves out, or null. */
  why: string | null;
  /** The record exactly as the ledger served it, for Details. */
  record: ForwardPaperLedgerEvent;
};

export type BotActivity =
  | {
      kind: "run";
      /** The run's arm time, in epoch seconds. */
      startedAt: number;
      /** Newest first. */
      checks: BotCheck[];
      /** Checks by this strategy on this exchange that didn't record their market. */
      unplaced: number;
    }
  | { kind: "unmatched" };

/**
 * What the watch step's own reads know about the run. The ledger can't say
 * which arm is the run's: it lists arms, and when it is full it drops its
 * newest events, this run's arm and checks among them. The health read's
 * last check is the engine's own word on the run, so the panel uses it to
 * tell a ledger read that reaches the run's latest check from one that
 * doesn't.
 */
export type RunRead = {
  /** The run's strategy, from its status read or runs row; null until one names it. */
  packId: string | null;
  /** See `lastCheckOf`. */
  lastCheck: number | null | undefined;
};

const UNMATCHED: BotActivity = { kind: "unmatched" };

/** The engine's bound on a usable check time (seconds, not milliseconds). */
const MAX_SECONDS = 1e12;

function usableSeconds(ts: number): boolean {
  return Number.isFinite(ts) && ts > 0 && ts < MAX_SECONDS;
}

/** A record that names no mode is the paper ledger's own; one that names another isn't paper. */
function paperRecord(event: ForwardPaperLedgerEvent): boolean {
  const mode = event.detail.mode;
  return mode === undefined || mode === "paper";
}

/**
 * The run's checks in one ledger read, newest first. Unmatched when the read
 * isn't the paper ledger, holds no arm for the market, holds an arm for the
 * market with no start time (it could be the run's, and claims no checks),
 * or names another strategy than the run's reads do.
 */
export function botActivity(ledger: ForwardPaperLedger, market: GuidedMarket, packId: string | null): BotActivity {
  if (ledger.mode !== "paper") {
    return UNMATCHED;
  }
  const arms = ledger.events.filter(
    (event) => event.kind === "arm" && event.venue === market.venue && event.pair === market.pair,
  );
  // An arm with no start time could be the run's, so no arm here can be
  // trusted as the run's start. A stop receipt of such an arm keeps it in the
  // ledger as an arm at 0 (`armed_at_ts: 0`), so a market that ever had one
  // stays unmatched for good, even for a later, well-timed run. That fails
  // closed on purpose: it says the records can't be tied to the run rather
  // than guess which arm started it.
  if (arms.length === 0 || arms.some((event) => !usableSeconds(event.ts))) {
    return UNMATCHED;
  }
  // The newest arm on the market; on a tie, the later record.
  const run = arms.reduce((newest, event) => (event.ts >= newest.ts ? event : newest));
  if (packId !== null && run.pack !== packId) {
    return UNMATCHED;
  }
  const after = (event: ForwardPaperLedgerEvent): boolean =>
    event.kind === "tick" &&
    event.venue === market.venue &&
    event.pack === run.pack &&
    usableSeconds(event.ts) &&
    event.ts > run.ts &&
    paperRecord(event);
  const mine = ledger.events.filter((event) => after(event) && event.pair === market.pair);
  const unplaced = ledger.events.filter((event) => after(event) && event.pair === null).length;
  // The ledger is oldest first: reversed, a stable sort keeps the later record first on a tie.
  const checks = [...mine]
    .reverse()
    .sort((a, b) => b.ts - a.ts)
    .map((record) => {
      const why = checkWhy(record);
      const did = ledgerDetailSummary(record, { separateReason: why !== null });
      return { ts: record.ts, did, why, record };
    });
  return { kind: "run", startedAt: run.ts, checks, unplaced };
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** A quantity the record says moved: a positive engine Decimal string. Compared, never shown. */
function moved(value: unknown): boolean {
  const raw = text(value);
  return raw !== "" && Number(raw) > 0;
}

/**
 * The reason a check's record carries that its words leave out, or null.
 * `reason` is the strategy's verdict (`pack.model.Target`: entry, exit,
 * flat, warmup) or the run's own (`reconciled`, `close`, and the rest):
 * - a buy on `entry`: the strategy's buy signal;
 * - a sale on `exit`: the strategy's sell signal;
 * - a buy or sale on `reconciled`: an earlier order's outcome reconciled;
 * - a buy signal that bought nothing, with `entry_skipped`: that code.
 * Anything else, including a buy or sale whose record names another reason
 * or none, gets no reason: its words already say why, or the record doesn't.
 */
export function checkWhy(event: ForwardPaperLedgerEvent): string | null {
  if (event.kind !== "tick") {
    return null;
  }
  const d = event.detail;
  const reason = text(d.reason);
  const bought = moved(d.entry_qty);
  const sold = moved(d.exit_qty);
  if (bought && reason === "entry") {
    return "Why: buy signal";
  }
  if (sold && reason === "exit") {
    return "Why: sell signal";
  }
  if ((bought || sold) && reason === "reconciled") {
    return "Why: order outcome reconciled";
  }
  const skipped = text(d.entry_skipped);
  if (skipped !== "" && reason === "entry" && !bought && text(d.intent_refused) === "") {
    return `Why no buy: ${inLine(refusalHistory(skipped))}`;
  }
  return null;
}

/**
 * The run's last market check from its health read, in epoch seconds: null
 * when the read says there has been none, undefined when it can't say (no
 * read yet, a failed read, which `usePaperHealth` turns into an
 * "unavailable" state naming no check, or no run armed). A check the read
 * names counts whatever its state: the engine also reports "unavailable"
 * with a real check, when the strategy's timeframe can't be read.
 */
export function lastCheckOf(health: PaperHealth | null | undefined): number | null | undefined {
  if (!health || health.armed !== true) {
    return undefined;
  }
  if (health.last_check === null) {
    return null;
  }
  return typeof health.last_check === "number" && usableSeconds(health.last_check) ? health.last_check : undefined;
}
