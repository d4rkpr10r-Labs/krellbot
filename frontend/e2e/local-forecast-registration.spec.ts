import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test("review and register a local model from a phone without starting a run", async ({journey}) => {
  const { page } = journey;
  await page.setViewportSize({width: 390, height:844});
  await page.route("**/api/v1/markets/prediction**", route => route.fulfill({json:{
    origin:"Fixture", observed_at_ms:Date.now(), stale:false, markets:[], next_cursor:null,
  }}));
  const commands: string[] = [];
  page.on("request", request => {
    if (request.method() === "POST" && /prediction-(forecasts|paper)/.test(request.url())) {
      commands.push(new URL(request.url()).pathname);
    }
  });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Markets");
  await page.getByRole("button", {name:"Forecast evaluation"}).click();
  await page.getByText("Estimate from past outcomes").click();
  await page.getByLabel("Forecast venue").selectOption("polymarket");
  await page.getByLabel("Market ID",{exact:true}).fill("123");
  await page.getByLabel("Resolved examples").fill("10");
  await page.getByLabel("YES outcomes").fill("8");
  const now = Date.now();
  await page.getByLabel("Data through (UTC)").fill(new Date(now - 3600000).toISOString().slice(0,16));
  await page.getByLabel("Forecast expires (UTC)").fill(new Date(now + 3600000).toISOString().slice(0,16));
  await page.getByRole("button", {name:"Preview probability"}).click();
  await expect(page.getByText(/YES probability · 75%/)).toBeVisible();
  const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
  expect(await fits()).toBe(true);
  await page.getByRole("button", {name:"Register forecast"}).click();
  await expect(page.getByText(/Forecast registered/)).toBeVisible();
  await page.getByText("Local declarations (1)").click();
  await expect(page.getByText(/operator-counts-v1\/8\/10/)).toBeVisible();
  await expect(page.getByText(/polymarket · 123 · resolution · pending/)).toBeVisible();
  await page.setViewportSize({width:320,height:740});
  expect(await fits()).toBe(true);
  expect(commands).toEqual(Array(2).fill("/api/v1/prediction-forecasts/local-model"));
  journey.assertGuards();
});
