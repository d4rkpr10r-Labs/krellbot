import { SpotContract } from "../paper/PaperContract";
import { useId, useMemo, type JSX } from "react";
import {
  CLOSED_BARS_NOTE,
  conditionLeafTriggers,
  explainPack,
  FORMAT_LIMITS_NOTE,
  NOT_SUPPLIED,
  TRIGGER_KIND_WORDS,
  type ConditionExplanation,
  type ExplainResult,
  type OperatorFiringNote,
} from "./explainPack";
import { forwardKind } from "../paper/forwardSummary";
import {
  NUMBER_TOO_LARGE,
  NUMBER_TOO_LARGE_IN_REVISION,
  REPEATED_FIELD,
  REPEATED_FIELD_IN_REVISION,
} from "./packJson";
import { SpotSummary, spotSummary } from "../paper/RunSummary";
import { StrategyExplanationCsvExport } from "./StrategyExplanationCsvExport";
import "./StrategyExplanation.signal.css";

export type StrategyExplanationProps = {
  /** Stored revision bytes, exactly as saved/imported. */
  bytes: string;
  /** Saved revision id, or null when nothing has been saved yet. */
  revisionId: string | null;
};

function ConditionList({ condition }: { condition: ConditionExplanation }): JSX.Element {
  if (condition.kind === "group") {
    return (
      <li className="kbot-feature__strategy-explanation-condition-group">
        <span className="kbot-feature__strategy-explanation-condition-group-label">
          {condition.joiner === "all"
            ? "All of these are true:"
            : "Any of these is true:"}
        </span>
        <ul className="kbot-feature__strategy-explanation-condition-group-list">
          {condition.children.map((child, index) => (
            <ConditionList key={index} condition={child} />
          ))}
        </ul>
      </li>
    );
  }
  return <li>{condition.text}</li>;
}

/*
 * M31.10 · Trigger kinds: each entry and exit leaf with its kind, event or
 * state, as a list of its own. The "When it enters" and "When it exits"
 * lists above keep their text; the kind is never written into them.
 */
const TRIGGER_SIDES = [
  { side: "entry", label: "Entry" },
  { side: "exit", label: "Exit" },
] as const;

