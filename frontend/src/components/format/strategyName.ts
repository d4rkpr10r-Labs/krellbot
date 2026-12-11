/**
 * A strategy's one name on screen (M41.15). Every screen that names a
 * strategy uses `formatStrategyName`, so the shipped Dual moving average
 * starter never reads "Dual MA crossover (educational example)" on Run,
 * "Dual moving-average crossover" on Strategies and its bare slug on
 * Operations while the wizard and Home call it "Dual moving average".
 *
 * The name comes from what the app already has, in this order:
 *
 * 1. A shipped starter (`starter-dual-ma-crossover`, …) that still carries a
 *    label it shipped with, the pack's own or the catalogue's, or no label
 *    at all: its title from the starter copy the wizard and Home use
 *    (`CONSUMER_STARTER_CARDS`).
 * 2. Any other strategy, a starter the person renamed included: its own
 *    label, as the engine or the catalogue sends it, without the
 *    "(educational example)" suffix. A starter the person saves under a
 *    name of their own keeps the starter's id, and that name is theirs.
 * 3. Neither: the slug, exactly as sent. A name is never invented.
 *
 * "" when there is no slug and no label, so the caller says what it can't
 * read.
 *
 * Display only. The name never goes into a request, a stored value, a
 * query, a test id or a storage key: those keep the slug, which a screen
 * shows in a copyable Details row (`NameDetails`).
 */
import {
  CONSUMER_STARTER_CARDS,
  plainStarterLabel,
} from "../../features/strategies/consumerStarterCopy";

/**
 * The labels each shipped starter carries as it ships: its pack's own
 * (`src/krellbot/packs/examples/<id>.json`) and the catalogue's
 * (`catalogue.json`). `formatStrategyName.test.ts` reads both files, so a
 * starter whose label changes there fails until it is listed here.
 */
const SHIPPED_STARTER_LABELS: ReadonlyMap<string, ReadonlySet<string>> = new Map([
  [
    "starter-dual-ma-crossover",
    new Set(["Dual MA crossover (educational example)", "Dual moving-average crossover"]),
  ],
  ["starter-mean-reversion-band", new Set(["Mean reversion band (educational example)", "Mean reversion band"])],
  ["starter-range-breakout", new Set(["Range breakout (educational example)", "Range breakout"])],
]);

function starterTitle(id: string): string | null {
  return Object.hasOwn(CONSUMER_STARTER_CARDS, id) ? CONSUMER_STARTER_CARDS[id].title : null;
}

/** True when a starter's label is missing, its id, or one it shipped with: nothing the person named. */
function shippedName(id: string, label: string): boolean {
  return label === "" || label === id || SHIPPED_STARTER_LABELS.get(id)?.has(label) === true;
}

export function formatStrategyName(id: string | null | undefined, label?: string | null): string {
  const slug = typeof id === "string" ? id : "";
  const given = typeof label === "string" ? label.trim() : "";
  const title = slug === "" ? null : starterTitle(slug);
  if (title !== null && shippedName(slug, given)) {
    return title;
  }
  const own = plainStarterLabel(given);
  return own !== "" ? own : (title ?? slug);
}
