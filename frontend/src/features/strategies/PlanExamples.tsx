import { lazy, Suspense, useEffect, useId, useRef, useState, type JSX, type KeyboardEvent } from "react";
import type { Pack } from "./client";
import type { StarterExample } from "./StarterPicker.client";
import shipped from "./planExamples.json";
import "./PlanExamples.signal.css";

/**
 * One shipped 1.1 plan and what it does, in plain words. These are not the
 * catalogue starters: they ship in this bundle, so opening one reads nothing
 * from the network, and the starter list and its count stay as they are.
 */
export type PlanExample = {
  key: string;
  title: string;
  does: string;
  needs: string;
  cap: string;
  /** Run opens it as scheduled paper, or it has only its replay in Strategies. */
  runs: "scheduled" | "replay";
  pack: Pack;
};

export const PLAN_EXAMPLES: ReadonlyArray<PlanExample> = Object.entries(
  shipped as unknown as Record<string, Omit<PlanExample, "key">>,
).map(([key, example]) => ({ key, ...example }));

/** The editor's text right after opening an example: the bytes its draft path writes. */
export function planExampleBytes(example: PlanExample): string {
  return JSON.stringify(example.pack, null, 2);
}

const UNCHANGED = new Set(PLAN_EXAMPLES.map(planExampleBytes));

/** Where the example can run today, from the panel the Editor shows for it. */
export function whereItRuns(example: PlanExample): string {
  if (example.runs === "scheduled") {
    return (
      "Scheduled paper, in Run. Save it, Validate it, then Open in Run to choose a simulated " +
      "balance and start it. It checks each hourly close once the hourly check is on. " +
      "Research can't backtest it."
    );
  }
  const execution = example.pack.execution as Record<string, unknown>;
  const panel = "grid" in execution ? "Grid" : "basket" in execution ? "Basket" : "Margin";
  return (
    `Replay only, on a recording you supply. Save it and Validate it, then use ${panel} replay ` +
    "under Run this strategy. Run can't open it and Research can't backtest it."
  );
}

// Two example runs of the chosen plan. They and their saved file load on first open (docs/offline-examples.md).
const RunPanel = lazy(() => import("./PlanExampleRunPanel").catch(() => ({ default: RunsUnavailable })));

function RunsUnavailable(): JSX.Element {
  return <p role="alert">The example runs could not load. Reload the page to try again.</p>;
}

export type PlanExamplesProps = {
  /** The Editor's existing draft path: a new, unsaved draft that is never a reopen. */
  onOpen: (example: StarterExample) => void;
  /** The text in the editor now. */
  draft: string;
  /** The editor holds text that no saved revision has. */
  unsavedWork: boolean;
};

/**
 * Plan examples in Strategies. Folded by default; nothing below the summary
 * mounts until the first open. Opening an example only fills the editor:
 * it saves, validates and arms nothing. Over unsaved work it asks first.
 */
