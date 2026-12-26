import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT, startJourneyWorkstation } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

const EXAMPLE = join(REPO_ROOT, "docs/examples/joint");
const read = (name: string) => JSON.parse(readFileSync(join(EXAMPLE, name), "utf8"));

/** Open the study panel in Markets on the workstation at ``baseURL``. */
async function open(page: Page, baseURL: string, ready: (page: Page) => Promise<void>) {
  await page.goto(baseURL);
  await ready(page);
  await clickNav(page, "Markets");
  const panel = page.getByRole("region", { name: "Frozen BTC studies" });
  await panel.getByRole("button", { name: "Frozen BTC studies" }).click();
  return panel;
}

test("make a frozen BTC study in one home, then verify it and replay its decision in another at phone width", async ({ journey }) => {
  const { page } = journey;
  // The documented joint pack and its inputs, as the one case of a study.
  const pack = read("pack.json");
  const inputs = read("inputs.json");
  const cases = [{ ...inputs, mapping: pack.spot_input, decision_ms: pack.decision_ms, as_of_ms: pack.as_of_ms,
    pack: pack.event_contract }];
  const casesFile = { name: "cases.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(cases)) };
  // Public catalogue only. The study uses the real local routes.
  await page.route("**/api/v1/markets/prediction**", route => route.fulfill({ json: {
    origin: "Fixture", observed_at_ms: Date.now(), stale: false, markets: [], next_cursor: null,
  } }));

  const sender = await open(page, journey.workstation.baseURL, journey.waitForSessionReady);
  await sender.getByLabel("Cases file", { exact: true }).setInputFiles(casesFile);
  await sender.getByRole("button", { name: "Create study file" }).click();
  const made = sender.getByRole("region", { name: "Study file made · 1 decision" });
  await expect(made.getByRole("heading", { level: 3 })).toBeFocused();
  const digest = (await made.locator("dt", { hasText: "Study SHA-256" }).locator("xpath=..").locator("dd").textContent()) ?? "";
  expect(digest).toMatch(/^[0-9a-f]{64}$/);
  const pending = page.waitForEvent("download");
  await made.getByRole("button", { name: "Download study file" }).click();
  const download = await pending;
  const saved = await download.path();
  const text = readFileSync(saved, "utf8");
  // The study file holds digests of the case, never the case: no recording, mapping or pack text.
  expect(JSON.parse(text)).toMatchObject({ format: "krellbot.btc-study-transfer.v1", study_sha256: digest });
  expect(text).not.toContain(pack.spot_input.reference);
  expect(text).not.toContain(pack.event_contract.market.market_id);

  const other = await startJourneyWorkstation();
  try {
    expect(other.homeDir).not.toEqual(journey.workstation.homeDir);
    await page.context().clearCookies();
    await page.setViewportSize({ width: 390, height: 844 });
    const receiver = await open(page, other.baseURL, journey.waitForSessionReady);
    await receiver.getByLabel("Study file", { exact: true }).setInputFiles(saved);
    await receiver.getByRole("button", { name: "Inspect study file" }).click();
    const claimed = receiver.getByRole("region", { name: "Unverified study file · 1 decision" });
    await expect(claimed.getByRole("heading", { level: 3 })).toBeFocused();
    await expect(claimed).toContainText("These are the file's own claims, and nothing has checked them yet.");

    await receiver.getByLabel("Cases file", { exact: true }).setInputFiles(casesFile);
    await receiver.getByRole("button", { name: "Verify every decision" }).click();
    const verified = receiver.getByRole("region", { name: "Verified · every decision reproduced" });
    await expect(verified.getByRole("heading", { level: 3 })).toBeFocused();
    await expect(verified).toContainText("Decisions1");
    await expect(verified).toContainText("Fills1");
    await expect(verified).toContainText("Executions that did not run1");
    await expect(verified).toContainText(digest);

    await receiver.getByRole("button", { name: "Replay this decision" }).click();
    const replayed = receiver.getByRole("region", { name: "Decision 1 · reproduced in this home" });
    await expect(replayed.getByRole("heading", { level: 3 })).toBeFocused();
    for (const side of ["Study file", "This home"]) {
      const shown = replayed.getByRole("region", { name: side, exact: true });
      await expect(shown).toContainText("Market midpointYES probability noneSkipped · no midpoint");
      await expect(shown).toContainText("buy yes 2 at 0.5 · fee 0.035");
      await expect(shown).toContainText("Cash 5.165 · Fees 0.035 · Payout 2");
    }
    // Nothing here saves, arms or runs. A file field also has the button role, so count the buttons themselves.
    await expect(receiver.locator("button")).toHaveText(
      ["Frozen BTC studies", "Compare your cases", "Create study file", "Inspect study file", "Verify every decision",
        "Replay this decision"]);
    await expect(receiver.getByRole("link")).toHaveCount(0);
    // At phone width the panel does not scroll sideways, and each control is a 44 px target.
    expect(await receiver.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
    for (const control of await receiver.locator("button, select").all()) {
      expect((await control.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
    }
    other.commandLog.assertAll();
  } finally {
    await other.stop();
  }
  journey.assertGuards();
});
