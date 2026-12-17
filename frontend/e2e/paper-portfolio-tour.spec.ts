import { expect, test } from "./journey-harness/journey-harness";

test("Run keeps the starter action clear of the phone tour when saved strategies arrive after the portfolio", async ({ journey }) => {
  const { page } = journey;
  await page.addInitScript(() => {
    localStorage.setItem("krellbot.home.setupTour", JSON.stringify({ status: "active", stepId: "strategy" }));
  });
  let release!: () => void;
  const waitForShell = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/v1/strategies/drafts", async route => {
    await waitForShell;
    await route.continue();
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(new URL("/?view=workstation", journey.workstation.baseURL).href);
  await journey.waitForSessionReady(page);
  const card = page.getByTestId("workspace-setup-tour-card");
  try {
    await expect(card).toBeVisible();
    await expect(page.getByRole("button", { name: "Paper portfolio" })).toBeVisible();
    await expect(page.getByTestId("paper-arm-loading")).toBeVisible();
  } finally {
    release();
  }
  const prompt = page.getByTestId("paper-arm-empty");
  await expect(prompt).toBeVisible();
  for (const viewport of [{ width: 390, height: 844 }, { width: 320, height: 740 }]) {
    await page.setViewportSize(viewport);
    await expect.poll(async () => {
      const sheet = await card.boundingBox();
      const button = await prompt.locator("+ button").boundingBox();
      if (!sheet || !button) return false;
      const gap = sheet.y - button.y - button.height;
      return gap >= 12 && gap <= 24;
    }).toBe(true);
    await expect(prompt).toBeInViewport({ ratio: 1 });
    await prompt.locator("+ button").click({ trial: true });
  }
  journey.assertGuards();
});
