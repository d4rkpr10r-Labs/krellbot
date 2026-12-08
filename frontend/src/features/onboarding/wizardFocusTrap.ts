/**
 * Keeps Tab inside the first-run wizard, a modal dialog (M41.13).
 *
 * Only the ends are handled: Tab from the last tabbable control wraps to
 * the first, and Shift+Tab from the first (or from anything before it, such
 * as the step sentence that takes focus on each step) wraps to the last.
 * Focus that has left the wizard comes back on the next Tab. Between the
 * ends the browser moves focus as usual, so radio groups and the like keep
 * their native order. Every other key, Escape included, passes through.
 */

const CANDIDATES = [
  "a[href]",
  "area[href]",
  "button",
  "input",
  "select",
  "textarea",
  "summary",
  "iframe",
  "[tabindex]",
  "[contenteditable]",
].join(", ");

/**
 * Disabled by its own attribute or by a disabled <fieldset> around it
 * (outside that fieldset's first legend), as the browser decides.
 */
function isDisabled(element: Element): boolean {
  return element.matches(":disabled");
}

/** Inside a closed <details>, only its own summary can take focus. */
function hiddenByClosedDetails(element: Element): boolean {
  for (
    let details = element.parentElement?.closest("details") ?? null;
    details !== null;
    details = details.parentElement?.closest("details") ?? null
  ) {
    if (details.open) {
      continue;
    }
    const summary = details.querySelector(":scope > summary");
    if (summary === null || !(summary === element || summary.contains(element))) {
      return true;
    }
  }
  return false;
}

/** A named radio group is one stop: its checked radio, else its first. */
function isRadioGroupStop(element: HTMLInputElement, root: HTMLElement): boolean {
  if (element.type !== "radio" || element.name === "") {
    return true;
  }
  const group = Array.from(
    root.querySelectorAll<HTMLInputElement>('input[type="radio"]'),
  ).filter((radio) => radio.name === element.name && !radio.disabled);
  const checked = group.find((radio) => radio.checked);
  return element === (checked ?? group[0]);
}

function isShown(element: HTMLElement): boolean {
  if (element.closest("[hidden], [inert]") !== null) {
    return false;
  }
  // Layout-free environments (jsdom) do not implement checkVisibility.
  return typeof element.checkVisibility !== "function" || element.checkVisibility();
}

/** The controls Tab can reach inside `root`, in document order. */
export function wizardTabStops(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(CANDIDATES)).filter(
    (element) =>
      element.tabIndex >= 0 &&
      !isDisabled(element) &&
      !(element instanceof HTMLInputElement && element.type === "hidden") &&
      !hiddenByClosedDetails(element) &&
      (!(element instanceof HTMLInputElement) || isRadioGroupStop(element, root)) &&
      isShown(element),
  );
}

function follows(stop: HTMLElement, active: Element): boolean {
  return (
    (active.compareDocumentPosition(stop) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0 &&
    !stop.contains(active)
  );
}

function precedes(stop: HTMLElement, active: Element): boolean {
  return (
    (active.compareDocumentPosition(stop) & Node.DOCUMENT_POSITION_PRECEDING) !== 0 &&
    !stop.contains(active)
  );
}

/**
 * Handle one keydown for the wizard at `root`. With no control to move to,
 * focus holds where it is, or goes to `fallback` (the step sentence) from
 * outside. Returns true when it took the key from the browser.
 */
export function keepTabInside(
  root: HTMLElement,
  event: KeyboardEvent,
  fallback: HTMLElement | null = null,
): boolean {
  if (
    event.key !== "Tab" ||
    event.defaultPrevented ||
    event.altKey ||
    event.ctrlKey ||
    event.metaKey
  ) {
    return false;
  }
  const stops = wizardTabStops(root);
  const active = document.activeElement;
  const inside = active !== null && active !== root && root.contains(active);
  const first = stops[0];
  const last = stops[stops.length - 1];
  let target: HTMLElement | null;
  if (first === undefined || last === undefined) {
    target = inside ? null : fallback;
  } else if (!inside) {
    target = event.shiftKey ? last : first;
  } else if (event.shiftKey) {
    if (stops.some((stop) => precedes(stop, active))) {
      return false;
    }
    target = last;
  } else {
    if (stops.some((stop) => follows(stop, active))) {
      return false;
    }
    target = first;
  }
  event.preventDefault();
  target?.focus({ preventScroll: target === fallback });
  return true;
}
