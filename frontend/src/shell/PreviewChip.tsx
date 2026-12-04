/**
 * The "Preview" chip in a page header (M46.A9, owner decision D8).
 *
 * Research and Strategy studio ship in 1.0 as they are, marked Preview.
 * Markets and Deploy are first-class and carry no chip. The chip changes no
 * behaviour: it is a label with a one-line tooltip saying what may change.
 *
 * The tooltip opens on hover, keyboard focus or a tap, stays open while the
 * pointer is over it, and closes on Escape, blur or the pointer leaving. Its
 * text is also the chip's accessible description, so a screen reader hears
 * it without opening it.
 */
import { useId, useState, type JSX, type KeyboardEvent } from "react";
import "./PreviewChip.signal.css";

/** The views that are Preview in 1.0, and what may change in each. */
export const PREVIEW_VIEWS = {
  research: "Research's screens and backtest options may change in a later release.",
  studio: "Strategy studio's graph editor may change in a later release.",
} as const;

export type PreviewView = keyof typeof PREVIEW_VIEWS;

export function PreviewChip({ view }: { view: PreviewView }): JSX.Element {
  const tipId = useId();
  const [open, setOpen] = useState(false);
  const tip = PREVIEW_VIEWS[view];
  const onKeyDown = (event: KeyboardEvent<HTMLElement>): void => {
    if (event.key === "Escape" && open) {
      event.stopPropagation();
      setOpen(false);
    }
  };
  return (
    <span
      className="kbot-preview-chip"
      data-testid="preview-chip"
      data-preview-view={view}
      onPointerEnter={() => setOpen(true)}
      onPointerLeave={() => setOpen(false)}
      onKeyDown={onKeyDown}
    >
      <button
        type="button"
        className="kbot-preview-chip__label"
        aria-describedby={tipId}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onClick={() => setOpen(true)}
      >
        <span className="kbot-preview-chip__pill">Preview</span>
      </button>
      <span
        role="tooltip"
        id={tipId}
        className="kbot-preview-chip__tip"
        data-testid="preview-chip-tip"
        hidden={!open}
      >
        {tip}
      </span>
    </span>
  );
}
