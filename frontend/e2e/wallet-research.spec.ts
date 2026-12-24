import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

for (const width of [390, 1440]) {
  test(`replay a saved public wallet on paper and remove it at ${width}px`, async ({journey}) => {
    const {page, workstation} = journey;
    // Three local captures of Polymarket contract 123, 15 seconds apart, then one tracked address with two saved trades:
    // one on that contract and one on another. The trades are saved through main's reader with its read stubbed out,
    // so nothing is read from Polymarket.
    const seed = runGuardedCli(["-c", [
      "import os, time",
      "from decimal import Decimal",
      "from pathlib import Path",
      "from unittest.mock import patch",
      "from tests.test_wallet_copy import NOW, CONDITION, read_book",
      "from tests.test_wallet_research import ADDRESS, trade",
      "from krellbot.application import wallet_research as reader",
      "home = Path(os.environ['KRELLBOT_HOME'])",
      "for stamp in [NOW, NOW + 15000, NOW + 30000]:",
      "    with patch.object(time, 'time_ns', return_value=stamp * 1000000), patch.dict(os.environ, KRELLBOT_PREDICTIONS_OFFLINE='0'):",
      "        assert read_book(home, stamp)['captured'] == 1",
      "reader.change(home, dict(action='track', address=ADDRESS), lambda: NOW + 4000)",
      "legs = [trade(conditionId=CONDITION, price=Decimal('0.62'), timestamp=NOW // 1000 + 1), trade(price=Decimal('0.55'), timestamp=NOW // 1000 + 2)]",
      "with patch.object(reader, '_read', return_value=legs), patch.object(reader, 'prediction_offline', return_value=False):",
      "    reader.change(home, dict(action='refresh', address=ADDRESS), lambda: NOW + 4000)",
    ].join("\n")], {home: workstation.homeDir, commandLog: workstation.commandLog});
    expect(seed.status, seed.stderr).toBe(0);
    await page.setViewportSize({width, height: 900});
    // The separate catalogue opens with Markets. Only the wallet routes use the real API here.
    await page.route("**/api/v1/markets/prediction**", route => route.fulfill({
      json: {origin: "Fixture", observed_at_ms: Date.now(), stale: false, markets: [], next_cursor: null},
    }));
    const urls: string[] = [];
    const wallets: string[] = [];
    page.on("request", request => {
      const url = new URL(request.url());
      urls.push(url.href);
      if (url.pathname.startsWith("/api/v1/prediction-wallets")) wallets.push(request.method() + " " + url.pathname);
    });
    await page.goto(workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Markets");
    const panel = page.getByRole("region", {name: "Wallet research"});
    await expect(panel.getByRole("button", {name: "Open wallet research"})).toBeVisible();
    expect(wallets, "opening Markets reads no wallet").toEqual([]);

    await panel.getByRole("button", {name: "Open wallet research"}).click();
    await expect(panel.getByRole("heading", {name: "0x" + "a".repeat(40)})).toBeVisible();
    await expect(panel).toContainText("2 of at most 500");
    await panel.getByText("Observed trades (2)", {exact: true}).click();
    await expect(panel).toContainText("BUY 5 at 0.62");
    await expect(panel).toContainText("by Polymarket's clock");
    await panel.getByLabel("Polymarket market ID").fill("123");
    const replay = panel.getByRole("button", {name: "Replay paper copy"});
    await replay.focus();
    await page.keyboard.press("Enter");
    const result = panel.getByRole("region", {name: "Simulated copy · market 123"});
    await expect(result.getByRole("heading", {name: "Simulated copy · market 123"})).toBeFocused();
    await expect(result).toContainText("2 saved trades: 1 filled · 0 partly filled · 1 skipped.");
    await expect(result).toContainText("This trade was on a different contract.");
    await expect(result).toContainText("Not market performance or advice.");
    await expect(result).toContainText("5 YES");
    await result.getByText("Evidence fingerprints", {exact: true}).click();
    expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (width === 390) {
      const small = await panel.locator("button:visible, summary:visible")
        .evaluateAll(nodes => nodes.filter(node => node.getBoundingClientRect().height < 44).map(node => node.textContent));
      expect(small, "every control is at least 44px tall on a phone").toEqual([]);
    }

    await panel.getByRole("button", {name: "Remove address"}).click();
    await panel.getByRole("button", {name: "Confirm removal"}).click();
    await expect(panel).toContainText("No tracked addresses.");
    await expect(panel.getByRole("heading", {name: "Polymarket wallet research"})).toBeFocused();
    expect(wallets).toEqual([
      "GET /api/v1/prediction-wallets",
      "POST /api/v1/prediction-wallets/copy",
      "POST /api/v1/prediction-wallets",
    ]);
    expect(urls.filter(url => /0x[0-9a-f]{40}/i.test(url)), "an address never travels in a URL").toEqual([]);
    journey.assertGuards();
  });
}
