import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Locator, Page } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { REPO_ROOT, startJourneyWorkstation } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

const EXAMPLE = join(REPO_ROOT, "docs/examples/joint");
const read = (name: string) => JSON.parse(readFileSync(join(EXAMPLE, name), "utf8"));
/** The value beside a term in a list of facts. */
const fact = (place: Locator, term: string) => place.locator("dt", { hasText: term }).locator("xpath=..").locator("dd");

/** Inspect, save and replay the documented joint pack on the workstation at ``baseURL``, then open its study. */
async function replayed(page: Page, baseURL: string, ready: (page: Page) => Promise<void>) {
  await page.goto(baseURL);
  await ready(page);
  await clickNav(page, "Markets");
  const panel = page.getByRole("region", { name: "Joint BTC paper experiment" });
  await panel.getByRole("button", { name: "Joint BTC paper experiment" }).click();
  await panel.getByLabel("Joint pack file").setInputFiles(join(EXAMPLE, "pack.json"));
  await panel.getByRole("button", { name: "Inspect pack" }).click();
  await expect(panel.getByRole("region", { name: "Review · example" })).toBeVisible();
  await panel.getByRole("button", { name: "Save as draft" }).click();
  await expect(panel.getByText("Saved as a draft. A joint pack never arms.")).toBeFocused();
  await panel.getByLabel("Event recording and spot history").setInputFiles(join(EXAMPLE, "inputs.json"));
  await panel.getByRole("button", { name: "Replay decision" }).click();
  const result = panel.getByRole("region", { name: "Paper decision · simulated" });
  await expect(result.getByRole("heading", { level: 3 })).toBeFocused();
  const receipt = (await fact(result, "Receipt").textContent()) ?? "";
  expect(receipt).toMatch(/^[0-9a-f]{64}$/);
  const study = panel.getByRole("region", { name: "Study this joint decision" });
  await study.getByRole("button", { name: "Study this joint decision" }).click();
  return { panel, study, receipt };
}

test("study a replayed joint decision without a cases file, then reproduce it in another home at phone width", async ({ journey }) => {
  const { page } = journey;
  const pack = read("pack.json");
  // Public catalogue only. The replay and the study use the real local routes.
  await page.route("**/api/v1/markets/prediction**", route => route.fulfill({ json: {
    origin: "Fixture", observed_at_ms: Date.now(), stale: false, markets: [], next_cursor: null,
  } }));

  const sender = await replayed(page, journey.workstation.baseURL, journey.waitForSessionReady);
  // No cases file to write: the decision is the case.
  await expect(sender.study.getByLabel("Cases file", { exact: true })).toHaveCount(0);
  await sender.study.getByRole("button", { name: "Compare this decision" }).click();
  const compared = sender.study.getByRole("region", { name: "This decision compared" });
  await expect(compared.getByRole("heading", { level: 4 })).toBeFocused();
  await expect(compared).toContainText("You chose this decision, so nothing here keeps it from favoring one forecast.");
  await expect(compared).toContainText("This decision is not in the common sample, so nothing is scored.");
  await expect(compared).not.toContainText("Brier");
  await expect(compared.getByRole("region", { name: "Each case" }).locator("tbody td")).toHaveText([
    "2026-12-03 00:00:01.800 UTC", "settled · YES won", "No forecast · no midpoint", "0.55", "0.50",
    "helped: a smaller squared error than the prior's", "No"]);
  await expect(compared).not.toContainText(pack.event_contract.market.market_id);
  await expect(compared).not.toContainText(pack.spot_input.reference);

  await sender.study.getByRole("button", { name: "Create study file" }).click();
  const made = sender.study.getByRole("region", { name: "Study file made · 1 decision" });
  await expect(made.getByRole("heading", { level: 4 })).toBeFocused();
  const digest = (await fact(made, "Study SHA-256").textContent()) ?? "";
  expect(digest).toMatch(/^[0-9a-f]{64}$/);
  const pending = page.waitForEvent("download");
  await made.getByRole("button", { name: "Download study file" }).click();
  const saved = await (await pending).path();
  const text = readFileSync(saved, "utf8");
  // The study file holds digests of the case, never the case: no pack, recording, spot row or free text.
  expect(JSON.parse(text)).toMatchObject({ format: "krellbot.btc-study-transfer.v1", study_sha256: digest });
  for (const words of [pack.spot_input.reference, pack.event_contract.market.market_id, "candles"]) {
    expect(text).not.toContain(words);
  }

  const other = await startJourneyWorkstation();
  try {
    expect(other.homeDir).not.toEqual(journey.workstation.homeDir);
    await page.context().clearCookies();
    await page.setViewportSize({ width: 390, height: 844 });
    // The other home saves the same pack revision and replays the decision on the same inputs, to the same receipt.
    const receiver = await replayed(page, other.baseURL, journey.waitForSessionReady);
    expect(receiver.receipt).toBe(sender.receipt);
    await receiver.study.getByLabel("Study file", { exact: true }).setInputFiles(saved);
    await receiver.study.getByRole("button", { name: "Inspect study file" }).click();
    const claimed = receiver.study.getByRole("region", { name: "Unverified study file · 1 decision" });
    await expect(claimed.getByRole("heading", { level: 4 })).toBeFocused();
    await expect(claimed).toContainText("These are the file's own claims, and nothing has checked them yet.");

    await receiver.study.getByRole("button", { name: "Verify every decision" }).click();
    const verified = receiver.study.getByRole("region", { name: "Verified · every decision reproduced" });
    await expect(verified.getByRole("heading", { level: 4 })).toBeFocused();
    await expect(verified).toContainText("Decisions1");
    await expect(verified).toContainText("Fills1");
    await expect(verified).toContainText(digest);
    await expect(verified).toContainText("That shows this pack revision and these inputs reproduce the study file.");

    await receiver.study.getByRole("button", { name: "Replay this decision" }).click();
    const reproduced = receiver.study.getByRole("region", { name: "Decision 1 · reproduced in this home" });
    await expect(reproduced.getByRole("heading", { level: 4 })).toBeFocused();
    for (const side of ["Study file", "This home"]) {
      const shown = reproduced.getByRole("region", { name: side, exact: true });
      await expect(shown).toContainText("buy yes 2 at 0.5 · fee 0.035");
      await expect(shown).toContainText("Cash 5.165 · Fees 0.035 · Payout 2");
    }
    // Nothing here saves, arms or runs. A file field also has the button role, so count the buttons themselves.
    await expect(receiver.study.locator("button")).toHaveText(["Study this joint decision", "Compare this decision",
      "Create study file", "Inspect study file", "Verify every decision", "Replay this decision"]);
    await expect(receiver.panel.getByRole("link")).toHaveCount(0);
    // At phone width the panel does not scroll sideways, and each control is a 44 px target.
    expect(await receiver.panel.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
    for (const control of await receiver.study.locator("button, select").all()) {
      expect((await control.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
    }

    // Other inputs clear the receipt, and with it the study and everything it showed.
    await receiver.panel.getByLabel("Event recording and spot history").setInputFiles(join(EXAMPLE, "pack.json"));
    await expect(receiver.study).toHaveCount(0);
    other.commandLog.assertAll();
  } finally {
    await other.stop();
  }
  journey.assertGuards();
});
