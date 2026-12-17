/**
 * Arrow-style setup tour (KRELL-SIGNAL-20261010).
 *
 * Mounted only after the intro wizard has exited. The scrim does not
 * take pointer events — existing cockpit clicks pass through. The card
 * tracks a real control and stays inside the viewport.
 *
 * The card never covers what it points at (M41.2): not its target, not the
 * view's h1 and not any visible control but its own. At 640px and below,
 * or when no spot is free, it docks as a bottom sheet with no leader line,
 * and the shell scrolls above it (`html.kbot-tour-docked`), so nothing sits
 * underneath.
 */
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type JSX,
} from "react";
import { releaseCopy } from "../../release/releaseCopy";
import { useReleaseCopy } from "../../release/ReleasePolicyProvider";
import {
  placeSetupTourCallout,
  type Box,
  type SetupTourPlacement,
} from "./workspaceSetupTourPlacement";

/** At or below this width the card docks as a bottom sheet (M41.2). */
export const SETUP_TOUR_SHEET_MAX_WIDTH = 640;
const DOCKED_CLASS = "kbot-tour-docked";
const SHEET_HEIGHT_VAR = "--kbot-tour-sheet-h";

const CONTROL_SELECTOR = [
  "button",
  "a[href]",
  "input:not([type=hidden])",
  "select",
  "textarea",
  "summary",
  "[role=button]",
  "[role=tab]",
  "[role=link]",
  "[role=switch]",
  "[role=checkbox]",
  "[role=radio]",
].join(",");
import {
  WORKSPACE_SETUP_TOUR_STEPS,
  type WorkspaceSetupTourStepId,
} from "./workspaceSetupTourPersistence";
import "./WorkspaceSetupTour.signal.css";

export type WorkspaceSetupTourProps = {
  stepId: WorkspaceSetupTourStepId;
  paperArmed: boolean;
  launchBusy?: boolean;
  launchError?: string | null;
  onBack: () => void;
  onNext: () => void;
  onStartPaper: () => void;
  onComplete: () => void;
  onDismiss: () => void;
};

type Copy = {
  title: string;
  body: string;
};

const COPY: Record<WorkspaceSetupTourStepId, Copy> = {
  workspace: {
    title: "Paper mode for crypto and prediction markets",
    // The paper-only build's words; the card shows the release copy's.
    body: releaseCopy(true).tourWorkspaceBody,
  },
  keys: {
    title: "Exchange keys are optional",
    body: "Try crypto strategies or browse Kalshi and Polymarket without a key. Settings stores any keys you add in this computer’s keyring.",
  },
  strategy: {
    title: "Strategy and simulated balance",
    body: "Choose a free crypto strategy and set its starting balance. This money exists only in the simulation.",
  },
  run: {
    title: "Start your paper run",
    body: "Review the strategy and balance before you start. Run shows market checks, available cash and simulated fills.",
  },
};

const RUNNING_STRATEGY_COPY: Copy = {
  title: "Your strategy and simulated balance",
  body: "Run shows which strategy is armed and how much simulated cash is available.",
};

const RUNNING_COPY: Copy = {
  title: "Follow your paper run",
  body: "Check the run status to see whether automatic checks are on. You can pause new buys or stop the run here.",
};

function targetIds(stepId: WorkspaceSetupTourStepId): readonly string[] {
  if (stepId === "workspace") {
    return [
      // On a phone the full pair can exceed the space above the sheet.
      ...(viewportSize().width <= SETUP_TOUR_SHEET_MAX_WIDTH
        ? ["app-home-active-paper", "app-home-paths"]
        : ["app-home-paths", "app-home-active-paper"]),
      "app-home-first-viewport",
      "kbot-status-strip",
    ];
  }
  if (stepId === "keys") {
    return ["keys-public-kraken", "keys-form-kraken", "keys-onboarding-kraken"];
  }
  if (stepId === "strategy") {
    return [
      "paper-arm-balance",
      "paper-arm-revision",
      "paper-arm-empty",
      "paper-status-empty",
      "paper-status-identity",
      "paper-status-pack",
      "paper-position",
      "paper-arm-form",
    ];
  }
  return [
    "paper-status-entries",
    "paper-position",
    "paper-arm-submit",
    "paper-arm-balance",
    "paper-arm-empty",
    "paper-status-empty",
    "paper-arm-form",
  ];
}

