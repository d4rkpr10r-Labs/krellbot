/**
 * Two small presentation guarantees at 390×844 (KRELL-SIGNAL-20261010).
 *
 * Strategies never scrolls sideways on a phone: the document is no wider
 * than the viewport, starter cards included.
 *
 * With a paper run armed, the links inside Run's "Paper status" health block
 * ("Turn on the hourly check", "Review automatic checks") look like links:
 * the product's seafoam link colour and an underline, distinct from the
 * sentence around them, and a visible focus ring from the keyboard. The run
 * is a paper run on this computer.
 */
import type { Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { chooseAdvancedRunMode, clickNav } from "../journeys/helpers/journey-steps";

const PHONE = { width: 390, height: 844 } as const;
const SLUG = "starter-dual-ma-crossover";

/** Elements whose right edge passes the viewport, for a readable failure. */
async function sidewaysOverflow(page: Page): Promise<{ overflow: number; offenders: string[] }> {
  return page.evaluate(() => {
    const root = document.documentElement;
    const limit = root.clientWidth;
    const offenders = Array.from(document.querySelectorAll("body *"))
      .filter((el) => el.getBoundingClientRect().right > limit + 0.5)
      .slice(0, 12)
      .map((el) => {
        const r = el.getBoundingClientRect();
        const testId = el.getAttribute("data-testid");
        const cls = typeof el.className === "string" ? el.className.trim().split(/\s+/)[0] : "";
        return `${el.tagName.toLowerCase()}${testId ? `[data-testid=${testId}]` : ""}${cls ? `.${cls}` : ""} right=${Math.round(r.right)}`;
      });
    return { overflow: root.scrollWidth - root.clientWidth, offenders };
  });
}

test.describe("Strategies on a phone", () => {
  test("Strategies does not scroll sideways at 390×844", async ({ journey }) => {
    const page = journey.page;
    await page.setViewportSize(PHONE);
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Strategies");
    // The starter cards are what measured widest; wait until they are in.
    const picker = page.getByTestId("starter-picker");
    await expect(picker.locator('[data-testid^="starter-picker-item-"]').first()).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const { overflow, offenders } = await sidewaysOverflow(page);
    expect(overflow, `wider than the viewport: ${offenders.join(", ")}`).toBeLessThanOrEqual(0);
  });
});

test.describe("Paper status health links", () => {
  test.use({ wizardColdOpen: "fresh" });

  /** Arm the shipped starter on Kraken through the wizard, then leave it. */
  async function armStarter(page: Page): Promise<void> {
    await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step", "welcome");
    await page.getByTestId("first-run-wizard-primary").click();
    await page.getByTestId("first-run-wizard-market").selectOption("kraken");
    await page.getByTestId(`first-run-wizard-use-${SLUG}`).click();
    await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step", "start_paper");
    await page.getByTestId("first-run-wizard-primary").click();
    await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step", "status");
    await page.getByRole("button", { name: "Looks good" }).click();
    await page.getByRole("button", { name: "Open Krellbot" }).click();
    await expect(page.getByTestId("first-run-wizard")).toHaveCount(0);
    const skipTour = page.getByRole("button", { name: "Skip tour" });
    if (await skipTour.waitFor({ state: "visible", timeout: 2_000 }).then(() => true, () => false)) {
      await skipTour.click();
    }
  }

  test("the health block's links look like links at 390×844", async ({ journey }) => {
    const page = journey.page;
    await chooseAdvancedRunMode(page);
    await page.setViewportSize(PHONE);
    await page.goto(journey.workstation.baseURL);
    await armStarter(page);

    await clickNav(page, "Run");
    const health = page.getByTestId("paper-run-health");
    await expect(health).toBeVisible();
    const links = health.locator("a");
    await expect(links.filter({ hasText: "Turn on the hourly check" })).toBeVisible();
    await expect(links.filter({ hasText: "Review automatic checks" })).toBeVisible();

    const looks = await links.evaluateAll((anchors) =>
      anchors.map((a) => {
        const own = getComputedStyle(a);
        const around = getComputedStyle(a.parentElement!);
        const probe = document.createElement("span");
        probe.style.color = "var(--seafoam)";
        a.parentElement!.appendChild(probe);
        const seafoam = getComputedStyle(probe).color;
        probe.remove();
        return {
          text: a.textContent ?? "",
          underline: own.textDecorationLine.includes("underline"),
          color: own.color,
          surroundingColor: around.color,
          seafoam,
        };
      }),
    );
    expect(looks.length).toBeGreaterThanOrEqual(2);
    for (const look of looks) {
      expect(look.underline, `${look.text} is underlined`).toBe(true);
      expect(look.color, `${look.text} uses the link colour`).toBe(look.seafoam);
      expect(look.color, `${look.text} differs from the sentence around it`).not.toBe(look.surroundingColor);
    }

    const first = links.first();
    await first.focus();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Tab");
    await expect(first).toBeFocused();
    const outline = await first.evaluate((a) => {
      const s = getComputedStyle(a);
      return { style: s.outlineStyle, width: parseFloat(s.outlineWidth) };
    });
    expect(outline.style, "focused link shows an outline").not.toBe("none");
    expect(outline.width, "focused link outline is visible").toBeGreaterThan(0);
  });
});
