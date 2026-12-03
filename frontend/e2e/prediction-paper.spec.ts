import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test("configure a paper run, check a decision, pause, and inspect it from Run", async ({ journey }) => {
  const { page } = journey;
  const stamp = Date.now();
  const metadata = { origin: "Polymarket public data", observed_at_ms: stamp, stale: false };
  const market = { provider: "polymarket", market_id: "123", title: "Weather fixture", status: "open", close_time: null };
  await page.route("**/api/v1/markets/prediction**", async route => {
    const path = new URL(route.request().url()).pathname;
    const data = path.endsWith("/book") ? { yes_bids: [], no_bids: [], yes_asks: [], no_asks: [] }
      : path.endsWith("/123") ? { ...market, rules: "Weather station reading." }
      : { markets: [market], next_cursor: null };
    await route.fulfill({ json: { ...metadata, ...data } });
  });

  let run: Record<string, unknown> | null = null;
  const commands: string[] = [];
  await page.route("**/api/v1/prediction-paper/**", async route => {
    const request = route.request();
    const action = new URL(request.url()).pathname.split("/").at(-1)!;
    if (action === "runs") { await route.fulfill({ json: { runs: run ? [run] : [] } }); return; }
    expect(request.method()).toBe("POST");
    expect(request.headers()["x-krellbot-csrf"]).toBeTruthy();
    const body = request.postDataJSON();
    commands.push(action);
    if (action === "arm") {
      expect(body).toMatchObject({ provider: "polymarket", market_id: "123", run_id: "weather-paper",
        capital: "100", quantity: "2.5", minimum_edge: "0.02", probability_yes: "0.55", source: "Forecast fixture" });
      expect(body.expires_at_ms).toBeGreaterThan(body.as_of_ms);
      run = { ...body, state: "armed", last_check_ms: 0, last_decision: null,
        account: { cash: "100", available: "100", reserved: "0", realized_pnl: "0", fees: "0", orders: [], positions: [] } };
    } else if (action === "tick" && run) {
      expect(body.request_id).toBeTruthy();
      run = { ...run, last_check_ms: Date.now(), last_decision: { status: "no_trade", reason: "no_affordable_positive_edge" } };
    } else if (action === "pause" && run) run = { ...run, state: "paused" };
    else throw new Error("Unexpected command " + action);
    await route.fulfill({ json: run });
  });

  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Markets");
  await page.getByLabel("Provider").selectOption("polymarket");
  await page.getByRole("link", { name: market.title }).click();
  await page.getByRole("button", { name: "Paper trade this market" }).click();
  await page.getByLabel("Run ID").fill("weather-paper");
  await page.getByLabel("Paper capital").fill("100");
  await page.getByLabel("Maximum contracts per order").fill("2.5");
  await page.getByLabel("YES probability").fill("0.55");
  await page.getByLabel("Minimum edge").fill("0.02");
  await page.getByLabel("Estimate source").fill("Forecast fixture");
  // Use dates relative to the browser's current local clock.
  const dates = await page.evaluate(() => [Date.now() - 3600000, Date.now() + 3600000].map(ms => {
    const date = new Date(ms);
    return new Date(ms - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  }));
  await page.getByLabel("Estimate observed").fill(dates[0]!);
  await page.getByLabel("Estimate expires").fill(dates[1]!);
  await page.getByRole("button", { name: "Start paper run" }).click();
  const card = page.getByRole("article", { name: "weather-paper" });
  await expect(card).toContainText("Waiting for the first paper check");
  await card.getByRole("button", { name: "Check market now" }).click();
  await expect(card).toContainText("no affordable positive edge");
  await card.getByRole("button", { name: "Pause entries" }).click();
  await expect(card.getByRole("button", { name: "Resume entries" })).toBeVisible();
  await clickNav(page, "Run");
  await page.getByRole("button", { name: "Prediction paper runs" }).click();
  await expect(card).toContainText("paused");
  expect(commands).toEqual(["arm", "tick", "pause"]);
  journey.assertGuards();
});
