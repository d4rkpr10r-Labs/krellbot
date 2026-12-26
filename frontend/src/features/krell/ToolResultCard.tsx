/**
 * Krell's tool calls as plain-words activity (M38.17, M39.6, M39.24, M46.K9). Contract: KRELL-SIGNAL-20261010.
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
 * A refused card then says why and what to do next in plain words, from its
 * code (`PLAIN_REFUSALS`). The code and the engine's message, which are
 * written for the model, sit in a Details disclosure, closed at first. The
 * card only reads the result: what the model receives does not change.
 *
 * Consecutive ordinary steps in one reply collapse into "N steps", which
 * expands to one line each; their pills stay on the summary line. A refusal,
 * a call that needs confirm, a call still running or of unclear outcome, and
 * the Armed card stay visible on their own.
 */
import { useId, useState, type JSX, type ReactNode } from "react";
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

/** Why a call was refused, in plain words, and what the person can do next in the workstation. */
export type PlainRefusal = { why: string; next: string };

const AGENT_LIMITS = "Settings → Agents & limits";
const ASK_AGAIN = "Ask Krell to try again.";
const NEW_CARD = "Ask Krell again for a new card.";
const DIAGNOSTIC = "Prepare a diagnostic report in Settings → This computer.";

/**
 * One plain sentence and one next step per refusal code the engine can hand
 * a Krell card (M46.K9). Each says what the engine does for that code and
 * names only steps the workstation offers. The code and the engine's own
 * message, which speak to the model, stay in the card's Details.
 * `ToolResultCard.plainRefusal.test.tsx` reads the codes from the engine's
 * files, so a new code without a sentence fails there.
 */
