import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

const EXAMPLE = join(REPO_ROOT, "docs/examples/joint");
const read = (name: string) => JSON.parse(readFileSync(join(EXAMPLE, name), "utf8"));

test("compare your own BTC study case on one common sample at phone width", async ({ journey }) => {
  const { page } = journey;
  // The documented joint pack and its inputs, as the one case of a comparison.
  const pack = read("pack.json");
  const inputs = read("inputs.json");
  const cases = [{ ...inputs, mapping: pack.spot_input, decision_ms: pack.decision_ms, as_of_ms: pack.as_of_ms,
    pack: pack.event_contract }];
  const casesFile = { name: "cases.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(cases)) };
  // Public catalogue only. The comparison uses the real local route.
  await page.route("**/api/v1/markets/prediction**", route => route.fulfill({ json: {
    origin: "Fixture", observed_at_ms: Date.now(), stale: false, markets: [], next_cursor: null,
  } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Markets");
  const panel = page.getByRole("region", { name: "Frozen BTC studies" });
  await panel.getByRole("button", { name: "Frozen BTC studies" }).click();
  await panel.getByLabel("Cases file", { exact: true }).setInputFiles(casesFile);
  await panel.getByRole("button", { name: "Compare your cases" }).click();

  const compared = panel.getByRole("region", { name: "Your cases compared · 1 case" });
  await expect(compared.getByRole("heading", { level: 3 })).toBeFocused();
  // The documented recording is a fixture, which never stands for the market, so the case has no midpoint and stays
  // out of the common sample: counts only, and no score.
  await expect(compared).toContainText("None of these cases is in the common sample, so nothing is scored.");
  await expect(compared).toContainText("Cases in the common sample: needs 100, 100 short");
  await expect(compared).not.toContainText("Brier");
  await expect(compared).toContainText("This is research on recorded data, not market performance or a reason to trade.");
  const table = compared.getByRole("region", { name: "Each case" });
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await expect(table.locator("tbody td")).toHaveText(["2026-12-03 00:00:01.800 UTC", "settled · YES won",
    "No forecast · no midpoint", "0.55", "0.50", "helped: a smaller squared error than the prior's", "No"]);
  // Nothing of the case comes back but its forecasts: no market name and no spot reference.
  await expect(compared).not.toContainText(pack.event_contract.market.market_id);
  await expect(compared).not.toContainText(pack.spot_input.reference);
  // Nothing here saves, arms or runs. A file field also has the button role, so count the buttons themselves.
  await expect(panel.locator("button")).toHaveText(["Frozen BTC studies", "Compare your cases", "Create study file",
    "Inspect study file"]);
  await expect(panel.getByRole("link")).toHaveCount(0);

  // At phone width the panel does not scroll sideways. The cases scroll inside it, and a keyboard can reach them.
  expect(await panel.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
  expect(await table.evaluate(node => node.scrollWidth > node.clientWidth)).toBe(true);
  await table.focus();
  await expect(table).toBeFocused();
  for (const control of await panel.locator("button, select").all()) {
    expect((await control.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  }
  journey.assertGuards();
});
