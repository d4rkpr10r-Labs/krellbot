import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test("monitor filtered contracts, inspect history and compare an exact second ID on a phone", async ({ journey }) => {
  const { page } = journey;
  const start = Date.now();
  let refreshed = false;
  let stale = false;
  const title = "Will it rain at Fixture Station?";
  const station = {
    provider: "kalshi", market_id: "TEST-RAIN", title, status: "open", category: "Weather",
    created_time: new Date(start - 60_000).toISOString(), close_time: new Date(start + 86_400_000).toISOString(),
    volume: "120", yes_ask: "0.42",
  };
  // Simulate the public response shape locally. The workstation deliberately
  // suppresses monitoring and comparison on offline sample-mode snapshots.
  await page.route("**/api/v1/markets/prediction**", async route => {
    const url = new URL(route.request().url());
    const poly = url.searchParams.get("provider") === "polymarket";
    const market_id = poly ? "12345" : station.market_id;
    const observed_at_ms = refreshed ? start + 5000 : start;
    const snapshot = {
      origin: poly ? "Polymarket public data" : "Kalshi public data", observed_at_ms, stale: false,
    };
    const base = "/api/v1/markets/prediction";
    const market = { ...station, market_id, provider: poly ? "polymarket" : "kalshi", yes_ask: poly ? "0.51" : refreshed ? "0.47" : "0.42" };
    if (url.pathname === base && !poly) {
      const fresh = { ...station, created_time: new Date(start + 1000).toISOString(), title: "Fixture snowfall", market_id: "TEST-SNOW" };
      const thin = { ...fresh, title: "Fixture wind", market_id: "TEST-WIND", volume: "25" };
      await route.fulfill({ json: { ...snapshot, markets: refreshed ? [market, fresh, thin] : [market], next_cursor: null } });
    } else if (url.pathname === base + "/" + market_id + "/book") {
      await route.fulfill({ json: {
        ...snapshot, stale: poly && stale, yes_bids: [], no_bids: [],
        yes_asks: [{ price: market.yes_ask, quantity: "17" }], no_asks: [{ price: poly ? "0.50" : "0.55", quantity: "12" }],
      } });
    } else if (url.pathname === base + "/" + market_id) {
      await route.fulfill({ json: { ...snapshot, ...market, rules: "Use the fixture rain gauge." } });
    } else if (url.pathname === base + "/" + market_id + "/history" && url.searchParams.get("resource") === "trades") {
      await route.fulfill({ json: {
        ...snapshot, market_id, provider: "kalshi", resource: "trades", period_minutes: null,
        rows: [{ at_ms: start - 600_000, yes_price: "0.39", quantity: "10" },
          { at_ms: start - 300_000, yes_price: "0.46", quantity: "15" }],
      } });
    } else {
      await route.fulfill({ status: 404 });
    }
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await page.clock.setFixedTime(start);
  await clickNav(page, "Markets");
  const rain = page.getByRole("link", { name: title });
  await expect(rain).toBeVisible();
  await page.getByText("Activity and timing filters", { exact: true }).click();
  await page.getByLabel("Min. volume").fill("100");
  const alerts = page.getByRole("button", { name: /Market alerts/ });
  await alerts.click();
  await page.getByLabel("YES ask moves up or down").selectOption("5");
  await page.getByLabel("New contracts matching current filters").check();
  await expect(page.getByText("No alerts yet.")).toBeVisible();

  refreshed = true;
  await page.clock.setFixedTime(start + 5000);
  await page.getByRole("button", { name: "Refresh list" }).click();
  await expect(page.getByText("2 of 3 contracts")).toBeVisible();
  const inbox = page.getByRole("list", { name: "Recent alerts" });
  await expect(alerts).toContainText("2 unread");
  await expect(inbox).toContainText("YES ask 0.42 → 0.47");
  await expect(inbox).toContainText("New match · Fixture snowfall");
  await expect(inbox).not.toContainText("Fixture wind");
  await page.getByRole("button", { name: "Mark all read" }).click();
  await expect(alerts).not.toContainText("unread");
  await alerts.click();
  await rain.click();

  await page.getByText("YES price history and recent activity", { exact: true }).click();
  await expect(page.getByRole("img", { name: /Historical YES prices, 2 observations/ })).toBeVisible();
  const prices = page.getByRole("slider", { name: "Inspect YES prices" });
  await expect(prices).toHaveAttribute("aria-valuetext", /0\.46$/);
  await prices.press("Home");
  await expect(prices).toHaveAttribute("aria-valuetext", /0\.39$/);

  await page.getByText("Compare with Polymarket", { exact: true }).click();
  await page.getByLabel("Polymarket market ID").fill("12345");
  await page.getByRole("button", { name: "Compare prices" }).click();
  await expect(page.getByRole("heading", { name: "Kalshi · TEST-RAIN" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Polymarket · 12345" })).toBeVisible();
  await expect(page.getByText(/YES ask gap 0\.04 · Lower on Kalshi/)).toBeVisible();
  await expect(page.getByText(/0\.03 below a single unit payout before fees/)).toBeVisible();
  await page.setViewportSize({ width: 320, height: 740 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

  stale = true;
  await page.getByRole("button", { name: "Refresh both books" }).click();
  await expect(page.getByText(/Gap unavailable/)).toBeVisible();
  await expect(page.getByText(/YES ask gap/)).toHaveCount(0);
  journey.assertGuards();
});
