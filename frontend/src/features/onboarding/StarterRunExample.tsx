import { lazy, Suspense, type JSX } from "react";
import type { StarterRunPanelProps } from "./StarterRunPanel";
import "./StarterRunExample.signal.css";

/*
 * A starter card's example run (docs/offline-examples.md). The card shows the toggle; the surface keeps
 * which starter's example is open, one at a time, and where it opens. The saved simulations load on
 * first open, not with the wizard or the chooser.
 */

const Panel = lazy(() => import("./StarterRunPanel").catch(() => ({ default: ExampleUnavailable })));

function ExampleUnavailable(): JSX.Element {
  return <p role="alert">The example run could not load. Reload the page to try again.</p>;
}

/** The label says the state, so no aria-expanded repeats it; the name says whose example it is. */
export function StarterRunToggle({ title, open, controls, onToggle }: {
  title: string;
  open: boolean;
  /** The id of the element the example opens in. */
  controls: string;
  onToggle: () => void;
}): JSX.Element {
  const label = open ? "Close example run" : "See an example run";
  return (
    <button
      type="button"
      className="starter-run-toggle"
      aria-label={`${label} of ${title}`}
      aria-controls={open ? controls : undefined}
      onClick={(event) => {
        // Closing removes whatever had focus inside the example. Keep it here, even where a click does
        // not focus a button (Safari).
        if (open) event.currentTarget.focus();
        onToggle();
      }}
    >
      {label}
    </button>
  );
}

/** Where the open example shows. */
export function StarterRunSlot({ domId, ...panel }: StarterRunPanelProps & { domId: string }): JSX.Element {
  return (
    <div id={domId} className="starter-run-slot">
      <Suspense fallback={<p role="status">Loading the example run…</p>}>
        <Panel key={panel.id} {...panel} />
      </Suspense>
    </div>
  );
}