function boxOf(element: HTMLElement): Box {
  const rect = element.getBoundingClientRect();
  return {
    top: rect.top,
    left: rect.left,
    width: rect.width,
    height: rect.height,
  };
}

function visibleBox(element: HTMLElement): Box | null {
  const box = boxOf(element);
  if (box.width <= 2 || box.height <= 2) {
    return null;
  }
  return box;
}

function findAnchor(stepId: WorkspaceSetupTourStepId): {
  id: string;
  element: HTMLElement;
  box: Box;
} | null {
  for (const id of targetIds(stepId)) {
    const element = document.querySelector<HTMLElement>(
      `[data-testid="${id}"]`,
    );
    if (!element) {
      continue;
    }
    const box = visibleBox(element);
    if (!box) {
      continue;
    }
    return { id, element, box };
  }
  return null;
}

function collectBoxes(anchor: HTMLElement | null, selectors: readonly string[]): Box[] {
  const boxes: Box[] = [];
  const seen = new Set<HTMLElement>();
  for (const selector of selectors) {
    const element = document.querySelector(selector);
    if (!(element instanceof HTMLElement) || element === anchor || seen.has(element)) {
      continue;
    }
    seen.add(element);
    const box = visibleBox(element);
    if (box) {
      boxes.push(box);
    }
  }
  return boxes;
}

function blockedBoxes(anchor: HTMLElement | null): Box[] {
  return collectBoxes(anchor, [
    '[data-testid="kbot-nav"]',
    '[data-testid="app-home-cta-paper"]',
    ".kbot-shell__header",
  ]);
}

function avoidBoxes(anchor: HTMLElement | null): Box[] {
  return collectBoxes(anchor, [
    '[data-testid="kbot-shell-palette-hint"]',
    '[data-testid="keys-store-kraken"]',
    '[data-testid="paper-arm-submit"]',
    '[data-testid="first-win-celebrate"]',
    ".kbot-paper-status__actions",
  ]);
}

/**
 * What the card may never cover: the view's h1 and every visible control in
 * the shell, except the card's own and the target, which is kept clear on
 * its own terms.
 */
function forbiddenBoxes(anchor: HTMLElement | null, card: HTMLElement | null): Box[] {
  const shell = document.querySelector<HTMLElement>('[data-testid="kbot-shell"]') ?? document.body;
  const viewport = viewportSize();
  const boxes: Box[] = [];
  const consider = (element: HTMLElement): void => {
    if (card?.contains(element) || (anchor && anchor.contains(element))) {
      return;
    }
    const box = visibleBox(element);
    if (
      !box ||
      box.top + box.height <= 0 ||
      box.left + box.width <= 0 ||
      box.top >= viewport.height ||
      box.left >= viewport.width
    ) {
      return;
    }
    boxes.push(box);
  };
  const heading = shell.querySelector<HTMLElement>("main h1, .kbot-shell__main h1");
  if (heading) {
    consider(heading);
  }
  for (const element of shell.querySelectorAll<HTMLElement>(CONTROL_SELECTOR)) {
    consider(element);
  }
  return boxes;
}

function setDocked(height: number | null): void {
  const root = document.documentElement;
  if (height === null) {
    root.classList.remove(DOCKED_CLASS);
    root.style.removeProperty(SHEET_HEIGHT_VAR);
    return;
  }
  root.classList.add(DOCKED_CLASS);
  root.style.setProperty(SHEET_HEIGHT_VAR, `${Math.ceil(height)}px`);
}

function viewportSize(): { width: number; height: number } {
  const width = window.innerWidth || document.documentElement.clientWidth || 1440;
  const height = window.innerHeight || document.documentElement.clientHeight || 900;
  return { width, height };
}

