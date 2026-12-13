/** Three fresh homes. Public responses are fixtures. Only the local paper engines execute. */
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

test("inspect the pinned starter before starting an independent Coinbase paper account", async ({journey}) => {
  const { page, workstation } = journey;
  await page.setViewportSize({width:390, height:844});
  await page.goto(workstation.baseURL);
  const next = page.getByTestId("first-run-wizard-primary");
  await next.click();
  await page.getByTestId("first-run-wizard-market").selectOption("coinbase");
  const starter = "starter-dual-ma-crossover";
  const tile = page.getByTestId("first-run-wizard-tile-" + starter);
  await expect(page.getByText("Explore a pinned run")).toHaveCount(3);
  await tile.getByText("Explore a pinned run").click();
  await expect(tile).toContainText("Kraken SUI/USD");
  await tile.getByLabel("Example allocation").selectOption("5");
  await expect(tile).toContainText("Example variant · Limit 5%");
  await expect(tile).toContainText("signaled a buy");
  await tile.getByText("Reproduction hashes").click();
  await expect(tile.locator("code")).toHaveCount(5);
  expect(journey.guards.commands.records).toEqual([]);
  await tile.getByText("Explore a pinned run").click();
  await page.getByTestId("first-run-wizard-use-" + starter).click();
  const review = page.getByTestId("paper-run-summary");
  await expect(review).toContainText("Coinbase");
  await expect(review).toContainText("BTC/USD");
  await expect(review).toContainText("crosses above");
  await expect(review).toContainText("At most 25%");
  await expect(review).toContainText("whole paper balance");
  await expect(review).toContainText("Too few closed bars");
  await expect(page.getByTestId("spot-contract")).toContainText("1.2% fee and 0.05% price adjustment");
  await expect(next).toHaveText("Start paper run");
  expect(journey.guards.commands.records.some(record => record.commandName === "paper.arm")).toBe(false);
  await next.click();
  await expect(page.getByTestId("first-run-wizard")).toHaveAttribute("data-wizard-step","status");
  await next.click();
  await next.click();
  await journey.waitForSessionReady(page);

  // Supply only the same public input fixtures used by first-run-btc-markets.
  const source = {endpoint:"fixture://wave", retrieved_at:"2020-01-01T00:00:00Z", source_version:"test", payload_sha256:"0".repeat(64)};
  const rules = {schema_version:"1", venue:"coinbase", canonical_pair:"BTC-USD", venue_symbol:"BTC-USD",
    base_asset:"BTC", quote_asset:"USD", min_quantity:"0.000001", min_notional:"1", quantity_increment:"0.000001",
    price_increment:"0.01", source, usable_until:"2099-01-01T00:00:00Z"};
  const home = workstation.homeDir;
  writeFileSync(join(home,"run","instrument-rules.json"), JSON.stringify({schema_version:"1", records:{coinbase:{"BTC-USD":rules}}}));
  const csv = join(home,"data","btc-wave.csv");
  const rows = Array.from({length:30}, (_, i) => [i*3600000,10,11,9,10,100].join(","));
  rows.push([30*3600000,20,21,19,20,100].join(","));
  writeFileSync(csv,"ts_ms,open,high,low,close,volume\n" + rows.join("\n") + "\n");
  const tick = runGuardedCli(["-m","krellbot","tick","--venue","coinbase","--offline-candles",csv],
    {home, commandLog:workstation.commandLog});
  expect(tick.status, tick.stderr + tick.stdout).toBe(0);
  await clickNav(page,"Run");
  await expect(page.getByTestId("run-guided-watch-market")).toContainText("BTC/USD");
  await expect(page.getByTestId("run-guided-watch-position")).toContainText(/Holding .* BTC, with .*pretend cash left/);
  const history = await page.evaluate(async () => (await fetch("/api/v1/paper/history")).json());
  expect(history.runs[0].recent_fills[0].side).toBe("buy");
  journey.assertGuards();
});

test.describe("first event decision", () => {
  test.use({ predictionVenueFixtures:true });

  for (const provider of ["kalshi","polymarket"] as const) {
    test("inspect the pinned " + provider + " example before a distinct paper fill", async ({journey}) => {
      const { page, workstation } = journey;
      await page.setViewportSize({width:390, height:844});
      await page.goto(workstation.baseURL);
      await expect(page.getByTestId("first-run-wizard")).toBeVisible();
      await journey.waitForSessionReady(page);
      await clickNav(page,"Markets");
      await page.getByLabel("Provider").selectOption(provider);
      await page.locator(".market-list a").first().click();
      await expect(page.getByRole("row",{name:/Buy YES/})).toBeVisible();
      await page.getByRole("button",{name:"Paper trade this market"}).click();
      const market = new URL(page.url()).searchParams.get("market");
      const contract = page.getByTestId("event-contract");
      await expect(contract).toContainText(market!);
      await expect(contract).toContainText(provider === "kalshi" ? "series and event taker schedule" : "market taker rate");
      await expect(contract).toContainText("Unknown fees block entry");
      const guide = page.locator("details").filter({has:page.locator("summary").filter({hasText:/Try the pinned/})}).last();
      await guide.locator("summary").click();
      await expect(guide).toContainText(provider === "kalshi" ? "2.5875 USD" : "2.5625 pUSD");
      await expect(guide).toContainText("at least 0.02 per contract");
      await guide.getByRole("button",{name:"Replay the repeated book"}).click();
      await expect(guide.getByRole("status")).toContainText("Both books have the same timestamp");
      await guide.getByRole("button",{name:"Replay a later book"}).click();
      await expect(guide.getByRole("status")).toContainText("5 YES contracts filled");
      await expect(guide.getByRole("status")).toContainText(provider === "kalshi" ? "97.4125 USD" : "97.4375 pUSD");
      await expect(page.getByLabel("YES probability")).toHaveValue("");
      expect(journey.guards.commands.records.map(record => new URL(record.url).pathname))
        .toEqual(["/api/v1/prediction-replay","/api/v1/prediction-replay"]);
      await guide.locator("summary").click();
      await page.getByLabel("Strategy setup").selectOption("pack");
      const pack = JSON.parse(readFileSync(join(REPO_ROOT,"tests/fixtures/predictions/probability-edge-v2.json"),"utf8"));
      pack.market = {provider, market_id:market};
      pack.forecast.probability_yes = provider === "kalshi" ? "0.90" : "0.10";
      pack.risk.per_order_contracts = "5";
      await page.getByLabel("Strategy pack JSON").setInputFiles({
        name:"strategy.json", mimeType:"application/json", buffer:Buffer.from(JSON.stringify(pack)),
      });
      const review = page.getByTestId("paper-run-summary");
      await expect(review).toContainText(market!);
      await expect(review).toContainText("at least 0.04 per contract");
      await expect(review).toContainText("Up to 5 contracts");
      await expect(review).toContainText("12 in paper funds");
      await expect(review).toContainText("No fill without a newer book");
      await page.getByRole("button",{name:"Start paper run from pack"}).click();
      const card = page.getByRole("article",{name:pack.id});
      await expect(card).toContainText("Waiting for the first paper check");
      await card.getByRole("button",{name:"Check market now"}).click();
      await expect(card).toContainText("Last decision · filled");
      await expect(card).toContainText("estimated advantage after fees");
      await expect(card).toContainText("minimum of 0.04.");
      await expect(card).toContainText(provider === "kalshi" ? "fill 5 YES" : "fill 5 NO");
      await card.getByText("Paper order receipts (1)").click();
      await expect(card).toContainText("Filled 5 of 5");
      journey.assertGuards();
    });
  }
});
