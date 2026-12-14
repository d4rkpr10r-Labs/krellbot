import { expect, test } from "@playwright/test";
import { fileURLToPath } from "node:url";

test.beforeEach(async ({ page }) => {
  await page.setContent(`<html data-theme="signal-night"><body>
    <div class="kbot-shell"><div class="kbot-research">
      <button class="kbot-research__trace-button" aria-pressed="false" style="height:24px">1703600000000</button>
      <button>Show fill markers</button>
    </div></div>
  </body></html>`);
  for (const file of ["styles/tokens", "styles/signal-night", "styles/shell", "features/research/ResearchView.signal"]) {
    await page.addStyleTag({ path: fileURLToPath(new URL(`../src/${file}.css`, import.meta.url)) });
  }
});

test("hover animates the visible edge of a trace row and leaves button timing intact", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  const row = page.getByRole("button", { name: "1703600000000" });
  const control = page.getByRole("button", { name: "Show fill markers" });
  const timing = await control.evaluate(node => getComputedStyle(node).transitionDuration);
  await expect(row).toHaveCSS("transition-duration", timing);
  await expect(row).toHaveCSS("border-left-width", "2px");
  await page.keyboard.press("Tab");
  await expect(row).toBeFocused();
  await expect(row).toHaveCSS("outline-style", "solid");
  await row.evaluate(node => {
    node.addEventListener("transitionrun", event => {
      node.dataset.started = (node.dataset.started ?? "") + " " + (event as TransitionEvent).propertyName;
    });
  });
  await row.hover();
  const starts = await row.evaluate(async node => {
    await Promise.all(node.getAnimations().map(animation => animation.finished));
    return node.dataset.started?.trim().split(/\s+/).sort();
  });
  expect(starts).toEqual(["background-color", "border-left-color"]);
  await page.mouse.down();
  await expect(row).toHaveCSS("transition-duration", "0.1s");
  await expect(row).toHaveCSS("transform", "matrix(0.97, 0, 0, 0.97, 0, 0)");
  await page.mouse.up();
});

test("reduced motion keeps trace press feedback without a transition or scale", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const row = page.getByRole("button", { name: "1703600000000" });
  await row.hover();
  await page.mouse.down();
  await expect(row).toHaveCSS("transition-duration", "0s");
  await expect(row).toHaveCSS("transform", "none");
  await expect(row).toHaveCSS("filter", "brightness(0.92)");
  await page.mouse.up();
});
