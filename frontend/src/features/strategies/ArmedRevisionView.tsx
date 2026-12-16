/**
 * The strategy an armed run is using, read-only (M46.A1).
 *
 * Strategies opens here instead of an empty draft while a paper or live run
 * is armed and no draft is open. Nothing on this view edits the running
 * revision: "Make an editable copy" starts a new unsaved draft from its bytes,
 * and "Start a new strategy" opens today's empty draft.
 *
 * The run names its revision by exact bytes. When the workstation can't
 * verify that the run uses a saved revision, the view names none as running.
 */
import type { JSX } from "react";
import { marketDisplayName, useVenueMatrixRead } from "../../api/venueNames";
import { NameDetails } from "../../components/format/NameDetails";
import { formatStrategyName } from "../../components/format/strategyName";
import "./ArmedRevisionView.signal.css";
import type { ArmedRevision } from "./armedRevision";
import { StrategyExplanation } from "./StrategyExplanation";

export type ArmedRevisionViewProps = {
  armed: ArmedRevision;
  /** Offered only when the running revision is known. */
  onMakeCopy: () => void;
  onStartNew: () => void;
};

const MODE_LINE = {
  paper: "Running on paper",
  live: "Running live",
} as const;

/** The strategy's one name (M41.15), from the running bytes' id and label. */
function strategyName(bytes: string): string {
  try {
    const pack = JSON.parse(bytes) as Record<string, unknown>;
    const id = typeof pack.id === "string" ? pack.id : null;
    const label = typeof pack.label === "string" ? pack.label.trim() : null;
    const name = formatStrategyName(id, label);
    if (name !== "") {
      return name;
    }
  } catch {
    // Unparseable bytes still show below, exactly as stored.
  }
  return "Untitled strategy";
}

/** The stored bytes, indented for reading when they parse; exactly as stored otherwise. */
function readableJson(bytes: string): string {
  try {
    return JSON.stringify(JSON.parse(bytes), null, 2);
  } catch {
    return bytes;
  }
}

export function ArmedRevisionView({ armed, onMakeCopy, onStartNew }: ArmedRevisionViewProps): JSX.Element {
  // The market names its venue from the venue matrix; render again when its read changes.
  const venueMatrix = useVenueMatrixRead();
  const { revision, mode, venue, pair } = armed;
  if (revision === null) {
    return <UnknownRevisionView armed={armed} onStartNew={onStartNew} />;
  }
  return (
    <div className="kbot-armed-revision" data-testid="strategies-armed-revision" data-armed-mode={mode}>
      <header className="kbot-strategy-editor__head">
        <div className="kbot-strategy-editor__head-copy">
          <p className="kbot-armed-revision__mode" data-testid="strategies-armed-mode">
            {MODE_LINE[mode]}
          </p>
          <h2 className="kbot-strategy-editor__title" data-testid="strategies-armed-name">
            {strategyName(revision.bytes)}
          </h2>
          <p className="kbot-strategy-editor__intro">
            This is the saved revision this run uses, shown read-only. Changes go in an editable
            copy; the run keeps its rules until you arm something else.
          </p>
        </div>
        <div className="kbot-strategy-editor__head-actions">
          <button
            type="button"
            className="kbot-strategy-editor__action kbot-strategy-editor__action--primary"
            data-testid="strategies-armed-copy"
            onClick={onMakeCopy}
          >
            Make an editable copy
          </button>
          <button
            type="button"
            className="kbot-strategy-editor__action kbot-strategy-editor__action--secondary"
            data-testid="strategies-armed-start-new"
            onClick={onStartNew}
          >
            Start a new strategy
          </button>
        </div>
      </header>
      <dl className="kbot-armed-revision__facts" data-testid="strategies-armed-facts">
        <div className="kbot-armed-revision__fact">
          <dt>Market</dt>
          <dd>
            {marketDisplayName({ venue, pair }, venueMatrix)}
            <NameDetails venue={venue} pair={pair} testId="strategies-armed-market-details" />
          </dd>
        </div>
        <div className="kbot-armed-revision__fact">
          <dt>Revision</dt>
          <dd>
            <code data-testid="strategies-armed-revision-id">{revision.revision_id}</code>
          </dd>
        </div>
      </dl>
      <StrategyExplanation bytes={revision.bytes} revisionId={revision.revision_id} />
      <details className="kbot-armed-revision__technical" data-testid="strategies-armed-json">
        <summary className="kbot-armed-revision__technical-summary">Technical JSON (read-only)</summary>
        <pre className="kbot-armed-revision__json" tabIndex={0} aria-label="Running strategy JSON, read-only">
          {readableJson(revision.bytes)}
        </pre>
      </details>
    </div>
  );
}

