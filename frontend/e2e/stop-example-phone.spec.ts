/**
 * Workspace's ETH stop example at phone width (docs/offline-examples.md,
 * docs/design-system.md, KRELL-SIGNAL-20261010; ADR 1107).
 *
 * At 390×844 the closed home keeps its primary action in the first
 * viewport. Opening the example loads its saved simulations without an
 * API call, moves focus to its heading and keeps every control at least
 * 44px tall with no sideways scroll. While open, the link reads "Close
 * stop example". Reset leaves focus on the distance, and closing from the
 * link returns focus to it. Every wait is an auto-waiting assertion; no
 * step sleeps on time.
 */
import { test, expect } from "./journey-harness/journey-harness";

const PHONE = { width: 390, height: 844 } as const;
const TITLE = "What happens when ETH opens below a stop?";

test("at phone width the ETH stop example opens, resets and closes from stored answers alone", async ({ journey }) => {
  const { page, workstation } = journey;
  await page.setViewportSize(PHONE);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(workstation.baseURL);
  await journey.waitForSessionReady(page);
  await expect(page.getByTestId("app-home-cta-paper")).toBeInViewport({ ratio: 1 });

  // Background reads may poll; the example must add no simulation and no write.
  const calls: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/") && (request.method() !== "GET" || /stop-variant|replay-compare/.test(path))) {
      calls.push(`${request.method()} ${path}`);
    }
  });

  const toggle = page.getByTestId("app-home-stop-example");
  await expect(toggle).toHaveText("Try a stop example");
  await toggle.click();
  // The label says the state, once: no aria-expanded repeats it.
  await expect(toggle).toHaveText("Close stop example");
  await expect(toggle).not.toHaveAttribute("aria-expanded");
  const example = page.getByRole("region", { name: TITLE });
  await expect(example.getByRole("heading", { name: TITLE })).toBeFocused();
  await expect(example.getByRole("status")).toHaveText(
    "2 × ATR: the ratcheted stop sold on bar 10, the static stop on bar 11.",
  );

  const distance = example.getByLabel("Stop distance");
  await distance.selectOption("7");
  await expect(example.getByRole("status")).toHaveText("7 × ATR: both stops sold on bar 11.");
  const reset = example.getByRole("button", { name: "Reset stop distance" });
  for (const control of [distance, reset, toggle]) {
    expect((await control.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
    .toBeLessThanOrEqual(1);

  await reset.click();
  await expect(distance).toHaveValue("2");
  await expect(distance).toBeFocused();

  await toggle.click();
  await expect(example).toHaveCount(0);
  await expect(toggle).toBeFocused();
  await expect(toggle).toHaveText("Try a stop example");
  expect(calls).toEqual([]);
});