const PLAIN_REFUSALS = new Map<string, PlainRefusal>([
  // Krell's own loop (krell_loop.py): calls it answers without running them.
  [
    "agent_tool_cap_reached",
    { why: "Krell reached the most tool calls it may make in one reply, so this one didn't run.", next: "Send Krell a message to carry on." },
  ],
  [
    "agent_repeat_refused",
    {
      why: "Krell repeated a call that was already refused in this reply, so Krellbot didn't send it again.",
      next: "See the earlier refusal for why, then ask Krell for something else.",
    },
  ],
  [
    "krell_tools_unavailable",
    {
      why: "Your AI model is connected for chat only, so Krell can't use Krellbot's tools with it.",
      next: "Connect a model marked Ready for Krell in Settings → AI model.",
    },
  ],
  [
    "krell_confirm_param_refused",
    {
      why: "Krell's call carried a confirm that only you can give, so it didn't run.",
      next: "Ask Krell to try again, then confirm on its card if you agree.",
    },
  ],
  ["krell_profile_invalid", { why: "Krell sent your profile in a form Krellbot doesn't take, so nothing was saved.", next: ASK_AGAIN }],
  ["krell_highlight_invalid", { why: "Krell named something on screen that Krellbot can't point at.", next: "Ask Krell to tell you where it is instead." }],
  // The tool core (core.py) and confirm tickets (confirm.py).
  ["mcp_key_read_refused", { why: "Krell can never read or export exchange keys.", next: "Manage your keys yourself in Settings → Exchange keys." }],
  ["mcp_live_arm_refused", { why: "Krell can never arm or use anything live, so this was refused.", next: "Ask Krell to do it on paper instead." }],
  ["mcp_unknown_tool", { why: "Krellbot has no tool by that name for Krell, so nothing ran.", next: "Ask Krell to try another way." }],
  [
    "mcp_invalid_request",
    { why: "Krellbot couldn't act on Krell's request as it was sent.", next: "Open Details for the reason, then ask Krell to try again." },
  ],
  [
    "agent_secret_param_refused",
    {
      why: "Krell's request had a field named like a password or key, which Krellbot never takes, so nothing ran.",
      next: "Ask Krell to try again without it.",
    },
  ],
  [
    "user_policy_denied",
    {
      why: "Paper arming is turned off, or Krellbot can't read your limits.",
      next: `In ${AGENT_LIMITS}, turn on Allow paper arming and choose Save limits, or choose Reset to default limits if your limits can't be read.`,
    },
  ],
  [
    "agent_tool_error",
    {
      why: "Something went wrong inside Krellbot during this call.",
      next: "Ask Krell to try again. If it keeps happening, prepare a diagnostic report in Settings → This computer.",
    },
  ],
  [
    "revision_too_large_for_paper",
    {
      why: "This saved revision's file is larger than 1 MiB, the most a paper run reads on each check, so nothing was armed.",
      next: "Ask Krell to save a smaller version of the strategy as a new revision, then arm that.",
    },
  ],
  ["agent_confirm_required", { why: "This needs your confirm, and Krellbot had no way to ask you here, so it didn't run.", next: ASK_AGAIN }],
  [
    "agent_confirm_unknown",
    {
      why: "That confirm was already used, was more than 10 minutes old, or was forgotten when Krellbot restarted, so nothing ran.",
      next: NEW_CARD,
    },
  ],
  ["agent_confirm_mismatch", { why: "The call no longer matched the card you confirmed, so nothing ran.", next: NEW_CARD }],
  // Agent limits (limits.py) and the operator policy (user_policy.py).
  [
    "agent_limit_venue",
    {
      why: "Your agent limits don't let agents arm on this venue.",
      next: `Ask Krell for another venue, or add this one under Venues agents may arm on in ${AGENT_LIMITS}.`,
    },
  ],
  [
    "agent_limit_pair",
    {
      why: "Your agent limits don't let agents arm this pair.",
      next: `Ask Krell for another pair, or add this one under Pairs agents may arm in ${AGENT_LIMITS}.`,
    },
  ],
  [
    "agent_limit_balance",
    {
      why: "The paper balance was missing or over your limit for agent arms.",
      next: `Ask Krell for a smaller balance, or raise Largest paper balance per agent arm in ${AGENT_LIMITS}.`,
    },
  ],
  [
    "agent_limit_risk_cap",
    {
      why: "The strategy risks more per trade than your agent limits allow, or its risk couldn't be read.",
      next: `Ask Krell for a strategy that risks less, or raise Largest risk cap (% of account) in ${AGENT_LIMITS}.`,
    },
  ],
  [
    "agent_limit_daily_loss_required",
    {
      why: "Your agent limits ask every agent arm to set a daily loss limit, and this one had none.",
      next: `Ask Krell to set a daily loss limit, or turn off Agent arms must set a daily loss limit in ${AGENT_LIMITS}.`,
    },
  ],
  [
    "agent_limit_max_arms",
    {
      why: "Agents already run as many strategies as your limits allow, or Krellbot couldn't count them.",
      next: `Stop an agent's paper run in Run, or raise Agent arms running at once in ${AGENT_LIMITS}.`,
    },
  ],
  [
    "agent_change_not_allowed",
    {
      why: "Your settings don't let Krell make this kind of change.",
      next: `If the strategy runs on paper, do it yourself in Run, or allow Krell under Changes agents may make to paper strategies in ${AGENT_LIMITS}.`,
    },
  ],
  ["agent_arm_unverified", { why: "Krellbot couldn't check or finish this arm, so it stopped it again.", next: ASK_AGAIN }],
  [
    "agent_arm_cleanup_failed",
    {
      why: "Krellbot couldn't make sure this arm was undone, so it may still be running on paper.",
      next: "Check Run, and stop the paper run there if it's listed.",
    },
  ],
  [
    "user_policy_invalid",
    { why: "Krellbot can't read your limits, so agents are locked out until they're fixed.", next: `Choose Reset to default limits in ${AGENT_LIMITS}.` },
  ],
  // Read tools (tools_read.py).
  ["agent_live_read_refused", { why: "This market runs live, and Krell reads paper markets only.", next: "Ask Krell about a paper market instead." }],
  ["agent_result_too_large", { why: "The answer was too large for Krellbot to pass to Krell.", next: "Ask Krell for a smaller part of it." }],
  [
    "unresolved_orders_unavailable",
    {
      why: "Krellbot couldn't read its order records, so it can't tell which orders are still waiting.",
      next: "Check Unresolved orders in Operations.",
    },
  ],
  ["market_snapshot_not_found", { why: "Krellbot hasn't stored prices for that market on this computer.", next: "Ask Krell to load its prices first." }],
  [
    "explain_bar_not_found",
    {
      why: "Krellbot has no record of a decision at that time.",
      next: "Ask Krell about a bar from a finished backtest or from a paper run that's armed now.",
    },
  ],
  ["tour_step_not_found", { why: "Krell asked for a part of the tour that doesn't exist.", next: "Ask Krell to show the tour from the start." }],
  [
    "explain_bar_pack_changed",
    {
      why: "The strategy's file changed after it was armed, so Krellbot can't say what the armed version decided.",
      next: "Ask Krell about a bar from a backtest instead.",
    },
  ],
  // Public prediction market reads (predictions/public_http.py, application/markets.py).
  ["invalid_market_request", { why: "Krell asked for a market or a page in a form Krellbot doesn't take.", next: ASK_AGAIN }],
  ["prediction_bad_response", { why: "The provider sent market data Krellbot couldn't use.", next: "Ask Krell to try again later." }],
  ["prediction_not_found", { why: "The provider has no data for that market.", next: "Ask Krell to check the market and try again." }],
  ["prediction_rate_limited", { why: "The provider is busy right now.", next: "Wait a little, then ask Krell again." }],
  ["prediction_upstream_error", { why: "The provider couldn't answer the request.", next: "Ask Krell to try again later." }],
  ["prediction_unavailable", { why: "Krellbot couldn't reach the provider's public market data.", next: "Ask Krell to try again in a little while." }],
  [
    "prediction_fixture_unavailable",
    { why: "Krellbot is reading saved sample market data instead of the provider, and that data can't be read.", next: DIAGNOSTIC },
  ],
  [
    "prediction_fixture_missing",
    { why: "Krellbot is reading saved sample market data instead of the provider, and it has nothing for this.", next: "Ask Krell about another market." },
  ],
  // Backtests (tools_research.py passes these research codes through).
  ["research_refused", { why: "Krellbot's research engine turned this backtest down.", next: "Ask Krell to check the strategy and the price data, then try again." }],
  ["missing_pack", { why: "The strategy file isn't a strategy Krellbot can read.", next: "Ask Krell to save the strategy as a draft and check it." }],
  ["invalid_pack", { why: "The strategy doesn't pass Krellbot's checks.", next: "Ask Krell to check the draft and fix what it finds." }],
  ["legacy_pack_not_runnable", { why: "The strategy is in an old format Krellbot no longer runs.", next: "Ask Krell to draft it again in the current format." }],
  [
    "pack_has_no_market",
    { why: "The strategy doesn't list this market.", next: "Ask Krell to use a market the strategy lists, or to add this one to the draft." },
  ],
  ["unknown_venue", { why: "Krellbot doesn't know that venue.", next: "Ask Krell to use a venue Krellbot supports." }],
  ["unsupported_timeframe", { why: "Krellbot can't backtest on that timeframe.", next: "Ask Krell to use 1h, 4h or 1d." }],
  [
    "gapped_data",
    {
      why: "The price data has missing or out-of-order candles.",
      next: "Ask Krell to load the prices again. If candles are only missing, Krell can also run it allowing gaps.",
    },
  ],
  ["empty_dataset", { why: "The price data has no candles for this pair in that window.", next: "Ask Krell to load prices for this pair, or to pick a wider window." }],
  ["no_dataset_and_no_fetch", { why: "The backtest had no price data to run on.", next: "Ask Krell to load prices for this market first." }],
  ["invalid_dataset", { why: "The price data couldn't be read as candles.", next: "Ask Krell to load the prices again." }],
  ["invalid_holdout", { why: "The held-out dates were incomplete or in the wrong order.", next: "Ask Krell to send both held-out dates, start first, or none." }],
  ["holdout_overlap", { why: "The test window overlaps the dates held back for a final check.", next: "Ask Krell for a test window outside the held-out dates." }],
  ["holdout_lock_changed", { why: "This strategy's held-out dates are already locked to other dates.", next: "Ask Krell to run it with the locked dates, or with none." }],
  [
    "holdout_locks_unreadable",
    { why: "Krellbot can't read its record of held-out dates, so it refuses research runs until that's restored.", next: DIAGNOSTIC },
  ],
  [
    "future_data",
    {
      why: "The strategy used prices from after the bar it decided on, so its results couldn't be trusted.",
      next: "Ask Krell to change the strategy so it decides on past prices only.",
    },
  ],
  ["numeric_out_of_range", { why: "The backtest's numbers grew past what Krellbot can count.", next: "Ask Krell to try a shorter window." }],
  // Loading prices (tools_research.py).
  ["load_candles_unsupported", { why: "Krellbot's public price feeds don't cover it.", next: "Ask Krell for a venue, pair and timeframe it can load." }],
  [
    "load_candles_unavailable",
    {
      why: "The venue didn't answer, was busy, or sent prices that didn't fit together. Nothing was loaded.",
      next: "Ask Krell to try again in a little while.",
    },
  ],
  ["load_candles_no_data", { why: "The venue sent no prices for that pair and timeframe.", next: "Check that the venue lists the pair, then ask Krell again." }],
  [
    "load_candles_would_replace",
    {
      why: "These prices don't join the longer series already stored, so loading them would replace it. Nothing was changed.",
      next: "Tell Krell whether to replace the stored prices.",
    },
  ],
  // Paper changes (tools_change.py) and paper arms, through the paper service (application/paper.py).
  [
    "agent_live_change_refused",
    {
      why: "This strategy isn't armed on paper, so Krell can't change it.",
      next: "Nothing was changed. Open Details to see what Krellbot sent.",
    },
  ],
  ["not_armed", { why: "Nothing is armed on that venue and pair.", next: "See what's running in Run, then ask Krell again." }],
  ["invalid_request", { why: "Krellbot's paper service turned this request down.", next: "Open Details for its reason, then ask Krell to try again." }],
  ["config_busy", { why: "Another change to your armed strategies was in progress.", next: "Wait a moment, then ask Krell to try again." }],
  ["kill_switch_engaged", { why: "The kill switch is on, so nothing can be armed.", next: "Check the kill switch in Operations." }],
  ["invalid_balance", { why: "The paper balance has to be more than zero.", next: "Ask Krell to arm it with a balance above zero." }],
  ["invalid_loss_limit", { why: "The daily loss limit has to be a percent above 0 and at most 100.", next: "Ask Krell to use a limit in that range." }],
  [
    "over_reserved",
    {
      why: "With your other paper runs, this would set aside more cash than the paper account holds.",
      next: "Stop paper runs you no longer need in Run to free their cash, then ask Krell again.",
    },
  ],
  [
    "venue_mode_conflict",
    {
      why: "Paper and live runs cannot share an exchange, even on different pairs.",
      next: "Open Details to see what to check in your saved runs.",
    },
  ],
  ["already_armed", { why: "A strategy is already armed on that venue and pair.", next: "If it's a paper run, stop it in Run first, or ask Krell for another pair." }],
  [
    "minimum_not_met",
    {
      why: "At this balance and risk per trade, each trade would be smaller than Krellbot's minimum.",
      next: "Ask Krell for a larger paper balance or more risk per trade.",
    },
  ],
  ["loss_limit_not_applied", { why: "Krellbot couldn't set the daily loss limit, so it undid the arm.", next: ASK_AGAIN }],
]);

