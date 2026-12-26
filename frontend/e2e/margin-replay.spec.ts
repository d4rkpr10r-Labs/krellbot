import { test, expect, runGuardedCli } from "./journey-harness/journey-harness";
import { clickNav, openTechnicalJson } from "../journeys/helpers/journey-steps";

test("a saved isolated short collects funding, then a mark gap liquidates it with an uncovered loss on a phone", async ({ journey }) => {
  const { page, workstation } = journey;
  const source = runGuardedCli(["-c", [
    "import json",
    "from tests.test_margin_replay import plan, recording, set_bar",
    "gap = recording()",
    "set_bar(gap['marks'], 4, open=130, high=130, low=130, close=130)",
    "print(json.dumps([plan(), recording(), gap]))",
  ].join("\n")], { home: workstation.homeDir, commandLog: workstation.commandLog });
  expect(source.status, source.stderr).toBe(0);
  const [pack, tape, gap] = JSON.parse(source.stdout);
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await clickNav(page, "Strategies");
  await page.getByRole("button", { name: "Create new owned strategy", exact: true }).click();
  await (await openTechnicalJson(page)).fill(JSON.stringify(pack));
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByTestId("editor-revision-id")).toBeVisible();
  await page.getByRole("button", { name: "Validate", exact: true }).click();
  const panel = page.getByRole("region", { name: "Margin replay", exact: true });
  const input = panel.getByLabel("Recording JSON");
  const replay = panel.getByRole("button", { name: "Replay margin plan" });
  await expect(panel).toContainText("exactly as you entered them. It cannot check where they came from.");
  await input.fill(JSON.stringify(tape));
  await replay.click();
  await expect(panel.getByRole("status")).toHaveText("1 simulated fill · No liquidation");
  await expect(panel).toContainText("Simulated on this recording. Not market performance and not a forecast.");
  await expect(panel).toContainText("Terms, marks and rates as entered · Isolated collateral · Available size unknown");
  await expect(panel).toContainText("Short 20.000 open at 100 · Stop 150 · Liquidation price 119.238095238096");
  await expect(panel.getByText("No liquidation", { exact: true })).toBeVisible();
  await expect(panel).toContainText("Net funding received 4.000000 USDT");
  await page.setViewportSize({ width: 390, height: 844 });
  await input.fill(JSON.stringify(gap));
  await expect(panel).not.toContainText("1 simulated fill");
  await replay.click();
  await expect(panel.getByRole("status")).toHaveText("2 simulated fills · Liquidated once · Uncovered loss 95.400000 USDT");
  await expect(panel).toContainText("Liquidated once: the mark reached the liquidation price.");
  await expect(panel).toContainText("Uncovered loss 95.400000 USDT: the loss beyond the isolated collateral.");
  await expect(panel).toContainText("Bar 4 · Funding rate 0.001 on mark 130 · Received 2.600000 USDT");
  // The model's rules wait in a closed section, so the outcome is not buried under them on a phone.
  const rules = panel.getByText("How this replay fills, pays and liquidates");
  const words = panel.getByText("Signals from the closed bar act at the next trade open.");
  await expect(words).toBeHidden();
  await rules.click();
  await expect(words).toBeVisible();
  await panel.getByText("SHA-256 digests").click();
  await expect(panel).not.toContainText("undefined");
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  for (const target of [replay, rules, panel.getByRole("button", { name: "Download margin result" })])
    expect((await target.boundingBox())?.height).toBeGreaterThanOrEqual(44);
  await expect(page.getByTestId("editor-open-in-run")).toBeDisabled();
  journey.assertGuards();
});