export function PlanExamples({ onOpen, draft, unsavedWork }: PlanExamplesProps): JSX.Element {
  const [mounted, setMounted] = useState(false);
  const [key, setKey] = useState(PLAN_EXAMPLES[0].key);
  const [confirming, setConfirming] = useState(false);
  const [opened, setOpened] = useState<string | null>(null);
  const [runsOpen, setRunsOpen] = useState(false);
  const openRef = useRef<HTMLButtonElement | null>(null);
  const keepRef = useRef<HTMLButtonElement | null>(null);
  const ids = useId();
  const example = PLAN_EXAMPLES.find((row) => row.key === key) ?? PLAN_EXAMPLES[0];
  const openedExample = PLAN_EXAMPLES.find((row) => row.key === opened) ?? null;
  // Said only while the editor still holds that example's untouched, unsaved text.
  const announced =
    openedExample !== null && unsavedWork && draft === planExampleBytes(openedExample) ? openedExample : null;

  useEffect(() => {
    if (confirming) {
      keepRef.current?.focus();
    }
  }, [confirming]);

  const open = (): void => {
    onOpen({ id: String(example.pack.id), label: example.title, description: example.does, pack: example.pack });
    setOpened(example.key);
    setConfirming(false);
    openRef.current?.focus();
  };
  const keep = (): void => {
    setConfirming(false);
    openRef.current?.focus();
  };
  const handleOpen = (): void => {
    if (unsavedWork && !UNCHANGED.has(draft)) {
      setConfirming(true);
      return;
    }
    open();
  };
  const handleConfirmKey = (event: KeyboardEvent<HTMLDivElement>): void => {
    if (event.key === "Escape") {
      event.preventDefault();
      keep();
    }
  };

  return (
    <details
      className="kbot-plan-examples"
      data-testid="plan-examples"
      onToggle={(event) => {
        if (event.currentTarget.open) {
          setMounted(true);
        }
      }}
    >
      <summary className="kbot-plan-examples__summary">
        <span className="kbot-plan-examples__title">
          <span className="kbot-strategy-editor__chevron" aria-hidden="true" />
          Plan examples
        </span>
        <span className="kbot-plan-examples__note">
          Recurring buys, grids, a basket and margin positions, to open as a draft
        </span>
      </summary>
      {mounted ? (
        <div className="kbot-plan-examples__body">
          <p className="kbot-strategy-editor__hint">
            Each example is a complete plan that shows how one kind of order works. Opening one puts a copy in
            the editor as a new draft. It saves, validates and starts nothing, and your saved revisions stay in the
            Library.
          </p>
          <p className="kbot-strategy-editor__hint">
            In every example the entry rule (the average of the last two hourly closes is above zero) is always
            true once two closes exist, and the exit rule (a close at or below zero) never is, so it trades
            whenever its plan allows. That shows how the orders work. It is not a trading signal, and its prices
            and amounts are illustrative, not advice.
          </p>
          <label className="kbot-strategy-editor__field" htmlFor={`${ids}-choice`}>
            <span className="kbot-strategy-editor__field-label">Example plan</span>
            <select
              id={`${ids}-choice`}
              className="kbot-strategy-editor__input"
              value={key}
              onChange={(event) => {
                setKey(event.target.value);
                setConfirming(false);
                // Focus stays here: another example's runs open only when asked for.
                setRunsOpen(false);
              }}
            >
              {PLAN_EXAMPLES.map((row) => (
                <option key={row.key} value={row.key}>
                  {row.title}
                </option>
              ))}
            </select>
          </label>
          <dl className="kbot-plan-examples__facts" data-testid="plan-examples-facts">
            <dt>What it does</dt>
            <dd>{example.does}</dd>
            <dt>What it needs</dt>
            <dd>{example.needs}</dd>
            <dt>Spending cap</dt>
            <dd>{example.cap}</dd>
            <dt>Where it runs now</dt>
            <dd>{whereItRuns(example)}</dd>
          </dl>
          {/* The label says the state, so no aria-expanded repeats it; the name says whose runs they are. */}
          <button
            type="button"
            className="starter-run-toggle"
            aria-label={`${runsOpen ? "Close example runs" : "Compare two example runs"} of ${example.title}`}
            aria-controls={runsOpen ? `${ids}-runs` : undefined}
            onClick={(event) => {
              // Closing removes whatever had focus inside the runs. Keep it here, even in Safari.
              if (runsOpen) {
                event.currentTarget.focus();
              }
              setRunsOpen(!runsOpen);
            }}
          >
            {runsOpen ? "Close example runs" : "Compare two example runs"}
          </button>
          {runsOpen ? (
            <div id={`${ids}-runs`} className="starter-run-slot">
              <Suspense fallback={<p role="status">Loading the example runs…</p>}>
                <RunPanel key={example.key} example={example} />
              </Suspense>
            </div>
          ) : null}
          <div className="kbot-strategy-editor__actions">
            <button
              type="button"
              ref={openRef}
              className="kbot-strategy-editor__action"
              data-testid="plan-examples-open"
              onClick={handleOpen}
            >
              Open {example.title} as a draft
            </button>
          </div>
          {confirming ? (
            <div
              className="kbot-plan-examples__confirm"
              role="group"
              aria-labelledby={`${ids}-question`}
              onKeyDown={handleConfirmKey}
            >
              <p id={`${ids}-question`} className="kbot-plan-examples__question">
                Replace the draft in the editor with {example.title}? Changes you haven't saved are lost. Saved
                revisions stay in the Library.
              </p>
              <div className="kbot-strategy-editor__actions">
                <button type="button" ref={keepRef} className="kbot-strategy-editor__action" onClick={keep}>
                  Keep my draft
                </button>
                <button type="button" className="kbot-strategy-editor__action" onClick={open}>
                  Replace the draft
                </button>
              </div>
            </div>
          ) : null}
          <p className="kbot-strategy-editor__hint kbot-plan-examples__status" role="status" data-testid="plan-examples-status">
            {announced
              ? `${announced.title} is in the editor as a new draft. Nothing is saved or started yet. ` +
                "Its rules are in Technical JSON."
              : ""}
          </p>
        </div>
      ) : null}
    </details>
  );
}
