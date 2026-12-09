/**
 * A strategy and a market read the same on every screen (M41.15), at
 * 1440×900 and 390×844, against the real guarded workstation. The first-run
 * wizard arms the shipped Dual moving average starter on Kraken's BTC/USD
 * (`kraken XXBTZUSD`). Home, Run (the Guided watch step), Strategies and
 * Operations then call the strategy "Dual moving average" and the market
 * "Kraken · BTC/USD". The slug and the venue symbol sit only in a closed
 * Details, one click away, and Run's cash reads "1,000.00 USD", grouped. No
 * screen scrolls sideways. The run is a paper run on this computer.
 */
import { test, expect } from "./journey-harness/journey-harness";
import type { Locator, Page } from "@playwright/test";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

const SLUG = "starter-dual-ma-crossover";
const SYMBOL = "XXBTZUSD";
const NAME = "Dual moving average";
const MARKET = "Kraken · BTC/USD";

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

/** The area names the thing by its one name; its exact id is in a closed Details that copies it. */
async function expectExactOnlyInDetails(area: Locator, exact: string): Promise<void> {
  const shown = await shownText(area);
  expect(shown).not.toContain(SLUG);
  expect(shown).not.toContain(SYMBOL);
  const details = area.locator("details.kbot-name-details").filter({ hasText: exact });
  await expect(details.first()).not.toHaveAttribute("open", /.*/);
  await details.first().locator("summary").click();
  await expect(details.first().getByRole("button", { name: new RegExp(`^Copy .*${exact}$`) })).toBeVisible();
  await details.first().locator("summary").click();
}

for (const viewport of VIEWPORTS) {
  test(`every screen names the starter and its market once at ${viewport.name}`, async ({ journey }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await armStarter(page);

    // Home, after the wizard.
    await expect(page.getByTestId("app-home-active-paper")).toContainText(NAME);
    expect(await shownText(page.getByTestId("app-home-active-paper"))).not.toContain(SLUG);
    await expectNoSidewaysScroll(page);

    // Run, the Guided watch step.
    await clickNav(page, "Run");
    const strategy = page.getByTestId("run-guided-watch-strategy");
    await expect(strategy).toContainText(NAME);
    await expectExactOnlyInDetails(strategy, SLUG);
    const market = page.getByTestId("run-guided-watch-market");
    await expect(market).toContainText(MARKET);
    await expectExactOnlyInDetails(market, `kraken ${SYMBOL}`);
    await expect(page.getByTestId("run-guided-watch-position")).toContainText("1,000.00 USD of pretend cash");
    await expectNoSidewaysScroll(page);

    // Strategies, the running revision.
    await clickNav(page, "Strategies");
    await expect(page.getByTestId("strategies-armed-name")).toHaveText(NAME);
    const facts = page.getByTestId("strategies-armed-facts");
    await expect(facts).toContainText(MARKET);
    await expectExactOnlyInDetails(facts, `kraken ${SYMBOL}`);
    await expectNoSidewaysScroll(page);

    // Operations, the deployment row.
    await clickNav(page, "Operations");
    const identity = page.getByTestId(`ops-deployment-kraken-${SYMBOL}`).locator(".kbot-ops__deployment-identity");
    await expect(identity).toContainText(NAME);
    await expect(identity).toContainText(MARKET);
    await expectExactOnlyInDetails(identity, SLUG);
    await expectNoSidewaysScroll(page);
  });
}
