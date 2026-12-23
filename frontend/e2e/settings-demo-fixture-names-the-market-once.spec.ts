/**
 * Settings' demo fixture rows name the fixture's market by its one name,
 * "Kraken · SUI/USD", as every other screen does (M41.15), at 1440×900 and
 * 390×844, against the real guarded workstation. The venue symbol the seed
 * carries ("kraken SUIUSD") sits only in a closed Details with Copy, the row
 * still says it is a fixture, and nothing scrolls sideways. The seed is the
 * opt-in, labelled local demo seed; it places no order and is cleared again.
 */
import { test, expect } from "./journey-harness/journey-harness";
import type { Locator, Page } from "@playwright/test";
import { clickNav } from "../journeys/helpers/journey-steps";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900 },
  { name: "390×844", width: 390, height: 844 },
] as const;

async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

/** What a person reads without opening a Details. */
async function shownText(area: Locator): Promise<string> {
  return area.evaluate((element) => {
    const copy = element.cloneNode(true) as Element;
    for (const details of Array.from(copy.querySelectorAll("details"))) {
      details.remove();
    }
    return copy.textContent ?? "";
  });
}

for (const viewport of VIEWPORTS) {
  test(`a demo fixture row names its market once, with the venue symbol behind Details, at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Settings");
    await page.getByTestId("settings-section-nav").getByTestId("settings-nav-computer").click();

    const section = page.getByTestId("settings-demo-fixture");
    await section.getByTestId("settings-demo-fixture-toggle").click();
    await page.getByTestId("demo-fixture-seed").click();

    const row = page.locator('[data-testid^="demo-fixture-row-fixture-"]').first();
    await expect(row).toContainText("Kraken · SUI/USD · fixture");
    expect(await shownText(row)).not.toContain("SUIUSD");
    const details = row.locator("details.kbot-name-details");
    await expect(details).not.toHaveAttribute("open", /.*/);
    await expectNoSidewaysScroll(page);

    await details.locator("summary").click();
    await expect(details.getByText("kraken SUIUSD", { exact: true })).toBeVisible();
    await expect(details.getByRole("button", { name: "Copy venue symbol kraken SUIUSD" })).toBeVisible();
    await expectNoSidewaysScroll(page);

    await page.getByTestId("demo-fixture-clear").click();
    await expect(page.getByTestId("demo-fixture-list")).toHaveCount(0);
  });
}
