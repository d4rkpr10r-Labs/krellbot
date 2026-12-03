import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
} from "react";
import "./Navigation.signal.css";

export type View =
  | "krell"
  | "home"
  | "workstation"
  | "strategies"
  | "packs"
  | "settings"
  | "markets"
  | "research"
  | "studio"
  | "operations"
  | "deployments";

type NavItem = { id: View; label: string };

/**
 * Primary strip — Krell (M38.16) first, then core destinations plus
 * Settings. Labels are text only: Krell's avatar never appears here.
 */
export const PRIMARY_VIEWS: ReadonlyArray<NavItem> = [
  { id: "krell", label: "Krell" },
  { id: "home", label: "Workspace" },
  { id: "workstation", label: "Run" },
  { id: "strategies", label: "Strategies" },
  { id: "packs", label: "Packs" },
  { id: "settings", label: "Settings" },
];

/** Overflow under More — power destinations; route ids unchanged. */
export const MORE_VIEWS: ReadonlyArray<NavItem> = [
  { id: "research", label: "Research" },
  { id: "markets", label: "Markets" },
  { id: "studio", label: "Strategy studio" },
  { id: "operations", label: "Operations" },
  { id: "deployments", label: "Deploy" },
];

const INDICATOR_HEIGHT = 2;

const MORE_IDS = new Set<View>(MORE_VIEWS.map((view) => view.id));

export function isMoreView(view: View): boolean {
  return MORE_IDS.has(view);
}

type FocusTarget =
  | { kind: "view"; id: View }
  | { kind: "more" };

type NavigationProps = {
  active: View;
  onChange: (view: View) => void;
};

/**
 * On a phone the tab strip scrolls sideways (M40.8). Bring the whole tab
 * into its strip's view: the browser's own focus scroll leaves a tab that
 * is already partly shown cut off at the edge.
 */
function revealInStrip(button: HTMLElement): void {
  const strip = button.parentElement;
  if (!strip || strip.scrollWidth <= strip.clientWidth) {
    return;
  }
  const stripBox = strip.getBoundingClientRect();
  const box = button.getBoundingClientRect();
  if (box.left < stripBox.left) {
    strip.scrollLeft -= stripBox.left - box.left;
  } else if (box.right > stripBox.right) {
    strip.scrollLeft += box.right - stripBox.right;
  }
}

function focusNavTarget(nav: Element | null, target: FocusTarget): void {
  if (!nav) {
    return;
  }
  if (target.kind === "more") {
    const toggle = nav.querySelector<HTMLButtonElement>(
      '[data-testid="kbot-nav-more-toggle"]',
    );
    toggle?.focus();
    if (toggle) {
      revealInStrip(toggle);
    }
    return;
  }
  for (const button of nav.querySelectorAll<HTMLButtonElement>(
    ".kbot-nav__item",
  )) {
    if (button.dataset.view === target.id) {
      button.focus();
      revealInStrip(button);
      return;
    }
  }
}

/**
 * Show a sideways-scrolling strip's edge fade only on a side that has more
 * tabs past it (M41.3), so a cut-off tab reads as "more this way".
 */
function markStripEdges(strip: HTMLElement): void {
  const room = strip.scrollWidth - strip.clientWidth;
  const start = room > 1 && strip.scrollLeft > 1;
  const end = room > 1 && strip.scrollLeft < room - 1;
  const fade = start && end ? "both" : start ? "start" : end ? "end" : "";
  if (fade) {
    strip.dataset.fade = fade;
  } else {
    delete strip.dataset.fade;
  }
}

/**
 * Tiered nav: primary tabs + More. More is a dropdown menu (M41.3): it
 * floats under the strip, so the header never changes height. Picking a
 * destination, Escape or a click outside closes it, and Escape and a pick
 * return focus to the toggle. While a More view is active the toggle carries
 * the active-tab underline. Roving tabindex covers primary items, the More
 * toggle, and (when open) More destinations.
 */
