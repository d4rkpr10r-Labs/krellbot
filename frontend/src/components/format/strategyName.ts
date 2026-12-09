/**
 * A strategy's one name on screen (M41.15). Every screen that names a
 * strategy uses `formatStrategyName`, so the shipped Dual moving average
 * starter never reads "Dual MA crossover (educational example)" on Run,
 * "Dual moving-average crossover" on Strategies and its bare slug on
 * Operations while the wizard and Home call it "Dual moving average".
 *
 * The name comes from what the app already has, in this order:
 *
 * 1. A shipped starter (`starter-dual-ma-crossover`, …): its title from the
 *    starter copy the wizard and Home use (`CONSUMER_STARTER_CARDS`),
 *    whichever label a read carries for it: the pack's own, the
 *    catalogue's, or none.
 * 2. Any other strategy: its own label, as the engine or the catalogue sends
 *    it, without the "(educational example)" suffix.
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

function starterTitle(id: string): string | null {
  return Object.hasOwn(CONSUMER_STARTER_CARDS, id) ? CONSUMER_STARTER_CARDS[id].title : null;
}

export function formatStrategyName(id: string | null | undefined, label?: string | null): string {
  const slug = typeof id === "string" ? id : "";
  const title = slug === "" ? null : starterTitle(slug);
  if (title !== null) {
    return title;
  }
  const own = typeof label === "string" ? plainStarterLabel(label) : "";
  return own !== "" ? own : slug;
}
