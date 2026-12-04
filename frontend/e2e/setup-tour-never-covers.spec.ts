/**
 * The setup tour never covers what it points at (M41.2).
 *
 * On Home, Run (workstation), Strategies, Settings and Operations, at
 * 1440×900 and 390×844, the tour card's rect must not intersect its target,
 * the view's h1, or any control a person can see, other than the card's own.
 * "Can see" means the control's visible part hit-tests to it with the card
 * hidden: a control clipped by the shell, or under another layer, is not
 * visible. At 390 the card docks as a bottom sheet with no leader line.
 */
import { test, expect, type Page } from "./journey-harness/journey-harness";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900 },
  { name: "390×844", width: 390, height: 844 },
] as const;

/** Each view, with the tour step a person would meet there. */
const VIEWS = [
  { view: "home", step: "workspace" },
  { view: "workstation", step: "strategy" },
  { view: "strategies", step: "workspace" },
  { view: "settings", step: "keys" },
  { view: "operations", step: "workspace" },
] as const;

type Coverage = {
  stable: boolean;
  placement: string;
  anchored: string;
  offenders: string[];
};

/** Read the card twice, 500ms apart, and list what it covers. */
async function coverage(page: Page): Promise<Coverage> {
  return page.evaluate(async () => {
    const tour = document.querySelector<HTMLElement>('[data-testid="workspace-setup-tour"]');
    const card = document.querySelector<HTMLElement>('[data-testid="workspace-setup-tour-card"]');
    if (!tour || !card) {
      return { stable: false, placement: "", anchored: "", offenders: ["no tour card"] };
    }
    const first = card.getBoundingClientRect();
    await new Promise((resolve) => window.setTimeout(resolve, 500));
    const rect = card.getBoundingClientRect();
    const stable =
      Math.round(first.top) === Math.round(rect.top) &&
      Math.round(first.left) === Math.round(rect.left) &&
      Math.round(first.width) === Math.round(rect.width) &&
      Math.round(first.height) === Math.round(rect.height);
    const overlaps = (r: DOMRect): boolean =>
      rect.left < r.right && rect.right > r.left && rect.top < r.bottom && rect.bottom > r.top;
    const label = (element: Element): string => {
      const testId = element.getAttribute("data-testid");
      const name = (element.getAttribute("aria-label") ?? element.textContent ?? "").trim().slice(0, 40);
      return `${element.tagName.toLowerCase()}${testId ? `[${testId}]` : ""} "${name}"`;
    };
    const offenders: string[] = [];
    const anchor = tour.getAttribute("data-anchor");
    const target = anchor ? document.querySelector(`[data-testid="${anchor}"]`) : null;
    if (target && overlaps(target.getBoundingClientRect())) {
      offenders.push(`target ${label(target)}`);
    }
    const shell = document.querySelector('[data-testid="kbot-shell"]') ?? document.body;
    const controls = shell.querySelectorAll(
      "main h1, button, a[href], input:not([type=hidden]), select, textarea, summary, [role=button], [role=tab]",
    );
    const previous = card.style.visibility;
    card.style.visibility = "hidden";
    try {
      for (const element of controls) {
        if (card.contains(element)) {
          continue;
        }
        const r = element.getBoundingClientRect();
        const x1 = Math.max(r.left, 0);
        const y1 = Math.max(r.top, 0);
        const x2 = Math.min(r.right, window.innerWidth);
        const y2 = Math.min(r.bottom, window.innerHeight);
        if (r.width < 2 || r.height < 2 || x2 <= x1 || y2 <= y1) {
          continue;
        }
        const hit = document.elementFromPoint((x1 + x2) / 2, (y1 + y2) / 2);
        if (!hit || !(hit === element || element.contains(hit))) {
          continue;
        }
        if (overlaps(r)) {
          offenders.push(label(element));
        }
      }
    } finally {
      card.style.visibility = previous;
    }
    return {
      stable,
      placement: tour.getAttribute("data-placement") ?? "",
      anchored: tour.getAttribute("data-anchored") ?? "",
      offenders,
    };
  });
}

for (const viewport of VIEWPORTS) {
  for (const { view, step } of VIEWS) {
    test(`the tour card covers nothing on ${view} at ${viewport.name}`, async ({ journey }) => {
      const page = journey.page;
      await page.context().addInitScript((stepId) => {
        try {
          window.localStorage.setItem(
            "krellbot.home.setupTour",
            JSON.stringify({ status: "active", stepId }),
          );
        } catch {
          // Best-effort seed only.
        }
      }, step);
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await page.goto(`${journey.workstation.baseURL.replace(/\/$/, "")}/?view=${view}`);
      await journey.waitForSessionReady(page);
      await expect(page.getByTestId("workspace-setup-tour-card")).toBeVisible();
      await expect(page).toHaveURL(new RegExp(`[?&]view=${view}(&|$)`));

      await expect
        .poll(() => coverage(page), { timeout: 15_000 })
        .toMatchObject({ stable: true, offenders: [] });

      if (viewport.width <= 640) {
        const final = await coverage(page);
        // A phone docks the card as a bottom sheet with no leader line.
        expect(final.placement).toBe("sheet");
        expect(final.anchored).toBe("0");
        const card = await page.getByTestId("workspace-setup-tour-card").boundingBox();
        expect(card).not.toBeNull();
        expect(Math.round(card!.y + card!.height)).toBe(viewport.height);
        expect(Math.round(card!.width)).toBe(viewport.width);
      }
      journey.assertGuards();
    });
  }
}
