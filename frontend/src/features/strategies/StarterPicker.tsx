import { useEffect, useRef, useState, type JSX } from "react";
import { formatStrategyName } from "../../components/format/strategyName";
import { StarterRunSlot, StarterRunToggle } from "../onboarding/StarterRunExample";
import type { StarterCatalogue, StarterExample } from "./StarterPicker.client";
import { fetchStarters } from "./StarterPicker.client";
import {
  consumerCardForExample,
  orderConsumerStarterExamples,
} from "./consumerStarterCopy";
import "./StarterPicker.signal.css";

export type StarterPickerProps = {
  onPick: (example: StarterExample) => void;
  /**
   * Loader override for tests. Production callers omit it and the real
   * session fetch (`fetchStarters`) runs.
   */
  loadStarters?: () => Promise<StarterCatalogue>;
  /**
   * When true, load as soon as mounted (home chooser / tests) instead of
   * waiting for IntersectionObserver visibility.
   */
  eager?: boolean;
  /**
   * `consumer` — home-mounted three-card chooser with plain titles and
   * short blurbs. `editor` — Studio raw-JSON seeding list (default).
   */
  variant?: "editor" | "consumer";
  /** When editing, keep alternate starters within reach above the rules. */
  compact?: boolean;
};

type LoadState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; examples: StarterExample[] };

/**
 * Free starter examples section.
 *
 * Fetches the shipped read-only catalogue from the backend and offers
 * each example as a one-click pick. Editor variant hands pack bytes to
 * the raw JSON field; consumer variant presents three plain cards and
 * leaves save/validate/arm to the home chooser handoff. Picking never
 * opens an existing revision by itself.
 *
 * The catalogue request is lazy on visibility: the strategies view must
 * not perform network I/O merely because the editor mounted (the pack
 * library's no-eager-fetch contract), so loading starts when the
 * section actually enters the viewport. Environments without
 * `IntersectionObserver` (jsdom) stay in the idle/loading state and
 * never touch the network; real browsers load as soon as the section is
 * shown, which is immediately when the Editor opens. Pass `eager` for
 * the home chooser.
 */
