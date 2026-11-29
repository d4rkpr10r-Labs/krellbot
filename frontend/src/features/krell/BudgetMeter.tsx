/**
 * Krell's token budget (M38.17). Contract: KRELL-SIGNAL-20261010.
 *
 * Conversation and month usage against the operator's limits, as the engine
 * reports them: the tokens providers reported, never an estimate (M39.8).
 * Once a limit is reached the engine sends nothing more to the model, and
 * this says where to raise it.
 *
 * M39.8 (owner decision 6): the chat shows only the context ring, so the
 * usage rows (`BudgetMeter`) live in Settings → Usage. The chat keeps just
 * `BudgetReached`, the line shown once a limit is hit.
 */
import type { JSX } from "react";
import type { KrellBudget } from "./client";
import "./krell.css";

/** Grouped for the person's locale. */
const NUMBER = new Intl.NumberFormat();
export const BUDGET_REACHED = "Token budget reached. Raise it in Settings → Agents & limits.";

function Usage({ label, used, limit }: { label: string; used: number; limit: number }): JSX.Element {
  const text = `${NUMBER.format(used)} of ${NUMBER.format(limit)} tokens`;
  const max = Math.max(limit, 1);
  // The engine's rule: a limit is reached once used >= limit, so a limit of 0 is always reached.
  const reached = used >= limit;
  return (
    <div className="kbot-krell__budget-row">
      <span className="kbot-krell__budget-label">{label}</span>
      <span className="kbot-krell__budget-count">{text}</span>
      <meter
        className="kbot-krell__budget-bar"
        min={0}
        max={max}
        value={reached ? max : used}
        aria-label={`${label}: ${text}`}
      />
    </div>
  );
}

/** The one budget line the chat shows: a limit is reached, and where to raise it. */
export function BudgetReached(): JSX.Element {
  return (
    <p className="kbot-krell__line kbot-krell__line--error" role="status" data-testid="krell-budget-reached">
      {BUDGET_REACHED}
    </p>
  );
}

export function BudgetMeter({ budget }: { budget: KrellBudget }): JSX.Element {
  return (
    <section className="kbot-krell__budget" data-testid="krell-budget" aria-label="Krell's token budget">
      <Usage label="This conversation" used={budget.conversation_used} limit={budget.conversation_limit} />
      <Usage label="This month" used={budget.month_used} limit={budget.month_limit} />
      {budget.exhausted ? (
        <p className="kbot-krell__line kbot-krell__line--error" role="status">
          {BUDGET_REACHED}
        </p>
      ) : null}
    </section>
  );
}
