/**
 * What a stopped paper run left in place: the strategy-owned position and
 * the resting stop in the paper wallet. A historical record alone cannot
 * distinguish a legacy stop from a new exit-only manager.
 */
import { formatPrice, formatQuantity } from "../../components/format/decimalFormat";

/** The ``left_in_place`` object the API serves for one stopped run. */
export type PaperLeftInPlace = {
  /** The asset still held, e.g. "ETH". */
  asset: string;
  /** The strategy-owned quantity, an exact Decimal string. */
  qty: string;
  /** The resting stop's price as an exact Decimal string, or null when none rests. */
  stop: string | null;
};

/** One stopped run's leftovers, keyed as Paper runs and Portfolio key a run. */
export type PaperLeftInPlaceRun = {
  venue: string;
  pair: string;
  pack_id: string;
  left_in_place: PaperLeftInPlace;
};

/** The status label of a stopped run while anything is left in place. */
export const LEFT_IN_PLACE_LABEL = "Stopped, position left in place";

const PLAIN_DECIMAL = /^\d+(?:\.\d+)?$/;

/**
 * Decode a wire ``left_in_place`` object. Anything malformed is null: the
 * screen then says nothing was left rather than show a guessed position.
 */
export function adaptLeftInPlace(raw: unknown): PaperLeftInPlace | null {
  if (raw === null || typeof raw !== "object") {
    return null;
  }
  const { asset, qty, stop } = raw as Record<string, unknown>;
  if (typeof asset !== "string" || asset === "" || typeof qty !== "string" || !PLAIN_DECIMAL.test(qty)) {
    return null;
  }
  if (stop !== null && (typeof stop !== "string" || !PLAIN_DECIMAL.test(stop))) {
    return null;
  }
  return { asset, qty, stop };
}

/** Decode the ``runs`` list of ``GET /api/v1/paper/left-in-place``, dropping malformed rows. */
export function adaptLeftInPlaceRuns(raw: unknown): PaperLeftInPlaceRun[] {
  const rows = Array.isArray(raw) ? raw : [];
  const runs: PaperLeftInPlaceRun[] = [];
  for (const item of rows) {
    if (item === null || typeof item !== "object") {
      continue;
    }
    const row = item as Record<string, unknown>;
    const left = adaptLeftInPlace(row.left_in_place);
    if (
      left === null ||
      typeof row.venue !== "string" ||
      typeof row.pair !== "string" ||
      typeof row.pack_id !== "string"
    ) {
      continue;
    }
    runs.push({ venue: row.venue, pair: row.pair, pack_id: row.pack_id, left_in_place: left });
  }
  return runs;
}

/** The identity one run has in Paper runs, Portfolio and the leftovers read. */
export function leftInPlaceKey(run: { venue: string; pack_id: string; pair: string }): string {
  return `${run.venue}|${run.pack_id}|${run.pair}`;
}

/**
 * The plain sentence each surface shows for a stopped run's leftovers. The
 * wire values stay exact; the screen shows the quantity and the stop price
 * as sent up to 8 places, rounding only past 8 (M39.41). With `exact` the
 * sentence quotes the wire values, for a `title`.
 */
export function leftInPlaceSentence(
  left: PaperLeftInPlace,
  exact = false,
  source: "history" | "confirmed-stop" = "history",
): string {
  const price = exact || left.stop === null ? left.stop : (formatPrice(left.stop) ?? left.stop);
  const stop = price === null ? "with no stop" : `stop at ${price}`;
  const qty = exact ? left.qty : (formatQuantity(left.qty) ?? left.qty);
  const management = source === "confirmed-stop"
    ? "The strategy keeps managing exits on paper ticks until this position is sold."
    : "This record alone cannot confirm whether exits are managed.";
  return `Left in place when you stopped this run: ${qty} ${left.asset}, ${stop}. ${management}`;
}

/** The exact sentence for a `title`, when the one on screen is rounded. */
export function leftInPlaceTitle(left: PaperLeftInPlace, source: "history" | "confirmed-stop" = "history"): string | undefined {
  const exact = leftInPlaceSentence(left, true, source);
  return exact === leftInPlaceSentence(left, false, source) ? undefined : exact;
}
