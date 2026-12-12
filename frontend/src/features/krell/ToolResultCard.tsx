/**
 * Krell's tool calls as plain-words activity (M38.17, M39.6, M39.24). Contract: KRELL-SIGNAL-20261010.
 *
 * Drawn only from a tool result the engine sent, never from model text, so
 * nothing Krell writes can make an "Armed" card. The outcome comes from
 * `result.ok`, `effect`, `code` and `message`; each step reads as one line
 * from `toolPhrases.ts`. A name the map does not know shows in words and
 * quoted, as `Ran "name"`, so a model-chosen name never reads as an outcome.
 * The honesty pills come from `result.labels` exactly.
 *
 * Each card is a group named by its head, one plain sentence that reads the
 * same on screen and to a screen reader: "Armed on paper", "Refused: No price
 * data for BTC/USD 4h yet". There is no "Tool:" label and no hidden text.
 *
 * Consecutive ordinary steps in one reply collapse into "N steps", which
 * expands to one line each; their pills stay on the summary line. A refusal,
 * a call that needs confirm, a call still running or of unclear outcome, and
 * the Armed card stay visible on their own.
 */
import { useId, useState, type JSX, type ReactNode } from "react";
import { useVenueMatrixRead } from "../../api/venueNames";
import type { KrellToolResult } from "./client";
import { UNCLEAR_OUTCOME } from "./ConfirmCard";
import type { KrellItem } from "./KrellConversationProvider";
import { attemptLine, confirmLine, doneLine, refusalLine, runningLine, type AskedMarket } from "./toolPhrases";

const LABELS = new Map([
  ["simulated", "Simulated"],
  ["not_advice", "Not financial advice"],
  ["paper", "Paper"],
]);

