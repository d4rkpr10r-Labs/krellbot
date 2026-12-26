import { expect, test } from "@playwright/test";
import { fileURLToPath } from "node:url";

test("only the body portal reserves desktop space for the setup tour", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.setContent('<div class="kbot-shell"><main class="kbot-shell__main"></main></div>');
  await page.addStyleTag({
    path: fileURLToPath(new URL("../src/features/onboarding/WorkspaceSetupTour.signal.css", import.meta.url)),
  });
  const main = page.locator("main");
  const reserved = () =>
    main.evaluate(node => getComputedStyle(node).getPropertyValue("--tour-space").trim());

  expect(await reserved()).toBe("");
  // A change inside a view must not be mistaken for opening the portal.
  await main.evaluate(node => {
    const tour = document.createElement("div");
    tour.className = "kbot-setup-tour";
    node.append(tour);
  });
  expect(await reserved()).toBe("");

  await page.locator(".kbot-setup-tour").evaluate(node => document.body.append(node));
  expect(await reserved()).toBe("384px");
  const shell = page.locator(".kbot-shell");
  await shell.evaluate(node => node.classList.add("kbot-shell--krell-docked"));
  expect(await reserved()).toBe("");
  await shell.evaluate(node => node.classList.remove("kbot-shell--krell-docked"));
  expect(await reserved()).toBe("384px");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await reserved()).toBe("");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.locator(".kbot-setup-tour").evaluate(node => node.remove());
  expect(await reserved()).toBe("");
});