function cardWidthFor(viewportWidth: number): number {
  return Math.min(360, Math.max(200, viewportWidth - 24));
}

function runIsShowing(): boolean {
  return (
    document.querySelector(
      '[data-testid="paper-status-entries"], [data-testid="paper-position"], [data-testid="app-home-active-paper"]',
    ) !== null
  );
}

function placementSignature(
  placement: SetupTourPlacement,
  anchorId: string | null,
  width: number,
): string {
  const round = (value: number): number => Math.round(value);
  return [
    anchorId ?? "",
    width,
    round(placement.card.top),
    round(placement.card.left),
    round(placement.card.width),
    round(placement.card.height),
    placement.mode,
    // Scrolling a docked page moves the target but leaves the card fixed.
    placement.spotlight
      ? Object.values(placement.spotlight).map(round).join(",")
      : "",
    placement.arrow
      ? [
          round(placement.arrow.x1),
          round(placement.arrow.y1),
          round(placement.arrow.x2),
          round(placement.arrow.y2),
        ].join(",")
      : "",
  ].join("|");
}

export function WorkspaceSetupTour({
  stepId,
  paperArmed,
  launchBusy = false,
  launchError = null,
  onBack,
  onNext,
  onStartPaper,
  onComplete,
  onDismiss,
}: WorkspaceSetupTourProps): JSX.Element {
  const releaseText = useReleaseCopy();
  const titleId = useId();
  const markerId = useId().replace(/:/g, "");
  const cardRef = useRef<HTMLElement | null>(null);
  const floatingSize = useRef<{ step: WorkspaceSetupTourStepId; height: number } | null>(null);
  const scrolledFor = useRef<string | null>(null);
  const [anchorId, setAnchorId] = useState<string | null>(null);
  const [running, setRunning] = useState(paperArmed);
  const [placement, setPlacement] = useState<SetupTourPlacement>(() =>
    placeSetupTourCallout({
      viewport: { width: 1440, height: 900 },
      target: null,
      card: { width: 360, height: 220 },
    }),
  );
  const docked = placement.mode === "sheet";

  useLayoutEffect(() => {
    setDocked(docked ? placement.card.height : null);
  }, [docked, placement.card.height]);

  useEffect(() => {
    // Docking moves scrolling into the shell; bring the target back into view there.
    scrolledFor.current = null;
  }, [docked]);

  useEffect(() => () => setDocked(null), []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== "Escape" || event.altKey || event.ctrlKey || event.metaKey) {
        return;
      }
      onDismiss();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [onDismiss]);

  useLayoutEffect(() => {
    let frame = 0;
    let cancelled = false;
    const measure = (): void => {
      if (cancelled) {
        return;
      }
      const viewport = viewportSize();
      const sheetWidth = viewport.width <= SETUP_TOUR_SHEET_MAX_WIDTH;
      const width = sheetWidth ? viewport.width : cardWidthFor(viewport.width);
      // Room the docked sheet takes at the bottom, if it is docked now.
      const sheetRoom = document.documentElement.classList.contains(DOCKED_CLASS)
        ? cardRef.current?.getBoundingClientRect().height ?? 0
        : 0;
      const showing = paperArmed || runIsShowing();
      setRunning((current) => (current === showing ? current : showing));
      const anchor = findAnchor(stepId);
      if (anchor) {
        const headerBottom =
          document.querySelector(".kbot-shell__header")?.getBoundingClientRect().bottom ??
          72;
        // Room for the sticky header plus the heading that sits above the
        // control (for example "Start your paper run" over the empty line).
        const clearance = Math.ceil(headerBottom + 72);
        const rect = anchor.element.getBoundingClientRect();
        // The empty strategy prompt and its action are separate siblings.
        // Keep both above the sheet even when the prompt alone would fit.
        const action = anchor.id === "paper-arm-empty" ? anchor.element.nextElementSibling : null;
        const button = action instanceof HTMLButtonElement ? action : null;
        const bottom = button
          ? Math.max(rect.bottom, button.getBoundingClientRect().bottom)
          : rect.bottom;
        // Run's overview and the saved strategy list can finish loading in
        // either order. On a docked tour, end the first view at the starter
        // action so the next disclosure isn't cut in half by the sheet.
        const actionBottom = viewport.height - Math.ceil(sheetRoom) - 16;
        const dockAction =
          sheetRoom > 0 && button !== null && actionBottom - (bottom - rect.top) >= headerBottom;
        const scrollKey = `${stepId}:${anchor.id}${dockAction ? ":" + actionBottom : ""}`;
        const verticallyAligned = dockAction
          ? Math.abs(bottom - actionBottom) <= 1
          : rect.top >= clearance - 4 && bottom <= actionBottom;
        const inBand =
          verticallyAligned &&
          rect.left >= -1 &&
          rect.right <= viewport.width + 1;
        anchor.element.style.scrollMarginTop = `${clearance}px`;
        anchor.element.style.scrollMarginBottom = "24px";
        const retryKey = `${scrollKey}:retried`;
        // Once the action is aligned, let the user scroll to other panels.
        if (dockAction && inBand) scrolledFor.current = retryKey;
        const attempts = scrolledFor.current;
        if (!inBand && attempts !== retryKey) {
          if (dockAction) button.style.scrollMarginBottom = "16px";
          (dockAction ? button : anchor.element).scrollIntoView({
            block: dockAction ? "end" : "start",
            inline: "nearest",
            behavior: "auto",
          });
          scrolledFor.current = attempts === scrollKey ? retryKey : scrollKey;
          requestAnimationFrame(() => {
            requestAnimationFrame(measure);
          });
          return;
        }
      }
      const fresh = findAnchor(stepId);
      const measured = cardRef.current?.getBoundingClientRect().height ?? 0;
      const height = measured > 40 ? measured : 220;
      // Checking a floating position with the shorter, full-width sheet's
      // height can cause the two layouts to alternate indefinitely.
      if (!sheetRoom && measured > 40) {
        floatingSize.current = { step: stepId, height };
      }
      const floatingHeight = floatingSize.current?.step === stepId
        ? floatingSize.current.height
        : 220;
      const next = placeSetupTourCallout({
        viewport,
        target: fresh?.box ?? null,
        card: { width, height: floatingHeight },
        sheetHeight: height,
        blocked: blockedBoxes(fresh?.element ?? null),
        avoid: avoidBoxes(fresh?.element ?? null),
        forbidden: forbiddenBoxes(fresh?.element ?? null, cardRef.current),
        sheetAtOrBelow: SETUP_TOUR_SHEET_MAX_WIDTH,
      });
      const nextAnchor = fresh?.id ?? null;
      setAnchorId((current) => (current === nextAnchor ? current : nextAnchor));
      setPlacement((current) => {
        if (
          placementSignature(current, nextAnchor, width) ===
          placementSignature(next, nextAnchor, width)
        ) {
          return current;
        }
        return next;
      });
    };
    measure();
    const onMove = (): void => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(measure);
    };
    window.addEventListener("resize", onMove);
    window.addEventListener("scroll", onMove, true);
    const observer = new MutationObserver(onMove);
    observer.observe(document.body, { childList: true, subtree: true });
    const resizeObserver =
      typeof ResizeObserver === "function"
        ? new ResizeObserver(onMove)
        : null;
    resizeObserver?.observe(document.documentElement);
    const fonts = document.fonts;
    if (fonts && typeof fonts.ready?.then === "function") {
      void fonts.ready.then(onMove);
    }
    const timer = window.setInterval(measure, 400);
    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", onMove);
      window.removeEventListener("scroll", onMove, true);
      observer.disconnect();
      resizeObserver?.disconnect();
      window.clearInterval(timer);
    };
  }, [stepId, paperArmed, launchBusy, launchError]);

  const stepIndex = WORKSPACE_SETUP_TOUR_STEPS.indexOf(stepId);
  const isRunning = running || paperArmed;
  const copy =
    stepId === "run" && isRunning
      ? RUNNING_COPY
      : stepId === "strategy" && isRunning
        ? RUNNING_STRATEGY_COPY
        : stepId === "workspace"
          ? { ...COPY.workspace, body: releaseText.tourWorkspaceBody }
          : COPY[stepId];
  const onFirst = stepIndex <= 0;
  const onLast = stepId === "run";
  const showDone = onLast && (running || paperArmed);
  const primaryLabel = launchBusy
    ? "Starting…"
    : showDone
      ? "Done"
      : onLast
        ? "Start paper run"
        : "Next";

  function handlePrimary(): void {
    if (launchBusy) {
      return;
    }
    if (!onLast) {
      onNext();
      return;
    }
    if (showDone) {
      onComplete();
      return;
    }
    onStartPaper();
  }

  const width = placement.card.width;

  return (
    <div
      className="kbot-setup-tour"
      data-testid="workspace-setup-tour"
      data-setup-step={stepId}
      data-anchor={anchorId ?? ""}
      data-anchored={placement.arrow ? "1" : "0"}
      data-placement={placement.mode}
      data-paper-armed={paperArmed || running ? "1" : "0"}
    >
      {placement.spotlight ? (
        <div
          className="kbot-setup-tour__spotlight"
          data-testid="workspace-setup-tour-spotlight"
          style={{
            top: placement.spotlight.top,
            left: placement.spotlight.left,
            width: placement.spotlight.width,
            height: placement.spotlight.height,
          }}
        />
      ) : null}
      <svg
        className="kbot-setup-tour__arrow"
        data-testid="workspace-setup-tour-arrow"
        aria-hidden="true"
      >
        <defs>
          <marker
            id={markerId}
            markerWidth="10"
            markerHeight="10"
            refX="8"
            refY="5"
            orient="auto"
          >
            <path d="M0,0 L10,5 L0,10 Z" />
          </marker>
        </defs>
        {placement.arrow ? (
          <line
            x1={placement.arrow.x1}
            y1={placement.arrow.y1}
            x2={placement.arrow.x2}
            y2={placement.arrow.y2}
            markerEnd={`url(#${markerId})`}
          />
        ) : null}
      </svg>
      <section
        ref={cardRef}
        className={docked ? "kbot-setup-tour__card kbot-setup-tour__card--sheet" : "kbot-setup-tour__card"}
        data-testid="workspace-setup-tour-card"
        aria-labelledby={titleId}
        style={{
          top: placement.card.top,
          left: placement.card.left,
          width,
        }}
      >
        <p
          className="kbot-setup-tour__progress"
          data-testid="workspace-setup-tour-progress"
        >
          {stepIndex + 1} of {WORKSPACE_SETUP_TOUR_STEPS.length}
        </p>
        <h2
          className="kbot-setup-tour__title"
          id={titleId}
          data-testid="workspace-setup-tour-title"
        >
          {copy.title}
        </h2>
        <p className="kbot-setup-tour__body">{copy.body}</p>
        {launchError ? (
          <p
            className="kbot-setup-tour__error"
            role="alert"
            data-testid="workspace-setup-tour-error"
          >
            {launchError}
          </p>
        ) : null}
        <div className="kbot-setup-tour__actions">
          <button
            type="button"
            className="kbot-setup-tour__back"
            data-testid="workspace-setup-tour-back"
            disabled={onFirst || launchBusy}
            onClick={onBack}
          >
            Back
          </button>
          <button
            type="button"
            className="kbot-setup-tour__next"
            data-testid="workspace-setup-tour-next"
            disabled={launchBusy}
            onClick={handlePrimary}
          >
            {primaryLabel}
          </button>
          <button
            type="button"
            className="kbot-setup-tour__skip"
            data-testid="workspace-setup-tour-skip"
            onClick={onDismiss}
          >
            Skip tour
          </button>
        </div>
      </section>
    </div>
  );
}