function str(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

/** One tool call as the log holds it. */
export type ToolStep = {
  key: string;
  /** The tool's name as the engine showed it. */
  name: string;
  /** The engine's result, or null while the call runs. */
  result: KrellToolResult | null;
  /** The stream that started this call has ended: with no result, it is unclear whether it ran. */
  ended?: boolean;
  /** The pair and timeframe the call sent, if any. */
  asked?: AskedMarket;
};

type Kind = "step" | "armed" | "confirm" | "refused" | "running" | "unclear";

function kindOf({ name, result, ended }: ToolStep): Kind {
  // No result once its stream has ended: the call may or may not have run.
  if (result === null) return ended ? "unclear" : "running";
  if (result.effect === "needs_confirm") return "confirm";
  if (result.ok !== true) return "refused";
  return str(result.tool) === "paper_arm" ? "armed" : "step";
}

/** One pill per known label in `result.labels`, in order, each once. */
function labelsOf(results: Array<KrellToolResult | null>): string[] {
  const shown: string[] = [];
  for (const result of results) {
    for (const label of Array.isArray(result?.labels) ? result.labels : []) {
      const text = typeof label === "string" ? LABELS.get(label) : undefined;
      if (text && !shown.includes(text)) shown.push(text);
    }
  }
  return shown;
}

function Pills({ labels }: { labels: string[] }): JSX.Element | null {
  if (labels.length === 0) return null;
  return (
    <ul className="kbot-krell__pills" aria-label="Result labels">
      {labels.map((label) => (
        <li key={label} className="kbot-krell__pill" data-testid="krell-label">
          {label}
        </li>
      ))}
    </ul>
  );
}

export type ToolResultCardProps = {
  /** The tool's name as the engine showed it. */
  name: string;
  /** The engine's result, or null while the call runs. */
  result: KrellToolResult | null;
  /** The stream that started this call has ended: with no result, it is unclear whether it ran. */
  ended?: boolean;
  /** The pair and timeframe the call sent, if any. */
  asked?: AskedMarket;
};

/** A card: a group named by its head, which is one plain sentence. */
function Card({
  refused = false,
  busy = false,
  head,
  children,
}: {
  refused?: boolean;
  busy?: boolean;
  head: ReactNode;
  children?: ReactNode;
}): JSX.Element {
  const headId = useId();
  return (
    <div
      className={refused ? "kbot-krell__card kbot-krell__card--refused" : "kbot-krell__card"}
      role="group"
      aria-labelledby={headId}
      aria-busy={busy || undefined}
    >
      <p className="kbot-krell__card-head" id={headId}>
        {head}
      </p>
      {children}
    </div>
  );
}

function Line({ text }: { text: string }): JSX.Element {
  return <span className="kbot-krell__card-line">{text}</span>;
}

/** One call as a card of its own. */
export function ToolResultCard({ name, result, ended = false, asked }: ToolResultCardProps): JSX.Element {
  // A line may name a venue; render again when the venue matrix's read changes.
  useVenueMatrixRead();
  const kind = kindOf({ key: "", name, result, ended });
  const labels = labelsOf([result]);
  if (result === null) {
    if (kind === "running") return <Card busy head={<Line text={runningLine(name)} />} />;
    // What it tried, then that it may have run: "Arming on paper: Couldn't tell whether it ran. …"
    return (
      <Card
        head={
          <>
            <Line text={attemptLine(name)} />
            {": "}
            <span className="kbot-krell__card-outcome">{UNCLEAR_OUTCOME}</span>
          </>
        }
      />
    );
  }
  if (kind === "armed") {
    // The one outcome a person acts on: its own card, never folded into "N steps".
    return (
      <Card head={<span className="kbot-krell__card-outcome">{doneLine(name, result)}</span>}>
        <Pills labels={labels} />
      </Card>
    );
  }
  if (kind === "confirm") {
    return (
      <Card head={<Line text={confirmLine(name, result)} />}>
        <Pills labels={labels} />
      </Card>
    );
  }
  if (kind === "refused") {
    const message = str(result.message);
    // The outcome first: "Refused: No price data for BTC/USD 4h yet".
    return (
      <Card
        refused
        head={
          <>
            <span className="kbot-krell__card-outcome">{result.effect === "refused" ? "Refused" : "Did not complete"}</span>
            {": "}
            <Line text={refusalLine(name, result, asked)} />
          </>
        }
      >
        <Pills labels={labels} />
        <p className="kbot-krell__card-detail">
          {message ? `${message} ` : null}
          <code className="kbot-krell__code">{str(result.code, "unknown")}</code>
        </p>
      </Card>
    );
  }
  return (
    <Card head={<Line text={doneLine(name, result)} />}>
      <Pills labels={labels} />
    </Card>
  );
}

/** "3 steps" over its pills; the one line per step is shown on request. */
function StepGroup({ steps }: { steps: ToolStep[] }): JSX.Element {
  // A step's line may name a venue; render again when the venue matrix's read changes.
  useVenueMatrixRead();
  const [open, setOpen] = useState(false);
  const listId = useId();
  const results = steps.map((step) => step.result);
  return (
    <div className="kbot-krell__card kbot-krell__steps">
      <div className="kbot-krell__steps-head">
        <button
          type="button"
          className="kbot-krell__steps-toggle"
          aria-expanded={open}
          aria-controls={listId}
          onClick={() => setOpen((value) => !value)}
        >
          <span className="kbot-krell__steps-chevron" aria-hidden="true">
            {open ? "▾" : "▸"}
          </span>
          {steps.length === 1 ? "1 step" : `${steps.length} steps`}
        </button>
        <Pills labels={labelsOf(results)} />
      </div>
      <ol id={listId} className="kbot-krell__step-list" hidden={!open}>
        {steps.map((step) => (
          <li key={step.key} className="kbot-krell__step">
            <span className="kbot-krell__sr">Done: </span>
            {doneLine(step.name, step.result as KrellToolResult)}
          </li>
        ))}
      </ol>
    </div>
  );
}

/**
 * The list items for a run of consecutive tool calls in one reply: ordinary
 * steps grouped, everything else a card of its own, in the order they came.
 */
export function ToolSteps({ steps }: { steps: ToolStep[] }): JSX.Element {
  const rows: JSX.Element[] = [];
  let run: ToolStep[] = [];
  const flush = (): void => {
    if (run.length === 0) return;
    rows.push(
      <li key={run[0].key} className="kbot-krell__card-row" data-testid="krell-item-tool">
        <StepGroup steps={run} />
      </li>,
    );
    run = [];
  };
  for (const step of steps) {
    if (kindOf(step) === "step") {
      run.push(step);
      continue;
    }
    flush();
    rows.push(
      <li key={step.key} className="kbot-krell__card-row" data-testid="krell-item-tool">
        <ToolResultCard name={step.name} result={step.result} ended={step.ended} asked={step.asked} />
      </li>,
    );
  }
  flush();
  return <>{rows}</>;
}

/** The log's rows with each run of consecutive tool calls folded into one unit. */
export type NonToolItem = Exclude<KrellItem, { kind: "tool" }>;
export type LogUnit<T> = { kind: "row"; row: T & { item: NonToolItem } } | { kind: "tools"; key: string; steps: ToolStep[] };

/** A reply's consecutive tool calls become one unit; any other item (Krell's text, a card) ends the run. */
export function groupToolRows<T extends { item: KrellItem }>(rows: T[]): Array<LogUnit<T>> {
  const units: Array<LogUnit<T>> = [];
  for (const row of rows) {
    const { item } = row;
    if (item.kind !== "tool") {
      units.push({ kind: "row", row: { ...row, item } });
      continue;
    }
    const step: ToolStep = { key: item.key, name: item.name, result: item.result, ended: item.ended, asked: item.asked };
    const last = units[units.length - 1];
    if (last?.kind === "tools") last.steps.push(step);
    else units.push({ kind: "tools", key: item.key, steps: [step] });
  }
  return units;
}
