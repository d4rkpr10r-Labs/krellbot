/**
 * Krell's context ring (M39.8, owner decision 6). Contract: KRELL-SIGNAL-20261010.
 *
 * The chat's only usage display: a small ring in the composer footer showing
 * the last reported request's input tokens as a share of the model's context
 * window. Both numbers come from the engine's `usage` event, which carries
 * what the provider reported and the window from the provider's model list
 * (`toContext`); nothing is estimated. The conversation shows no ring when
 * either number is unknown. The tooltip and the accessible name read the same
 * numbers, grouped for the person's locale. Token counts live in Settings →
 * Usage.
 */
import type { JSX } from "react";
import type { KrellContext } from "./client";
import "./krell.css";

const NUMBER = new Intl.NumberFormat();
/** At this share or more the arc turns to the caution colour: the context is nearly full. */
const NEARLY_FULL = 0.9;
const RADIUS = 8;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;

/** The share as a whole percent, rounded down so it never reads fuller than it is; "<1%" for a sliver. */
function percent(inputTokens: number, contextWindow: number): string {
  if (inputTokens > 0 && inputTokens * 100 < contextWindow) return "<1%";
  return `${Math.floor((inputTokens * 100) / contextWindow)}%`;
}

/** "18,240 of 128,000 tokens in context (14%)": the tooltip and the ring's accessible name. */
export function contextLabel({ inputTokens, contextWindow }: KrellContext): string {
  return `${NUMBER.format(inputTokens)} of ${NUMBER.format(contextWindow)} tokens in context (${percent(
    inputTokens,
    contextWindow,
  )})`;
}

/**
 * The ring is focusable so the tooltip opens from the keyboard too. Its
 * accessible name holds the numbers, so the visual tooltip is hidden from
 * assistive technology rather than read twice.
 */
export function ContextRing({ context }: { context: KrellContext }): JSX.Element {
  const label = contextLabel(context);
  const share = Math.min(context.inputTokens / context.contextWindow, 1);
  const filled = share * CIRCUMFERENCE;
  return (
    <span
      className="kbot-krell__context"
      data-testid="krell-context-ring"
      data-level={share >= NEARLY_FULL ? "high" : "normal"}
      role="img"
      aria-label={label}
      tabIndex={0}
    >
      <svg className="kbot-krell__context-svg" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
        <circle className="kbot-krell__context-track" cx="10" cy="10" r={RADIUS} />
        <circle
          className="kbot-krell__context-arc"
          cx="10"
          cy="10"
          r={RADIUS}
          strokeDasharray={`${filled} ${CIRCUMFERENCE}`}
          transform="rotate(-90 10 10)"
        />
      </svg>
      <span className="kbot-krell__context-tip" aria-hidden="true" data-testid="krell-context-tip">
        {label}
      </span>
    </span>
  );
}
