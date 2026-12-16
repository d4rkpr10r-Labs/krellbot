import { formatMoneyNumber, formatPrice, formatQuantity, quoteCents } from "../../components/format/decimalFormat";
import type { RehearsalStatus } from "./rehearsalClient";

/**
 * Pure view-model for the Synthetic paper rehearsal panel. The status
 * string is classified here so the UI never has to guess: only an
 * explicit backend status counts, and an unrecognized one is surfaced as
 * ``unknown`` rather than folded into a friendlier bucket.
 */

export type RehearsalLifecycle =
  | "idle"
  | "running"
  | "paused"
  | "exited"
  | "stopped"
  | "unknown";

export type RehearsalCommandName =
  | "start"
  | "pause"
  | "resume"
  | "exit"
  | "stop";

const LIFECYCLES: readonly RehearsalLifecycle[] = [
  "idle",
  "running",
  "paused",
  "exited",
  "stopped",
];

export function classifyRehearsalStatus(status: RehearsalStatus | null): RehearsalLifecycle {
  if (status === null) {
    return "unknown";
  }
  const value = status.status;
  return (LIFECYCLES as readonly string[]).includes(value)
    ? (value as RehearsalLifecycle)
    : "unknown";
}

/** True only while the backend says the loop is evaluating bars. */
export function isEvaluating(status: RehearsalStatus | null): boolean {
  return classifyRehearsalStatus(status) === "running";
}

/** Current engines return paused after an exit. Earlier clients reporting
 * "exited" support a new start there. A permanent stop never allows one. */
export function canStart(lifecycle: RehearsalLifecycle): boolean {
  return lifecycle === "idle" || lifecycle === "exited";
}

export function canPause(lifecycle: RehearsalLifecycle): boolean {
  return lifecycle === "running";
}

export function canResume(lifecycle: RehearsalLifecycle): boolean {
  return lifecycle === "paused";
}

/** Exit follows the sample strategy's exit rule. */
export function canExit(lifecycle: RehearsalLifecycle): boolean {
  return lifecycle === "running" || lifecycle === "paused";
}

/** Stop permanently ends the sample. Never offer it on an unreadable state. */
export function canStop(lifecycle: RehearsalLifecycle): boolean {
  return lifecycle === "idle" || lifecycle === "running" || lifecycle === "paused";
}

export function lifecycleSentence(lifecycle: RehearsalLifecycle): string {
  switch (lifecycle) {
    case "idle":
      return "Rehearsal idle — not started";
    case "running":
      return "Rehearsal running — evaluating simulated bars";
    case "paused":
      return "Rehearsal paused";
    case "exited":
      return "Rehearsal complete. The sample strategy closed its position.";
    case "stopped":
      return "Rehearsal stopped permanently. You can still review the simulated results.";
    default:
      return "Rehearsal status unknown";
  }
}

export type RehearsalBalances = {
  /** `amount` is rounded for the screen (M39.41); `exact` is the wire value. */
  entries: { asset: string; amount: string; exact: string }[];
};

/** Cash in a fiat or stablecoin rounds to its cents; a coin balance keeps up to 8 places. */
function balanceAmount(asset: string, amount: string): string {
  const shown = quoteCents(asset) !== null ? formatMoneyNumber(amount, asset) : formatQuantity(amount);
  return shown ?? amount;
}

export function rehearsalBalances(status: RehearsalStatus): RehearsalBalances {
  const entries = Object.entries(status.balances).map(([asset, amount]) => ({
    asset,
    amount: balanceAmount(asset, amount),
    exact: amount,
  }));
  entries.sort((a, b) => a.asset.localeCompare(b.asset));
  return { entries };
}

/** e.g. "2026-10-09 12:00:00" in the viewer's local time, or "" never a fake. */
export function formatFillTs(tsMs: number): string {
  if (!Number.isFinite(tsMs) || tsMs <= 0) {
    return "";
  }
  const date = new Date(tsMs);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  return date.toLocaleString();
}

/** Progress copy that never claims completion the backend did not state. */
export function cursorSentence(status: RehearsalStatus): string {
  return `Bar ${status.cursor} of ${status.total_bars}`;
}

/** The rehearsal's position, as sent up to 8 places (M39.41); with `exact`, the wire value. */
export function positionSentence(status: RehearsalStatus, exact = false): string {
  return `Position ${exact ? status.position : (formatQuantity(status.position) ?? status.position)}`;
}

/** The rehearsal's resting stop, as sent up to 8 places (M39.41); with `exact`, the wire value. */
export function stopSentence(status: RehearsalStatus, exact = false): string {
  if (status.resting_stop === null) {
    return "No resting stop";
  }
  return `Resting stop ${exact ? status.resting_stop : (formatPrice(status.resting_stop) ?? status.resting_stop)}`;
}

/** A rehearsal line's exact form for a `title`, when the shown one is rounded. */
export function exactLineTitle(line: (status: RehearsalStatus, exact?: boolean) => string, status: RehearsalStatus): string | undefined {
  const exact = line(status, true);
  return exact === line(status) ? undefined : exact;
}

/** A rehearsal fill's quantity and price as the fills table shows them. */
export function fillAmounts(fill: { qty: string; price: string }): { qty: string; price: string } {
  return { qty: formatQuantity(fill.qty) ?? fill.qty, price: formatPrice(fill.price) ?? fill.price };
}