export function StarterPicker({
  onPick,
  loadStarters = fetchStarters,
  eager = false,
  variant = "editor",
  compact = false,
}: StarterPickerProps): JSX.Element {
  const rootRef = useRef<HTMLElement | null>(null);
  const [state, setState] = useState<LoadState>({ kind: "idle" });
  // Manual recovery counter: bumping it re-runs the effect (and so
  // `loadStarters`) without remounting the section or the editor. It
  // is the only way a second load ever happens; a successful load
  // never bumps it, so nothing refetches on its own.
  const [retryTrigger, setRetryTrigger] = useState(0);
  // The consumer card whose example run is open, if any. In memory only.
  const [exampleId, setExampleId] = useState<string | null>(null);
  const consumer = variant === "consumer";

  useEffect(() => {
    const element = rootRef.current;
    let cancelled = false;
    const load = (): void => {
      if (cancelled) {
        return;
      }
      setState({ kind: "loading" });
      loadStarters()
        .then((catalogue) => {
          if (cancelled) {
            return;
          }
          // A catalogue that reports version "0" or ships no rows is
          // the explicit empty state — not an error, and never a
          // fallback to hardcoded example rows.
          setState({
            kind: "loaded",
            examples:
              catalogue.catalogue_version === "0" ? [] : catalogue.examples,
          });
        })
        .catch((err: unknown) => {
          if (cancelled) {
            return;
          }
          setState({
            kind: "error",
            message: err instanceof Error ? err.message : String(err),
          });
        });
    };
    if (eager || retryTrigger > 0) {
      load();
      return () => {
        cancelled = true;
      };
    }
    if (!element || typeof IntersectionObserver === "undefined") {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            observer.disconnect();
            load();
          }
        }
      },
      { root: null, rootMargin: "0px", threshold: 0 },
    );
    observer.observe(element);
    return () => {
      cancelled = true;
      observer.disconnect();
    };
  }, [loadStarters, retryTrigger, eager]);

  const visibleExamples =
    state.kind === "loaded"
      ? consumer
        ? orderConsumerStarterExamples(state.examples)
        : state.examples
      : [];

  return (
    <section
      ref={rootRef}
      className={
        consumer
          ? "kbot-starter-picker kbot-starter-picker--consumer"
          : "kbot-starter-picker"
      }
      data-testid="starter-picker"
      data-variant={variant}
      data-compact={compact || undefined}
      aria-label={consumer ? "Free paper strategies" : "Free starter examples"}
    >
      {consumer ? null : (
        <>
          <h3 className="kbot-starter-picker__title">Free Starter Examples</h3>
          <p className="kbot-starter-picker__hint">
            {compact
              ? "Choosing another starter replaces unsaved edits."
              : "Choose an example to edit a copy. The original stays read-only."}
          </p>
        </>
      )}
      {state.kind === "error" ? (
        <div className="kbot-starter-picker__error-row">
          <p
            className="kbot-starter-picker__error"
            data-testid="starter-picker-error"
            role="alert"
            aria-live="polite"
          >
            Could not load starter examples: {state.message}
          </p>
          <button
            type="button"
            className="kbot-starter-picker__retry"
            data-testid="starter-picker-retry"
            onClick={() => {
              setRetryTrigger((trigger) => trigger + 1);
            }}
          >
            Retry starter examples
          </button>
        </div>
      ) : null}
      {state.kind === "idle" || state.kind === "loading" ? (
        <p className="kbot-starter-picker__status" role="status" data-testid="starter-picker-loading">
          Loading starter examples…
        </p>
      ) : null}
      {state.kind === "loaded" && visibleExamples.length === 0 ? (
        <p
          className="kbot-starter-picker__empty"
          data-testid="starter-picker-empty"
        >
          No starter examples available
        </p>
      ) : null}
      {state.kind === "loaded" && visibleExamples.length > 0 ? (
        <ul className="kbot-starter-picker__list">
          {visibleExamples.map((example) => {
            // In a consumer card the starter sits in its row; elsewhere it is the row.
            const Item = consumer ? "div" : "li";
            const card = consumer
              ? consumerCardForExample(example)
              : {
                  id: example.id,
                  // Display only (M41.15): the pick still hands over the catalogue's own label.
                  title: formatStrategyName(example.id, example.label),
                  description: example.description,
                };
            const pickPayload: StarterExample = consumer
              ? {
                  ...example,
                  label: card.title,
                  description: card.description,
                }
              : example;
            const item = (
              <Item
                key={example.id}
                className="kbot-starter-picker__item"
                data-testid={`starter-picker-item-${example.id}`}
              >
                {!compact ? (
                  <>
                    <span className="kbot-starter-picker__item-label">
                      {card.title}
                    </span>
                    <span className="kbot-starter-picker__item-description">
                      {card.description}
                    </span>
                  </>
                ) : null}
                <button
                  type="button"
                  className="kbot-starter-picker__action"
                  aria-label={`Use ${card.title}`}
                  title={compact ? card.description : undefined}
                  onClick={() => onPick(pickPayload)}
                >
                  {compact ? card.title : "Use"}
                </button>
              </Item>
            );
            if (!consumer) return item;
            // A consumer card is its list row: the starter with its one Use, then its example run.
            const open = exampleId === example.id;
            const slot = `starter-picker-example-${example.id}`;
            return (
              <li key={example.id} className="kbot-starter-picker__row">
                {item}
                <StarterRunToggle
                  title={card.title}
                  open={open}
                  controls={slot}
                  onToggle={() => setExampleId(open ? null : example.id)}
                />
                {open ? (
                  <StarterRunSlot domId={slot} id={example.id} title={card.title} pack={example.pack} level={3} />
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : null}
    </section>
  );
}
