/**
 * The first-run wizard step's scrolling body (M41.13).
 *
 * The card holds one size, so a step longer than the card scrolls here
 * while its actions stay pinned below. A fade at an edge says more of the
 * step is out of sight that way: below until the end is reached, above
 * once it has scrolled. With the whole step in view there is none. The
 * fades follow scrolling and every change in size (a viewport resize,
 * Details opening, values arriving). They are decorative: hidden from
 * screen readers and from the pointer.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";

type Edges = { above: boolean; below: boolean };

/** One pixel of slack absorbs fractional layout. */
function edgesOf(body: HTMLElement): Edges {
  return {
    above: body.scrollTop > 1,
    below: body.scrollTop + body.clientHeight < body.scrollHeight - 1,
  };
}

export function WizardScrollBody({ children }: { children: ReactNode }) {
  const body = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState<Edges>({ above: false, below: false });

  useEffect(() => {
    const element = body.current;
    if (element === null) {
      return;
    }
    const measure = (): void => {
      const next = edgesOf(element);
      setEdges((prev) =>
        prev.above === next.above && prev.below === next.below ? prev : next,
      );
    };
    measure();
    element.addEventListener("scroll", measure, { passive: true });
    // Layout-free environments (jsdom) may not have ResizeObserver.
    const observer =
      typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    observer?.observe(element);
    if (content.current !== null) {
      observer?.observe(content.current);
    }
    return () => {
      element.removeEventListener("scroll", measure);
      observer?.disconnect();
    };
  }, []);

  return (
    <div className="kbot-first-run-wizard__scroller">
      <div
        ref={body}
        className="kbot-first-run-wizard__body"
        data-testid="first-run-wizard-body"
      >
        <div ref={content} className="kbot-first-run-wizard__content">
          {children}
        </div>
      </div>
      <div
        className="kbot-first-run-wizard__scroll-cue kbot-first-run-wizard__scroll-cue--above"
        data-testid="first-run-wizard-scroll-cue-above"
        aria-hidden="true"
        hidden={!edges.above}
      />
      <div
        className="kbot-first-run-wizard__scroll-cue kbot-first-run-wizard__scroll-cue--below"
        data-testid="first-run-wizard-scroll-cue-below"
        aria-hidden="true"
        hidden={!edges.below}
      />
    </div>
  );
}
