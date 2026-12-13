import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FocusEvent,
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

const VIEW_DESCRIPTIONS: Partial<Record<View, string>> = {
  research: "Backtest crypto strategies and replay candles",
  markets: "Prediction markets on Kalshi and Polymarket",
  studio: "Edit strategy rules as a graph",
  operations: "Manage alerts, the scheduler and running strategies",
  deployments: "Check deployment requirements and limits",
};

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
 * return focus to the toggle. Opened from the keyboard (Enter or Space on
 * the toggle), focus moves into the menu, onto the open More view or else
 * the first destination. Focus leaving the toggle and the menu (Tab,
 * Shift+Tab) closes it where focus lands; Escape pressed in another
 * control is that control's, and never pulls focus back to More. While a More view is active the toggle carries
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
  // Enter or Space went down on the toggle: the click it makes opens the
  // menu with focus inside it, onto ``focusOnOpen`` once it shows.
  const keyboardOpenRef = useRef(false);
  const focusOnOpenRef = useRef<View | null>(null);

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

  // A menu opened from the keyboard takes focus once it shows.
  useLayoutEffect(() => {
    const target = focusOnOpenRef.current;
    focusOnOpenRef.current = null;
    if (!moreOpen || !target) {
      return;
    }
    menuRef.current
      ?.querySelector<HTMLButtonElement>(`[data-view="${target}"]`)
      ?.focus();
  }, [moreOpen]);

  // While open: Escape closes it, and a press outside the toggle and menu
  // closes it where the press lands. Escape returns focus to the toggle
  // only from the toggle or the menu, or when nothing has focus: pressed in
  // another control, it shuts the menu and leaves focus and the key there.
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
      const focused = document.activeElement;
      const inMore =
        focused !== null &&
        (toggleRef.current?.contains(focused) === true ||
          menuRef.current?.contains(focused) === true);
      const nowhere =
        focused === null ||
        focused === document.body ||
        focused === document.documentElement;
      if (!inMore && !nowhere) {
        closeMore(false);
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

  // Reveal the active tab on navigation and keep it in view through reflow
  // until the user scrolls the strip independently.
  useLayoutEffect(() => {
    const strip = stripRef.current;
    if (!strip) return;
    const tab = activeInMore
      ? toggleRef.current
      : strip.querySelector<HTMLElement>(".kbot-nav__item--active");
    let cancelled = false;
    let followTab = true;
    let left = strip.scrollLeft;
    let room = strip.scrollWidth - strip.clientWidth;
    const update = (layoutChanged: boolean): void => {
      if (cancelled) return;
      const nextRoom = strip.scrollWidth - strip.clientWidth;
      const offset = strip.scrollLeft;
      // A resize can clamp the offset, or precede the scroll event itself.
      if (nextRoom <= 1) followTab = true;
      else if (offset !== Math.min(left, nextRoom)) followTab = false;
      if (followTab && tab && layoutChanged) {
        revealInStrip(tab);
      } else if (!followTab && room > 1 && nextRoom > room && Math.abs(offset - room) <= 1) {
        // More was at the visible edge. Keep it there when the tabs grow.
        strip.scrollLeft = nextRoom;
      }
      room = nextRoom;
      left = strip.scrollLeft;
      markStripEdges(strip);
    };
    const layout = (): void => update(true);
    const scroll = (): void => update(false);
    layout();
    strip.addEventListener("scroll", scroll, { passive: true });
    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(layout);
    observer?.observe(strip);
    // The strip can keep its width while a font changes the tabs' widths.
    for (const child of strip.children) observer?.observe(child);
    void document.fonts?.ready?.then(layout);
    return () => {
      cancelled = true;
      strip.removeEventListener("scroll", scroll);
      observer?.disconnect();
    };
  }, [active, activeInMore]);

  // Focus moving off the toggle and the menu (Tab, Shift+Tab, a click on
  // another control) closes the menu where focus lands. With no next
  // element (the window lost focus, or a browser that does not focus a
  // clicked button), the menu stays and a press outside still closes it.
  const handleMoreBlur = (event: FocusEvent<HTMLElement>): void => {
    const next = event.relatedTarget;
    if (!moreOpen || !(next instanceof Node)) {
      return;
    }
    if (toggleRef.current?.contains(next) || menuRef.current?.contains(next)) {
      return;
    }
    setMoreOpen(false);
  };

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
    // A vertical menu supports conventional Up/Down traversal without
    // activating a view (or starting a data read) until Enter or Space.
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      const direction = event.key === "ArrowDown" ? 1 : -1;
      const count = MORE_VIEWS.length;
      const index = target.kind === "more"
        ? (direction === 1 ? 0 : count - 1)
        : MORE_VIEWS.findIndex((view) => view.id === target.id);
      if (index < 0) return;
      event.preventDefault();
      const next = MORE_VIEWS[target.kind === "more" ? index : (index + direction + count) % count];
      if (!moreOpen) {
        focusOnOpenRef.current = next.id;
        setMoreOpen(true);
      } else {
        focusNavTarget(navRef.current, { kind: "view", id: next.id });
      }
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
        title={VIEW_DESCRIPTIONS[view.id]}
        aria-description={VIEW_DESCRIPTIONS[view.id]}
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
          aria-description="Use the up and down arrows to explore more destinations"
          aria-controls={moreBodyId}
          aria-current={activeInMore ? "true" : undefined}
          data-testid="kbot-nav-more-toggle"
          // While a More view is active and the menu is shut, the toggle
          // stands in for that view in the tab order.
          tabIndex={activeInMore && !moreOpen ? 0 : -1}
          onClick={() => {
            const fromKeyboard = keyboardOpenRef.current;
            keyboardOpenRef.current = false;
            if (!moreOpen && fromKeyboard) {
              focusOnOpenRef.current = activeInMore ? active : MORE_VIEWS[0].id;
            }
            setMoreOpen(!moreOpen);
          }}
          onKeyDown={(event) => {
            keyboardOpenRef.current =
              (event.key === "Enter" || event.key === " ") &&
              !event.altKey &&
              !event.ctrlKey &&
              !event.metaKey &&
              !event.shiftKey;
            handleKeyDown(event, { kind: "more" });
          }}
          onBlur={(event) => {
            keyboardOpenRef.current = false;
            handleMoreBlur(event);
          }}
        >
          More<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
            <path d="m3 6 5 5 5-5" fill="none" stroke="currentColor" strokeWidth="1.7" />
          </svg>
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
        onBlur={handleMoreBlur}
      >
        {MORE_VIEWS.map((view) => renderViewButton(view))}
      </div>
    </nav>
  );
}