/** What a refusal with a code this card does not know says: true of any refusal, and no more. */
const GENERAL_REFUSED: PlainRefusal = { why: "Krellbot turned this call down.", next: "Open Details to see what Krellbot sent." };
const GENERAL_FAILED: PlainRefusal = { why: "Krellbot couldn't finish this call.", next: "Open Details to see what Krellbot sent." };

/** The plain sentence and next step for a refusal code, or undefined for a code this card does not know. */
export function plainRefusal(code: string): PlainRefusal | undefined {
  return PLAIN_REFUSALS.get(code);
}

/** Every refusal code with a plain sentence of its own. */
export function plainRefusalCodes(): string[] {
  return [...PLAIN_REFUSALS.keys()];
}

/** A refused card's Details: the engine's code and message, as it sent them, closed at first. */
function RefusalDetails({ code, message }: { code: string; message: string }): JSX.Element {
  return (
    <details className="kbot-krell__details">
      <summary className="kbot-krell__details-toggle">
        <span className="kbot-krell__details-chevron" aria-hidden="true">
          ▸
        </span>
        Details
      </summary>
      <p className="kbot-krell__card-detail">
        {message ? `${message} ` : null}
        <code className="kbot-krell__code">{code}</code>
      </p>
    </details>
  );
}

/** One call as a card of its own. */
export function ToolResultCard({ name, result, ended = false, asked }: ToolResultCardProps): JSX.Element {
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
    const code = str(result.code, "unknown");
    const plain = plainRefusal(code) ?? (result.effect === "refused" ? GENERAL_REFUSED : GENERAL_FAILED);
    // The outcome first: "Refused: No price data for BTC/USD 4h yet". Then why and what to do, in plain words;
    // the engine's code and message, written for the model, wait in Details.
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
          {plain.why} {plain.next}
        </p>
        <RefusalDetails code={code} message={str(result.message)} />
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
