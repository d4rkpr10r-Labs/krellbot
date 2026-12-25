import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { chooseAdvancedRunMode, clickNav } from "../journeys/helpers/journey-steps";

test("Run opens the first differing ETH decision with inspectable evidence", async ({ journey }) => {
  const { page, workstation } = journey;
  // The engine's own paper ticks over the 24 synthetic ETH bars, and the same bars as a stored dataset.
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "from tests.test_paper_vs_replay_attribution import J10_ROWS, _eth_engine_run, _store_dataset",
    "home = Path(os.environ['KRELLBOT_HOME'])",
    "_eth_engine_run(home)",
    "_store_dataset(home, J10_ROWS)",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.getByRole("button", { name: "Why different?" }).click();
  const panel = page.getByRole("region", { name: "Paper and replay" });
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  await expect(panel).toContainText("not live results and not market performance");
  await expect(panel).toContainText("23 matching decisions");
  await expect(panel).toContainText("First difference at index 10.");
  await expect(panel).toContainText("3403.11");
  await expect(panel).toContainText("3059.98");
  for (const name of ["Journal", "Rule", "Trigger", "Fill"]) {
    const link = panel.getByRole("link", { name, exact: true });
    await link.click();
    const target = await link.getAttribute("href");
    await expect(page.locator(target!)).toBeVisible();
    await expect(page.locator(target!)).toContainText(name);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await page.reload();
  await journey.waitForSessionReady(page);
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  await panel.getByRole("link", { name: "Journal", exact: true }).click();
  await panel.getByRole("link", { name: "Rule", exact: true }).click();
  await panel.getByLabel("Inspect bar").selectOption("11");
  await page.goBack();
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  await panel.getByRole("button", { name: "First difference" }).click();
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeFocused();
  await panel.getByLabel("Inspect bar").selectOption("4");
  expect(new URL(page.url()).hash).toBe("");
  await expect(panel).toContainText("3048.51");
  await expect(panel).toContainText("3051.5650200");
  await panel.getByRole("button", { name: "First difference" }).click();
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  journey.assertGuards();
});

test("Decision markers trace the gap-open stop to its crossing bar and the raise that set it", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "from tests.test_paper_vs_replay_attribution import J10_ROWS, _eth_engine_run, _store_dataset",
    "home = Path(os.environ['KRELLBOT_HOME'])",
    "_eth_engine_run(home)",
    "_store_dataset(home, J10_ROWS)",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.getByRole("button", { name: "Why different?" }).click();
  const panel = page.getByRole("region", { name: "Paper and replay" });
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  const markers = panel.getByRole("region", { name: "Decision markers" });
  await expect(markers).toContainText("in this browser's time zone");
  await expect(markers.getByRole("button", {
    name: /^Paper · Fill · stop · .* at 3059\.98 · trigger 3403\.11 · Rule stop · Input bar 10$/,
  })).toBeVisible();
  await markers.getByRole("button", { name: "Stop set on bar 9" }).click();
  await expect(panel.getByLabel("Inspect bar")).toHaveValue("9");
  await expect(markers.getByRole("button", {
    name: /^Paper · Stop change · raised from [0-9.]+ to 3403\.11 · Rule stop · Input bar 9$/,
  })).toBeVisible();
  await markers.getByRole("button", { name: /^Replay · Fill · entry · .* at 3051\.5650200 · Rule entry · Input bar 4$/ })
    .click();
  await expect(panel.getByLabel("Inspect bar")).toHaveValue("4");
  // By keyboard, as by pointer.
  await markers.getByRole("button", { name: "Stop crossed on bar 10" }).focus();
  await page.keyboard.press("Enter");
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  // The bar track scrolls inside the panel: the page itself never scrolls sideways.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  const target = await markers.getByRole("button", { name: "Stop set on bar 9" }).boundingBox();
  expect(target!.height).toBeGreaterThanOrEqual(44);
  journey.assertGuards();
});

test("Decision markers read a daily-loss hold as a refusal with its rule and input bar", async ({ journey }) => {
  const { page, workstation } = journey;
  // Paper ticks to the first entry signal, which the daily loss limit held, and the same bars as a stored dataset.
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "from tests.test_paper_vs_replay_attribution import J10_ROWS, _arm_eth, _flat_until_entry, _journal, _store_dataset",
    "home = Path(os.environ['KRELLBOT_HOME'])",
    "arm = _arm_eth(home)",
    "_store_dataset(home, J10_ROWS)",
    "_journal(home, *_flat_until_entry(arm, intent_refused='daily_loss_limit'))",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.getByRole("button", { name: "Why different?" }).click();
  const panel = page.getByRole("region", { name: "Paper and replay" });
  await expect(panel.getByRole("heading", { name: "Bar 4 · A gate held the signal" })).toBeVisible();
  await panel.getByLabel("Inspect bar").selectOption("0");
  const markers = panel.getByRole("region", { name: "Decision markers" });
  await markers.getByRole("button", {
    name: "Paper · Refusal · daily loss limit · The daily loss limit held new entries. · Rule daily loss · Input bar 4",
  }).click();
  await expect(panel.getByRole("heading", { name: "Bar 4 · A gate held the signal" })).toBeVisible();
  // The hold is a refusal: no paper order or fill is claimed for it.
  await expect(markers.getByRole("button", { name: /^Paper · (Intent|Fill) / })).toHaveCount(0);
  journey.assertGuards();
});

test("Rerun the other rule shows both versioned stops at the divergence, beside unchanged paper evidence", async ({ journey }) => {
  const { page, workstation } = journey;
  const seed = runGuardedCli(["-c", [
    "import os",
    "from pathlib import Path",
    "from tests.test_paper_vs_replay_attribution import J10_ROWS, _eth_engine_run, _store_dataset",
    "home = Path(os.environ['KRELLBOT_HOME'])",
    "_eth_engine_run(home)",
    "_store_dataset(home, J10_ROWS)",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(seed.status, seed.stderr).toBe(0);
  await chooseAdvancedRunMode(page);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.getByRole("button", { name: "Why different?" }).click();
  const panel = page.getByRole("region", { name: "Paper and replay" });
  await expect(panel.getByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeVisible();
  const fill = panel.locator('section[id$="-Fill"]');
  const recorded = await fill.textContent();
  await panel.getByRole("button", { name: "Rerun the other rule" }).click();
  const rules = panel.getByRole("region", { name: "Both stop rules on bar 10, simulated" });
  // Static v1, the replay's own rule, stays long and stops on bar 11; the raised stop fires on bar 10.
  await expect(rules).toContainText("Queued exit for the next open");
  await expect(rules).toContainText("First stop on bar 11");
  await expect(rules).toContainText("First stop on bar 10");
  await expect(rules).toContainText("trigger 3403.11301269531268");
  await expect(rules).toContainText("3059.9892400");
  await expect(rules).toContainText("Simulated on this machine");
  // The paper evidence still reads as recorded, and focus stays on the toggle.
  expect(await fill.textContent()).toBe(recorded);
  await expect(fill).toContainText("3059.98");
  await expect(panel.getByRole("button", { name: "Close stop comparison" })).toBeFocused();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect((await panel.getByRole("button", { name: "Close stop comparison" }).boundingBox())!.height)
    .toBeGreaterThanOrEqual(44);
  // Another bar closes the pair.
  await panel.getByLabel("Inspect bar").selectOption("9");
  await expect(rules).toHaveCount(0);
  await expect(panel.getByRole("button", { name: "Rerun the other rule" })).toHaveAttribute("aria-expanded", "false");
  journey.assertGuards();
});