/** Earlier arms of this strategy, listed without saying which, if any, the run uses. */
function armedBefore(count: number): string {
  return count === 1
    ? "You armed 1 saved revision of this strategy before."
    : `You armed ${count} saved revisions of this strategy before.`;
}

/** A run of this strategy is armed, but its revision can't be verified: name none as running. */
function UnknownRevisionView({
  armed,
  onStartNew,
}: {
  armed: ArmedRevision;
  onStartNew: () => void;
}): JSX.Element {
  const venueMatrix = useVenueMatrixRead();
  const { mode, venue, pair, packId, label, previouslyArmed } = armed;
  const strategy = formatStrategyName(packId, label);
  return (
    <div
      className="kbot-armed-revision"
      data-testid="strategies-armed-revision"
      data-armed-mode={mode}
      data-armed-revision="unknown"
    >
      <header className="kbot-strategy-editor__head">
        <div className="kbot-strategy-editor__head-copy">
          <p className="kbot-armed-revision__mode" data-testid="strategies-armed-mode">
            {MODE_LINE[mode]}
          </p>
          <h2 className="kbot-strategy-editor__title" data-testid="strategies-armed-name">
            {strategy || "Untitled strategy"}
          </h2>
          <p className="kbot-strategy-editor__intro" data-testid="strategies-armed-unknown">
            Strategies couldn&apos;t verify which saved revision this run uses, so its rules
            aren&apos;t shown here. {armedBefore(previouslyArmed.length)}
          </p>
        </div>
        <div className="kbot-strategy-editor__head-actions">
          <button
            type="button"
            className="kbot-strategy-editor__action kbot-strategy-editor__action--secondary"
            data-testid="strategies-armed-start-new"
            onClick={onStartNew}
          >
            Start a new strategy
          </button>
        </div>
      </header>
      <dl className="kbot-armed-revision__facts" data-testid="strategies-armed-facts">
        <div className="kbot-armed-revision__fact">
          <dt>Market</dt>
          <dd>
            {marketDisplayName({ venue, pair }, venueMatrix)}
            <NameDetails venue={venue} pair={pair} testId="strategies-armed-market-details" />
          </dd>
        </div>
        <div className="kbot-armed-revision__fact">
          <dt>Strategy</dt>
          <dd>
            {strategy === packId ? (
              // With no name but its slug, the slug is shown once, as the name.
              <code data-testid="strategies-armed-pack-id">{packId}</code>
            ) : (
              <>
                {strategy}
                <NameDetails
                  strategyId={packId}
                  testId="strategies-armed-strategy-details"
                  strategyIdTestId="strategies-armed-pack-id"
                />
              </>
            )}
          </dd>
        </div>
        <div className="kbot-armed-revision__fact">
          <dt>Armed before</dt>
          <dd>
            <ul className="kbot-armed-revision__candidates" data-testid="strategies-armed-candidates">
              {previouslyArmed.map((id) => (
                <li key={id}>
                  <code>{id}</code>
                </li>
              ))}
            </ul>
          </dd>
        </div>
      </dl>
    </div>
  );
}
