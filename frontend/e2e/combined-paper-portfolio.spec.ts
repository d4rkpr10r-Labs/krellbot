import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { clickNav } from "../journeys/helpers/journey-steps";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";

test.use({ predictionVenueFixtures: true, wizardColdOpen: "fresh" });

test("a stopped crypto position and an event fill share the paper portfolio through settlement", async ({ journey }) => {
  const { page, workstation } = journey;
  // A stopped paper spot strategy held 2 SUI. The journal and wallet agree.
  const ts = 1_772_409_600;
  const pair = "SUIUSD";
  const coid = "fixture-order";
  mkdirSync(join(workstation.homeDir, "journal"), { recursive: true });
  appendFileSync(join(workstation.homeDir, "journal", "2026-03.jsonl"), JSON.stringify({
    ts, bar_ts: ts * 1000, kind: "tick", venue: "kraken", pack: "spot-fixture",
    detail: { pair, mode: "paper", entry_coid: coid, entry_qty: "2", exit_qty: "0", stop_qty: "0" },
  }) + "\n");
  mkdirSync(join(workstation.homeDir, "run"), { recursive: true });
  writeFileSync(join(workstation.homeDir, "run", "paper-kraken.json"), JSON.stringify({
    venue: "kraken", balances: { USD: "994.98", SUI: "2" }, open_orders: [],
    recent_fills: [{ id: coid, coid, pair, side: "buy", qty: "2", price: "2.5", ts_ms: ts * 1000, fee: "0.02" }],
  }));

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(workstation.baseURL);
  await page.getByTestId("first-run-wizard-browse-markets").click();
  await page.locator(".market-list a").first().click();
  const ticker = new URL(page.url()).searchParams.get("market");
  const pack = JSON.parse(readFileSync(join(REPO_ROOT, "tests/fixtures/predictions/probability-edge-v2.json"), "utf8"));
  pack.market.market_id = ticker;
  pack.risk.per_order_contracts = "5";
  await page.getByRole("button", { name: "Paper trade this market" }).click();
  await page.getByLabel("Strategy setup").selectOption("pack");
  await page.getByLabel("Strategy pack JSON").setInputFiles({
    name: "test.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(pack)),
  });
  await page.getByRole("button", { name: "Start paper run from pack" }).click();
  const run = page.getByRole("article", { name: pack.id });
  await run.getByRole("button", { name: "Check market now" }).click();
  await expect(run).toContainText("Last decision · filled");

  await clickNav(page, "Run");
  const panel = page.getByRole("region", { name: "Paper portfolio" });
  await panel.getByRole("button", { name: "Paper portfolio" }).click();
  await expect(panel).toContainText("Open and pending (2)");
  await expect(panel).toContainText("Kraken · SUI/USD");
  await expect(panel).toContainText("open · Run stopped");
  await expect(panel).toContainText("7.50 USD");
  const link = panel.getByRole("link", { name: "Kalshi · " + ticker });
  for (const width of [390, 320, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    await expect(link).toBeVisible();
    expect(await link.evaluate(el => el.getBoundingClientRect().height)).toBeGreaterThanOrEqual(44);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  await page.getByRole("button", { name: "Prediction paper runs" }).click();
  await run.getByRole("button", { name: "Pause entries" }).click();
  await expect(panel).toContainText("open · Run paused");
  writeFileSync(join(workstation.homeDir, "market-final"), "");
  await run.getByRole("button", { name: "Check market now" }).click();
  await expect(panel).toContainText("Open and pending (1)");
  await expect(panel).toContainText("Closed and settled (1)");
  await expect(panel).toContainText("2.50 USD");
  await panel.getByText("Closed and settled (1)").click();
  await link.click();
  await expect(page.getByRole("region", { name: "Contract details" })).toContainText(ticker!);
  journey.assertGuards();
});
