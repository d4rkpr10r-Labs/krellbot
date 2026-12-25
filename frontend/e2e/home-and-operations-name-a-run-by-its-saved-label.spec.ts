/**
 * Home and Operations name an armed run by the label its saved strategy
 * carries, as Run does (M41.15), at 1440×900 and 390×844, against the real
 * guarded workstation. The first-run wizard arms the shipped Dual moving
 * average starter on Kraken's BTC/USD; the saved strategies read
 * (`GET /api/v1/strategies/drafts`) is answered with the person's own name
 * for that starter, "My BTC 10/30", the way it reads once they save the
 * starter under a name of their own. Home's paper run line, Run's watch step
 * and Operations' deployment row then all say "My BTC 10/30", never the
 * starter's title. The slug is never shown beside the name: Operations has
 * it in a closed Details that copies it, and Home in the name's title, so
 * Home's hero keeps its height. No screen scrolls sideways. The run is a
 * paper run on this computer.
 */
import { test, expect } from "./journey-harness/journey-harness";
import type { Locator, Page } from "@playwright/test";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

const SLUG = "starter-dual-ma-crossover";
const SYMBOL = "XXBTZUSD";
const STARTER_TITLE = "Dual moving average";
const OWN_NAME = "My BTC 10/30";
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

/** The saved strategies read, answered by the engine, with the starter's label set to the person's own name. */
async function nameTheStarter(page: Page): Promise<void> {
  await page.route(
    (url) => url.pathname === "/api/v1/strategies/drafts",
    async (route) => {
      if (route.request().method() !== "GET") {
        return route.fallback();
      }
      const response = await route.fetch();
      const body = (await response.json()) as { drafts?: Array<Record<string, unknown>> };
      const drafts = (body.drafts ?? []).map((draft) =>
        draft.strategy_id === SLUG ? { ...draft, label: OWN_NAME } : draft,
      );
      return route.fulfill({ response, json: { ...body, drafts } });
    },
  );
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

/** The slug waits in a closed Details that opens to its Copy button. */
async function expectSlugOnlyInDetails(details: Locator): Promise<void> {
  await expect(details).not.toHaveAttribute("open", /.*/);
  await details.locator("summary").click();
  await expect(details.getByRole("button", { name: `Copy strategy id ${SLUG}` })).toBeVisible();
  await details.locator("summary").click();
}

for (const viewport of VIEWPORTS) {
  test(`Home, Run and Operations name a renamed starter by the person's name at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await nameTheStarter(page);
    await page.goto(journey.workstation.baseURL);
    await armStarter(page);

    // Home's paper run line, with the slug one hover away in the name's title.
    const home = page.getByTestId("app-home-active-paper");
    await expect(home).toContainText(OWN_NAME);
    const homeShown = await shownText(home);
    expect(homeShown).not.toContain(STARTER_TITLE);
    expect(homeShown).not.toContain(SLUG);
    await expect(page.getByTestId("app-home-active-paper-name")).toHaveAttribute("title", `Strategy id ${SLUG}`);
    await expectNoSidewaysScroll(page);

    // Run, the Guided watch step: the same name.
    await clickNav(page, "Run");
    const strategy = page.getByTestId("run-guided-watch-strategy");
    await expect(strategy).toContainText(OWN_NAME);
    expect(await shownText(strategy)).not.toContain(STARTER_TITLE);
    await expectNoSidewaysScroll(page);

    // Operations, the deployment row: the same name and the market's one name.
    await clickNav(page, "Operations");
    const identity = page.getByTestId(`ops-deployment-kraken-${SYMBOL}`).locator(".kbot-ops__deployment-identity");
    await expect(identity).toContainText(OWN_NAME);
    await expect(identity).toContainText(MARKET);
    const opsShown = await shownText(identity);
    expect(opsShown).not.toContain(STARTER_TITLE);
    expect(opsShown).not.toContain(SLUG);
    expect(opsShown).not.toContain(SYMBOL);
    await expectSlugOnlyInDetails(page.getByTestId(`ops-deployment-details-kraken-${SYMBOL}`));
    await expectNoSidewaysScroll(page);
  });
}
