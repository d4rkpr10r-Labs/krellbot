/**
 * Krell's context ring (M39.8, owner decision 6). Contract: KRELL-SIGNAL-20261010.
 *
 * The chat's only usage display: a small ring in the composer footer showing
 * the last reported request's input tokens as a share of the model's context
 * window. Both numbers come from the engine (a `usage` event, or the
 * conversation read after a reload), which carries what the provider
 * reported and the window from the provider's model list (`toContext`);
 * nothing is estimated. The conversation shows no ring when either number is
 * unknown. Token counts live in Settings → Usage.
 *
 * The ring is a button whose accessible name reads the numbers. Its tip
 * shows the same text: a tap or click (Enter, Space) toggles it, so it opens
 * on a phone too, and a mouse hovering over the ring shows it. The tip can
 * itself be hovered without closing; Escape closes it wherever focus is, and
 * so does focus leaving the button (WCAG 1.4.13). A press outside the ring
 * and its tip closes a tapped-open tip too, since Safari never focuses a
 * button on a tap, so it never blurs one.
 */
import { useEffect, useRef, useState, type JSX } from "react";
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

/** "18,240 of 128,000 tokens in context (14%)": the tip and the ring's accessible name. */
export function contextLabel({ inputTokens, contextWindow }: KrellContext): string {
  return `${NUMBER.format(inputTokens)} of ${NUMBER.format(contextWindow)} tokens in context (${percent(
    inputTokens,
    contextWindow,
  )})`;
}

export function ContextRing({ context }: { context: KrellContext }): JSX.Element {
  const label = contextLabel(context);
  const share = Math.min(context.inputTokens / context.contextWindow, 1);
  const filled = share * CIRCUMFERENCE;
  // `pinned`: opened by a press. `hovered`: the pointer is on the ring or its tip. `dismissed`: Escape
  // closed it, so hover alone does not bring it back until the pointer leaves and returns.
  const [pinned, setPinned] = useState(false);
  const [hovered, setHovered] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const open = (pinned || hovered) && !dismissed;

  const wrapper = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== "Escape") return;
      setPinned(false);
      setDismissed(true);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  // Safari focuses no button on a click or tap, so blur never closes a tip the person tapped open:
  // a press anywhere outside the ring and its tip does, while it is pinned.
  useEffect(() => {
    if (!pinned) return;
    const onPointerDown = (event: PointerEvent): void => {
      if (event.target instanceof Node && wrapper.current?.contains(event.target)) return;
      setPinned(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [pinned]);

  return (
    <span
      ref={wrapper}
      className="kbot-krell__context"
      data-level={share >= NEARLY_FULL ? "high" : "normal"}
      // A mouse only: a tap's emulated hover would open the tip just before the tap's own press closed it.
      onPointerEnter={(event) => {
        if (event.pointerType === "mouse") setHovered(true);
      }}
      onPointerLeave={(event) => {
        if (event.pointerType !== "mouse") return;
        setHovered(false);
        setDismissed(false);
      }}
    >
      <button
        type="button"
        className="kbot-krell__context-button"
        data-testid="krell-context-ring"
        aria-label={label}
        aria-expanded={open}
        onClick={() => {
          // A press toggles what is shown: it closes an open tip (even one hover opened) and opens a closed one.
          setPinned(!open);
          setDismissed(open);
        }}
        onBlur={() => {
          setPinned(false);
          setDismissed(false);
        }}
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
      </button>
      {open ? (
        // The button's name already reads these numbers, so the tip is not read a second time.
        <span className="kbot-krell__context-tip" aria-hidden="true" data-testid="krell-context-tip">
          {label}
        </span>
      ) : null}
    </span>
  );
}
