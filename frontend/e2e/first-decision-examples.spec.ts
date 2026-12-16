/** C-09 moderator rehearsal. One cold installation per task. No human timings. */
import type { Locator, Page } from "@playwright/test";
import { test, expect, type JourneyScope } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

async function freshWorkspace(journey: JourneyScope) {
  const { page, workstation } = journey;
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(workstation.baseURL);
  await expect(page.getByTestId("first-run-wizard")).toBeVisible();
  await journey.waitForSessionReady(page);
  await expect(page.getByTestId("app-home-first-viewport")).toBeVisible();
  await expect(page.getByTestId("workspace-setup-tour")).toHaveCount(0);
  return page;
}

// Use the same 44px target as the Workspace chooser in flat-surfaces.spec.ts.
async function checkControls(panel: Locator) {
  const controls = await panel.locator("button:visible, select:visible, summary:visible")
    .evaluateAll(nodes => nodes.map(node => ({
      label: node.textContent?.trim().slice(0, 32),
      height: node.getBoundingClientRect().height,
    })));
  expect(controls.length).toBeGreaterThan(0);
  expect.soft(controls.filter(c => c.height < 43.5)).toEqual([]);
  expect.soft(await panel.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
}

test("Workspace shows both ETH exits and reproduces the original on reset", async ({ journey }) => {
  const page = await freshWorkspace(journey);
  await page.getByRole("button", { name: "Try an ETH stop example" }).click();
  const example = page.getByRole("region", { name: "ETH stop example" });
  const status = example.getByRole("status");
  await expect(status).toContainText("Only the ratcheted stop sold on bar 11.");
  await expect(example).toContainText("The low stayed above the stop.");
  await expect(example).toContainText("The bar opened below the stop.");
  await expect(example).toContainText("0.05% slippage per fill");
  await expect(example).toContainText("A candle cannot tell us how much ETH was available.");
  await example.getByText("Rules and evidence for this distance").click();
  const original = await example.innerText();
  await checkControls(example);

  await example.getByLabel("Stop distance").selectOption("7");
  await expect(status).toContainText("Both rules kept holding on bar 11. Both stops sold on bar 12.");
  await expect(example.getByText(/First stop sale · bar 12/)).toHaveCount(2);
  await example.getByRole("button", { name: "Reset stop distance" }).click();
  await expect(status).toContainText("Only the ratcheted stop sold on bar 11.");
  expect(await example.innerText()).toBe(original);
  expect(journey.guards.commands.records).toEqual([]);
});

const replay = "/api/v1/prediction-replay";

async function step(page: Page, example: Locator, name: string) {
  const response = page.waitForResponse(r =>
    new URL(r.url()).pathname === replay && r.request().method() === "POST");
  await example.getByRole("button", { name }).click();
  const result = await response;
  expect(result.status()).toBe(200);
  return result.json();
}

for (const { provider, unit, cash, fees } of [
  { provider: "kalshi", unit: "USD", cash: "97.4125", fees: "0.0875" },
  { provider: "polymarket", unit: "pUSD", cash: "97.4375", fees: "0.0625" },
]) {
  test(`Run shows the ${provider} wait and reproduces the later fill without opening a run`, async ({ journey }) => {
    const page = await freshWorkspace(journey);
    await clickNav(page, "Run");
    const runs = page.getByRole("region", { name: "Prediction paper runs" });
    await runs.getByRole("button", { name: "Prediction paper runs" }).click();
    await expect(runs.getByText("No prediction paper runs yet.")).toBeVisible();
    const example = runs.locator("details").filter({ hasText: "Why is the paper run waiting?" });
    await example.getByText("Why is the paper run waiting?").click();
    await example.getByLabel("Example venue").selectOption(provider);
    const status = example.getByRole("status");
    await checkControls(example);

    async function replayBoth() {
      const pending = await step(page, example, "Replay the repeated book");
      expect(pending).toMatchObject({ provider, source: "Fixture", pending_at_end: true,
        observation_count: 2, account: { orders: [], cash: "100", fees: "0" } });
      await expect(status).toContainText("Both books have the same timestamp.");
      await expect(status).toContainText(`Remaining cash · 100 ${unit} · Fees · 0 ${unit}`);
      const filled = await step(page, example, "Replay a later book");
      expect(filled).toMatchObject({ provider, pending_at_end: false,
        observation_count: 3, account: { cash, fees }, evidence: {
          ordered_decisions_sha256: expect.stringMatching(/^[a-f0-9]{64}$/),
          cash_sha256: expect.stringMatching(/^[a-f0-9]{64}$/),
        } });
      expect(filled.events.slice(0, 2)).toEqual(pending.events);
      expect(filled.events[2]).toMatchObject({status: "filled", order: {filled: "5", intent: "buy_yes"}});
      expect(filled.events[2].at_ms - filled.events[0].at_ms).toBe(2000);
      await expect(status).toContainText("5 YES contracts filled on the later book.");
      await expect(status).toContainText("Its settlement is unknown.");
      await expect(status).toContainText(`Remaining cash · ${cash} ${unit} · Fees · ${fees} ${unit}`);
      return [pending, filled];
    }

    const results = await replayBoth();
    await example.getByRole("button", { name: "Restart the example" }).click();
    await expect(status).not.toContainText("Remaining cash");
    expect(await replayBoth()).toEqual(results);
    expect(journey.guards.commands.records.map(r => [r.method, new URL(r.url).pathname]))
      .toEqual(Array(4).fill(["POST", replay]));
  });
}