export function Navigation({ active, onChange }: NavigationProps): JSX.Element {
  const moreBodyId = useId();
  const activeInMore = isMoreView(active);
  const [moreOpen, setMoreOpen] = useState(false);
  const toggleRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const stripRef = useRef<HTMLDivElement | null>(null);
  const navRef = useRef<HTMLElement | null>(null);

  const closeMore = useCallback((refocus: boolean): void => {
    setMoreOpen(false);
    if (refocus) {
      toggleRef.current?.focus();
    }
  }, []);

  // A view reached from outside the strip (a link, the palette, a reload)
  // closes the menu. Arrowing through it keeps it open.
  useEffect(() => {
    const nav = navRef.current;
    if (nav && !nav.contains(document.activeElement)) {
      setMoreOpen(false);
    }
  }, [active]);

  // While open: Escape closes it and returns focus to the toggle, and a
  // press outside the toggle and menu closes it where the press lands.
  useEffect(() => {
    if (!moreOpen) {
      return undefined;
    }
    const onKey = (event: globalThis.KeyboardEvent): void => {
      if (
        event.key !== "Escape" ||
        event.defaultPrevented ||
        event.isComposing ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey
      ) {
        return;
      }
      event.preventDefault();
      closeMore(true);
    };
    const onPointer = (event: Event): void => {
      const target = event.target as Node | null;
      if (
        target &&
        (toggleRef.current?.contains(target) || menuRef.current?.contains(target))
      ) {
        return;
      }
      closeMore(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [moreOpen, closeMore]);

  // Sliding active-tab underline (M39.16). One indicator for the whole strip,
  // moved with transform only: translate to the active tab, scaleX to its
  // width. It is placed after layout, and the transition is armed only once
  // it has a first position, so the first paint never slides in from 0.
  const [indicator, setIndicator] = useState<{
    x: number;
    y: number;
    width: number;
  } | null>(null);

  useLayoutEffect(() => {
    const nav = navRef.current;
    if (!nav) {
      return undefined;
    }
    const place = (): void => {
      // A More view's underline sits under the More toggle (M41.3).
      const tab = nav.querySelector<HTMLElement>(
        activeInMore
          ? '[data-testid="kbot-nav-more-toggle"]'
          : ".kbot-nav__item--active",
      );
      if (!tab || tab.offsetWidth === 0) {
        setIndicator(null);
        return;
      }
      const navBox = nav.getBoundingClientRect();
      const tabBox = tab.getBoundingClientRect();
      const next = {
        x: Math.round((tabBox.left - navBox.left) * 100) / 100,
        y: Math.round((tabBox.bottom - navBox.top - INDICATOR_HEIGHT) * 100) / 100,
        width: Math.round(tabBox.width * 100) / 100,
      };
      setIndicator((prev) =>
        prev && prev.x === next.x && prev.y === next.y && prev.width === next.width
          ? prev
          : next,
      );
    };
    place();
    if (typeof ResizeObserver === "undefined") {
      return undefined;
    }
    const observer = new ResizeObserver(place);
    observer.observe(nav);
    return () => observer.disconnect();
  }, [active, activeInMore]);

  // The menu opens under the toggle (its left edge lines up with it) and
  // never runs past the strip's right edge.
  useLayoutEffect(() => {
    const nav = navRef.current;
    const toggle = toggleRef.current;
    const menu = menuRef.current;
    if (!moreOpen || !nav || !toggle || !menu) {
      return;
    }
    const navBox = nav.getBoundingClientRect();
    const toggleBox = toggle.getBoundingClientRect();
    const room = Math.max(0, navBox.width - menu.offsetWidth);
    const x = Math.min(Math.max(0, toggleBox.left - navBox.left), room);
    menu.style.setProperty("--kbot-nav-more-x", `${Math.round(x)}px`);
  }, [moreOpen]);

  // The phone strip fades at an edge only while more tabs sit past it.
  useEffect(() => {
    const strip = stripRef.current;
    if (!strip) {
      return undefined;
    }
    const update = (): void => markStripEdges(strip);
    update();
    strip.addEventListener("scroll", update, { passive: true });
    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    observer?.observe(strip);
    return () => {
      strip.removeEventListener("scroll", update);
      observer?.disconnect();
    };
  }, []);

  // The current tab shows in full in a sideways-scrolling strip, however
  // the view was reached (a click, a link, the palette), and again once the
  // bundled fonts have set the tabs' final widths.
  useEffect(() => {
    let cancelled = false;
    const reveal = (): void => {
      // A More view shows the More toggle, which stands for it in the strip.
      const tab = activeInMore
        ? toggleRef.current
        : navRef.current?.querySelector<HTMLElement>(".kbot-nav__item--active");
      if (!cancelled && tab) {
        revealInStrip(tab);
      }
      if (!cancelled && stripRef.current) {
        markStripEdges(stripRef.current);
      }
    };
    reveal();
    const fonts = typeof document === "undefined" ? undefined : document.fonts;
    if (fonts && typeof fonts.ready?.then === "function") {
      void fonts.ready.then(reveal);
    }
    return () => {
      cancelled = true;
    };
  }, [active, activeInMore]);

  const focusOrder: FocusTarget[] = [
    ...PRIMARY_VIEWS.map((view) => ({ kind: "view" as const, id: view.id })),
    { kind: "more" },
    ...(moreOpen
      ? MORE_VIEWS.map((view) => ({ kind: "view" as const, id: view.id }))
      : []),
  ];

  const handleKeyDown = (
    event: KeyboardEvent<HTMLButtonElement>,
    target: FocusTarget,
  ): void => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
      return;
    }
    const index = focusOrder.findIndex((entry) =>
      entry.kind === "more"
        ? target.kind === "more"
        : target.kind === "view" &&
          entry.kind === "view" &&
          entry.id === target.id,
    );
    if (index < 0) {
      return;
    }
    const nextIndex =
      event.key === "ArrowRight"
        ? Math.min(index + 1, focusOrder.length - 1)
        : event.key === "ArrowLeft"
          ? Math.max(index - 1, 0)
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? focusOrder.length - 1
              : null;
    if (nextIndex === null) {
      return;
    }
    event.preventDefault();
    if (nextIndex === index) {
      return;
    }
    const next = focusOrder[nextIndex];
    if (next.kind === "view") {
      if (!isMoreView(next.id)) {
        // Leaving the menu for a primary tab closes it.
        setMoreOpen(false);
      }
      onChange(next.id);
    } else if (!moreOpen) {
      setMoreOpen(true);
    }
    const nav = event.currentTarget.closest('[data-testid="kbot-nav"]');
    // Focus immediately: view buttons stay mounted (More children use
    // `hidden`, not unmount), matching the pre-M24 roving pattern.
    focusNavTarget(nav, next);
  };

  const renderViewButton = (view: NavItem): JSX.Element => {
    const isActive = active === view.id;
    return (
      <button
        key={view.id}
        type="button"
        data-view={view.id}
        className={
          "kbot-nav__item kbot-shell__nav-item" +
          (isActive
            ? " kbot-nav__item--active kbot-shell__nav-item--active"
            : "")
        }
        aria-pressed={isActive}
        aria-current={isActive ? "page" : undefined}
        tabIndex={isActive ? 0 : -1}
        onClick={() => {
          onChange(view.id);
          if (isMoreView(view.id)) {
            // Picking a destination closes the menu; focus goes back to
            // the toggle, which now carries the underline.
            closeMore(true);
          } else {
            setMoreOpen(false);
          }
        }}
        onKeyDown={(event) =>
          handleKeyDown(event, { kind: "view", id: view.id })
        }
      >
        {view.label}
      </button>
    );
  };

  return (
    <nav
      className="kbot-nav kbot-shell__nav-root"
      role="navigation"
      aria-label="Workstation navigation"
      data-testid="kbot-nav"
      data-indicator={indicator ? "on" : undefined}
      ref={navRef}
    >
      {indicator ? (
        <span
          className="kbot-nav__indicator"
          data-testid="kbot-nav-indicator"
          aria-hidden="true"
          style={{
            transform: `translate(${indicator.x}px, ${indicator.y}px) scaleX(${indicator.width})`,
          }}
        />
      ) : null}
      <div
        className="kbot-nav__primary"
        data-testid="kbot-nav-primary"
        ref={stripRef}
      >
        {PRIMARY_VIEWS.map((view) => renderViewButton(view))}
        <button
          type="button"
          ref={toggleRef}
          className={
            "kbot-nav__more-toggle kbot-shell__nav-item" +
            (moreOpen ? " kbot-nav__more-toggle--open" : "") +
            (activeInMore ? " kbot-nav__more-toggle--current" : "")
          }
          aria-expanded={moreOpen}
          aria-controls={moreBodyId}
          aria-current={activeInMore ? "true" : undefined}
          data-testid="kbot-nav-more-toggle"
          // While a More view is active and the menu is shut, the toggle
          // stands in for that view in the tab order.
          tabIndex={activeInMore && !moreOpen ? 0 : -1}
          onClick={() => {
            setMoreOpen((current) => !current);
          }}
          onKeyDown={(event) => handleKeyDown(event, { kind: "more" })}
        >
          More
        </button>
      </div>
      <div
        id={moreBodyId}
        ref={menuRef}
        className="kbot-nav__more"
        role="region"
        aria-label="More destinations"
        hidden={!moreOpen}
        data-testid="kbot-nav-more"
        data-open={moreOpen ? "1" : "0"}
      >
        {MORE_VIEWS.map((view) => renderViewButton(view))}
      </div>
    </nav>
  );
}
