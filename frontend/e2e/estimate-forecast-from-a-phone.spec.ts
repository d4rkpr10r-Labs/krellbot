import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";
import { FIXTURE_CLOCK_START_MS } from "../journeys/helpers/prediction-fixtures";

test.use({ predictionVenueFixtures: true });

test("review and register an estimate from past outcomes on a phone, by keyboard, without starting a run", async ({ journey }) => {
  const { page } = journey;
  await page.setViewportSize({ width: 390, height: 844 });
  // Every change sent to a prediction route: a paper run, an order preview or a capture would show here.
  const changes: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET" && path.startsWith("/api/v1/prediction-")) changes.push(path);
  });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Markets");
  const panel = page.getByRole("region", { name: "Forecast evaluation" });
  await panel.getByRole("button", { name: "Forecast evaluation" }).click();
  await panel.getByText("Estimate a forecast from past outcomes").click();
  await expect(panel).toContainText("The counts and their source are your own claim. Krellbot does not check them.");
  await panel.getByLabel("Contract provider").selectOption("polymarket");
  await panel.getByLabel("Contract ID").fill("123");
  await panel.getByLabel("Comparable resolved cases").fill("10");
  await panel.getByLabel("Of those, resolved YES").fill("8");
  await panel.getByLabel("Source of these counts").fill("My list of ten comparable rulings");
  // The fields take whole minutes in UTC. The workstation runs on the fixture's clock, not this computer's.
  const minute = (ms: number) => new Date(ms).toISOString().slice(0, 16);
  const now = FIXTURE_CLOCK_START_MS;
  await panel.getByLabel("Counts as of (UTC)").fill(minute(now - 3_600_000));
  await panel.getByLabel("Estimate expires (UTC)").fill(minute(now + 3_600_000));
  await panel.getByRole("button", { name: "Review estimate" }).press("Enter");

  const review = panel.getByRole("group", { name: /^Register this forecast for Polymarket · 123 at resolution\?/ });
  await expect(review).toContainText("75%, registered as 0.750000000000");
  await expect(review).toContainText("(YES cases + 1) ÷ (all cases + 2)");
  await expect(review).toContainText("past-outcomes-v1/8-of-10");
  await expect(review).toContainText("My list of ten comparable rulings");
  await expect(page.locator(":focus")).toHaveText(/^Register this forecast for/);
  const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
  expect(await fits()).toBe(true);
  // Every control of the estimate stays a 44 px touch target on a 390 px screen.
  for (const control of await panel.locator("form :is(button, input, select), summary, [role=group] button").all()) {
    if (await control.isVisible()) expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  // From the question, the keyboard reaches Cancel and then Register.
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveText("Cancel");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveText("Register forecast");
  await page.keyboard.press("Enter");

  await expect(panel.getByRole("status")).toHaveText(/^Registered the estimate for Polymarket 123 at resolution\./);
  const row = panel.getByRole("listitem").filter({ hasText: "Polymarket · 123" });
  await expect(row).toContainText("At resolution · YES 75%");
  await expect(row).toContainText("Outcome pending");
  await expect(row).toContainText("Source: My list of ten comparable rulings · past-outcomes-v1/8-of-10");
  expect(await fits()).toBe(true);
  // At 320 px the contract, its status and its evidence all stay on screen together.
  await page.setViewportSize({ width: 320, height: 740 });
  expect(await fits()).toBe(true);
  await expect(row.getByText("Polymarket · 123")).toBeVisible();
  await expect(row.getByText(/^At resolution · YES 75%.*Outcome pending$/)).toBeVisible();
  await expect(row.getByText(/^Source: My list of ten comparable rulings/)).toBeVisible();
  // One preview and one registration, and nothing else. The guards below refuse any order command.
  expect(changes).toEqual(Array(2).fill("/api/v1/prediction-forecasts/estimate"));
  journey.assertGuards();
});