function TriggerKindList({
  entry,
  exit,
}: {
  entry: ConditionExplanation;
  exit: ConditionExplanation;
}): JSX.Element | null {
  const labelId = useId();
  const rows = TRIGGER_SIDES.flatMap(({ side, label }) =>
    conditionLeafTriggers(side === "entry" ? entry : exit).map((leaf) => ({ side, label, ...leaf })),
  );
  if (rows.length === 0) {
    return null;
  }
  return (
    <div className="kbot-feature__strategy-explanation-triggers">
      <span id={labelId} className="kbot-feature__strategy-explanation-triggers-label">
        Each rule is an event or a state:
      </span>
      <ul
        aria-labelledby={labelId}
        className="kbot-feature__strategy-explanation-list kbot-feature__strategy-explanation-list--conditions"
        data-testid="strategy-explanation-trigger-kinds"
      >
        {rows.map((row, index) => (
          <li
            key={`${row.side}-${index}`}
            className="kbot-feature__strategy-explanation-trigger"
            data-side={row.side}
            data-trigger={row.trigger}
          >
            <span className="kbot-feature__strategy-explanation-trigger-rule">
              {`${row.label}: ${row.text}`}
            </span>{" "}
            <span className="kbot-feature__strategy-explanation-trigger-kind">
              {TRIGGER_KIND_WORDS[row.trigger]}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// A grid or basket buys and sells at its own levels, targets and stops: the single-order limits do not apply.
const PLAN_TERMS_NOTE =
  "Entry and exit rules are checked only after a bar closes. Orders then follow the plan's own terms, as Before this paper run states.";

/**
 * When the rules fire and what the format cannot do: a block of its own,
 * apart from the entry and exit sentences, which stay as they are.
 */
function FiringBlock({
  notes,
  entry,
  exit,
  planTerms,
}: {
  notes: OperatorFiringNote[];
  entry: ConditionExplanation;
  exit: ConditionExplanation;
  planTerms: boolean;
}): JSX.Element {
  const headingId = useId();
  return (
    <div
      role="group"
      aria-labelledby={headingId}
      className="kbot-feature__strategy-explanation-firing"
      data-testid="strategy-explanation-firing"
    >
      <h4 id={headingId} className="kbot-feature__strategy-explanation-section">
        When the rules fire
      </h4>
      <TriggerKindList entry={entry} exit={exit} />
      {notes.length > 0 ? (
        <ul
          className="kbot-feature__strategy-explanation-list kbot-feature__strategy-explanation-list--conditions"
          data-testid="strategy-explanation-firing-notes"
        >
          {notes.map((note) => (
            <li key={note.key} data-trigger={note.trigger}>
              {note.text}
            </li>
          ))}
        </ul>
      ) : null}
      <p
        className="kbot-feature__strategy-explanation-detail"
        data-testid="strategy-explanation-format-limits"
      >
        {planTerms ? PLAN_TERMS_NOTE : `${FORMAT_LIMITS_NOTE} ${CLOSED_BARS_NOTE}`}
      </p>
    </div>
  );
}

/** What to fix in text that can't be explained though JSON.parse reads it (ADR 1117). */
const UNSTATED = {
  "repeated field": { saved: REPEATED_FIELD_IN_REVISION, unsaved: REPEATED_FIELD },
  "number too large": { saved: NUMBER_TOO_LARGE_IN_REVISION, unsaved: NUMBER_TOO_LARGE },
} as const;

function MetadataRow({ label, value }: { label: string; value: string | null }): JSX.Element {
  return (
    <p>
      {label}: {value ?? NOT_SUPPLIED}
    </p>
  );
}

export function StrategyExplanation({
  bytes,
  revisionId,
}: StrategyExplanationProps): JSX.Element {
  const explanation = useMemo<ExplainResult>(
    () => explainPack(bytes, revisionId),
    [bytes, revisionId],
  );
  // A forward grid or basket plan: its size and stop are the review's, never one order's.
  const plan = useMemo(() => {
    if (!explanation.parsed) return null;
    return forwardKind(JSON.parse(bytes)) ? spotSummary(bytes) : null;
  }, [bytes, explanation.parsed]);

  const savedLabel =
    explanation.savedStatus === "saved"
      ? `Saved revision ${explanation.revisionId}`
      : "No saved revision yet (showing stored draft content as unsaved)";

  return (
    <section
      role="region"
      aria-label="Strategy explanation"
      data-testid="strategy-explanation"
      className="kbot-feature__strategy-explanation-root"
    >
      <header className="kbot-feature__strategy-explanation-head">
        <h3 className="kbot-feature__strategy-explanation-title">
          What this revision trades
        </h3>
        <p
          role="status"
          aria-live="polite"
          aria-atomic="true"
          className="kbot-feature__strategy-explanation-revision"
          data-testid="strategy-explanation-revision"
        >
          {savedLabel}
        </p>
        <div className="kbot-feature__strategy-explanation-actions">
          <StrategyExplanationCsvExport result={explanation} disabled={!explanation.parsed} />
        </div>
      </header>

      {explanation.parsed && <SpotSummary bytes={bytes} />}
      {!explanation.parsed ? (
        <p
          role="status"
          className="kbot-feature__strategy-explanation-unparsed"
          data-testid="strategy-explanation-unparsed"
        >
          {explanation.unstated ? (
            UNSTATED[explanation.unstated][explanation.savedStatus]
          ) : explanation.savedStatus === "saved" ? (
            <>
              The saved content is not readable JSON, so its rules cannot be explained
              here. Nothing about it is assumed or invented.
            </>
          ) : (
            // The Editor's unsaved draft, mid-edit (M39.40): nothing is saved yet.
            "This draft isn't readable JSON yet, so its rules cannot be explained here. Nothing about it is assumed or invented."
          )}
        </p>
      ) : (
        <>
          <h4 className="kbot-feature__strategy-explanation-section">
            Stored details (as supplied, not verified)
          </h4>
          <div
            className="kbot-feature__strategy-explanation-metadata"
            data-testid="strategy-explanation-metadata"
          >
            <MetadataRow label="Label" value={explanation.metadata.label} />
            <MetadataRow label="Pack id" value={explanation.metadata.packId} />
            <MetadataRow label="Version" value={explanation.metadata.version} />
            <MetadataRow label="Author" value={explanation.metadata.author} />
            <MetadataRow label="Origin" value={explanation.metadata.origin} />
            <MetadataRow label="Timeframe" value={explanation.timeframe.text} />
          </div>

          <h4 className="kbot-feature__strategy-explanation-section">
            Indicators
          </h4>
          <ul
            className="kbot-feature__strategy-explanation-list"
            data-testid="strategy-explanation-indicators"
          >
            {explanation.indicators.map((indicator, index) => (
              <li
                key={indicator.name || `unknown-${index}`}
                className="kbot-feature__strategy-explanation-list-item"
                data-supported={indicator.supported ? "1" : "0"}
                role="listitem"
                aria-label={`${indicator.supported ? "Supported" : "Unsupported"} indicator: ${indicator.text}`}
              >
                {indicator.text}
              </li>
            ))}
          </ul>

          <h4 className="kbot-feature__strategy-explanation-section">
            When it enters
          </h4>
          <ul
            className="kbot-feature__strategy-explanation-list kbot-feature__strategy-explanation-list--conditions"
            data-testid="strategy-explanation-entry"
          >
            <ConditionList condition={explanation.entry} />
          </ul>

          <h4 className="kbot-feature__strategy-explanation-section">
            When it exits
          </h4>
          <ul
            className="kbot-feature__strategy-explanation-list kbot-feature__strategy-explanation-list--conditions"
            data-testid="strategy-explanation-exit"
          >
            <ConditionList condition={explanation.exit} />
          </ul>

          <FiringBlock
            notes={explanation.firing ?? []}
            entry={explanation.entry}
            exit={explanation.exit}
            planTerms={plan !== null}
          />

          <h4 className="kbot-feature__strategy-explanation-section">
            Markets
          </h4>
          <ul
            className="kbot-feature__strategy-explanation-list"
            data-testid="strategy-explanation-markets"
          >
            {explanation.markets.map((market, index) => (
              <li
                key={`${market.venue}-${market.pair}-${index}`}
                className="kbot-feature__strategy-explanation-list-item"
                data-supported={market.supported ? "1" : "0"}
                role="listitem"
                aria-label={`${market.supported ? "Supported" : "Unsupported"} market: ${market.text}`}
              >
                {market.text}
              </li>
            ))}
          </ul>

          {plan ? null : explanation.markets.map((market, index) => market.venue && market.pair ? (
            <SpotContract key={index} venue={market.venue} pair={market.pair} timeframe={explanation.timeframe.interval ?? ""} />
          ) : null)}

          {/* A grid or basket's size and stop are the review's own rows above: shown once. */}
          {plan ? null : (
            <>
              <h4 className="kbot-feature__strategy-explanation-section">
                Allocation and protection
              </h4>
              <p
                className="kbot-feature__strategy-explanation-detail"
                data-testid="strategy-explanation-allocation"
              >
                {explanation.allocation.text}
              </p>
              <p
                className="kbot-feature__strategy-explanation-detail"
                data-testid="strategy-explanation-stop"
              >
                {explanation.stop.text}
              </p>
            </>
          )}
          {!plan && explanation.stop.semantics !== undefined &&
          explanation.stop.semantics.length > 0 ? (
            <p
              className="kbot-feature__strategy-explanation-detail"
              data-testid="strategy-explanation-stop-semantics"
            >
              {explanation.stop.semantics.join(" ")}
            </p>
          ) : null}

          <p
            className="kbot-feature__strategy-explanation-performance"
            data-testid="strategy-explanation-performance"
          >
            {plan && plan.size !== "Unknown"
              ? "Research results and performance are not provided by this revision and are not stated here."
              : "Costs, research results and performance are not provided by this revision and are not stated here."}
          </p>

          {explanation.hasUnknowns || plan?.size === "Unknown" ? (
            <p
              role="status"
              className="kbot-feature__strategy-explanation-unknowns"
              data-testid="strategy-explanation-unknowns"
            >
              Some parts of this revision are unsupported in this explanation and
              shown as unknown above. The view does not decide whether the
              revision is valid or safe to run.
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}
