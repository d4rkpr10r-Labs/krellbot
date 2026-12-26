import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Locator, Page } from "@playwright/test";
import { expect, runGuardedCli, test } from "./journey-harness/journey-harness";
import { startJourneyWorkstation } from "./journey-harness/spawn-layer";
import { clickNav } from "../journeys/helpers/journey-steps";

// A sender who edits a draft: step 7's cash changes and every digest is sealed again.
const CHANGE_STEP_7 = [
  "import sys",
  "from pathlib import Path",
  "from krellbot.application import experiment_transfer as transfer",
  "from tests.test_experiment_verifier import rehash",
  "body, _ = transfer.attach(Path(sys.argv[-1]).read_bytes())",
  'body["sequence"][7]["cash"] = "777"',
  "sys.stdout.write(transfer.export(rehash(body)).decode())",
].join("\n");

async function openPanel(page: Page, url: string, ready: (page: Page) => Promise<void>) {
  await page.goto(url);
  await ready(page);
  await clickNav(page, "Research");
  const summary = page.getByText("Share or verify an experiment", { exact: true });
  await summary.click();
  await expectTouchTarget(summary);
}

async function expectTouchTarget(control: Locator) {
  expect((await control.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
}

async function expectNoSidewaysScroll(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
}

test("a draft made on one workstation verifies on another, and a changed copy shows its first mismatch", async ({ journey }) => {
  const { page, workstation } = journey;
  await page.setViewportSize({ width: 390, height: 844 });
  await openPanel(page, workstation.baseURL, journey.waitForSessionReady);
  const make = page.getByRole("region", { name: "Make a draft to share" });
  await expectTouchTarget(make.getByRole("combobox", { name: "Experiment", exact: true }));
  await make.getByRole("button", { name: "Make draft" }).click();
  await expect(make.getByRole("status")).toHaveText("Draft ready: Spot experiment, 50 steps.");
  await expectTouchTarget(make.getByRole("button", { name: "Make draft" }));
  const downloading = page.waitForEvent("download");
  await make.getByRole("button", { name: "Download draft" }).click();
  const draftPath = join(workstation.homeDir, "experiment-draft.json");
  await (await downloading).saveAs(draftPath);
  const draft = readFileSync(draftPath);
  await expect(make).toContainText(createHash("sha256").update(draft).digest("hex"));
  await expectNoSidewaysScroll(page);

  const changed = runGuardedCli(["-c", CHANGE_STEP_7, draftPath], {
    home: workstation.homeDir,
    commandLog: workstation.commandLog,
  });
  expect(changed.status, changed.stderr).toBe(0);
  const changedPath = join(workstation.homeDir, "changed-draft.json");
  writeFileSync(changedPath, changed.stdout);

  const receiver = await startJourneyWorkstation();
  try {
    expect(receiver.homeDir).not.toBe(workstation.homeDir);
    // Both workstations serve 127.0.0.1, so the sender's session cookie must not reach the receiver.
    await page.context().clearCookies();
    await openPanel(page, receiver.baseURL, journey.waitForSessionReady);
    const check = page.getByRole("region", { name: "Check a draft" });
    await expectTouchTarget(check.getByLabel("Draft file", { exact: true }));
    await check.getByLabel("Draft file", { exact: true }).setInputFiles(draftPath);
    await check.getByRole("button", { name: "Read draft" }).click();
    await expect(check.getByRole("status")).toHaveText("Draft read: Spot experiment, 50 steps. Not verified.");
    await expect(check).toContainText(createHash("sha256").update(draft).digest("hex"));
    await expect(check).toContainText("It carries the synthetic rehearsal");
    await expect(check).not.toContainText("Verified:");
    await check.getByRole("button", { name: "Verify draft" }).click();
    await expect(check.getByRole("status")).toHaveText("Verified: all 50 steps reproduce on this workstation.");
    await expect(check).toContainText("Synthetic rehearsal data, not market performance.");
    await expectTouchTarget(check.getByRole("button", { name: "Verify draft" }));

    // Choosing another file clears every answer about the first.
    await check.getByLabel("Draft file", { exact: true }).setInputFiles(changedPath);
    await expect(check.getByRole("status")).toHaveText("");
    await expect(check.getByRole("button", { name: "Verify draft" })).toHaveCount(0);
    await check.getByRole("button", { name: "Read draft" }).click();
    await expect(check.getByRole("status")).toHaveText("Draft read: Spot experiment, 50 steps. Not verified.");
    await check.getByRole("button", { name: "Verify draft" }).click();
    await expect(check.getByRole("status")).toHaveText("Does not verify. First mismatch at step 7: cash.");
    await expect(check).toContainText("Steps count from 0, as in the draft.");
    await expect(check).toContainText("Cash in the draft: 777.");
    await expect(check).not.toContainText("Verified:");
    await expectNoSidewaysScroll(page);
    receiver.commandLog.assertAll();
  } finally {
    await receiver.stop();
  }
  journey.assertGuards();
});
