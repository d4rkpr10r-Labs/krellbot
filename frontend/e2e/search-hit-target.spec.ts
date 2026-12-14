import { expect, test } from "./journey-harness/journey-harness";

test("Search stays under the pointer when the shell font and status arrive", async ({ journey }) => {
  const { page, workstation } = journey;
  // Exercise the wide Linux fallback while the actual local fonts are still in flight.
  let release!: () => void;
  const waiting = new Promise<void>((resolve) => { release = resolve; });
  for (const resource of ["**/*.ttf", "**/api/v1/operations"]) {
    await page.route(resource, async (route) => {
      await waiting;
      await route.fallback();
    });
  }
  const search = page.getByTestId("kbot-shell-palette-hint");
  const status = page.getByTestId("live-orders-status");
  const header = page.locator(".kbot-shell__brandbar");
  const tabs = page.getByTestId("kbot-nav-primary").locator("button");
  const layout = async (width: number) => {
    await page.setViewportSize({ width, height: 900 });
    const box = (await search.boundingBox())!;
    return {
      x: box.x + box.width / 2,
      y: box.y + box.height / 2,
      height: (await header.boundingBox())!.height,
      clipped: await tabs.evaluateAll((buttons) => buttons.some((b) => b.scrollWidth > b.clientWidth)),
    };
  };

  const initial = new Map<number, Awaited<ReturnType<typeof layout>>>();
  try {
    await page.goto(workstation.baseURL, { waitUntil: "domcontentloaded" });
    await journey.waitForSessionReady(page);
    await expect(status).toHaveText("Live orders unavailable");
    await page.evaluate(() => {
      document.documentElement.style.setProperty("--font-ui", '"Manrope", "DejaVu Sans", sans-serif');
    });
    for (const width of [1260, 1280, 1366, 1536, 1600, 1440]) initial.set(width, await layout(width));
    const { x, y } = initial.get(1440)!;
    await page.mouse.move(x, y);
  } finally {
    release();
  }

  await page.evaluate(() => document.fonts.ready);
  await expect(status).toHaveText("No live venues authorized");
  await page.mouse.down();
  try {
    expect(await search.evaluate((button) => button.matches(":active"))).toBe(true);
    await expect.poll(() => search.evaluate((button) => getComputedStyle(button).transform)).not.toBe("none");
  } finally {
    await page.mouse.move(2, 2);
    await page.mouse.up();
  }
  for (const [width, before] of initial) {
    const after = await layout(width);
    expect([before.clipped, after.clipped], String(width)).toEqual([false, false]);
    expect(Math.max(before.height, after.height), String(width)).toBeLessThanOrEqual(64);
    expect(await search.evaluate((button, { x, y }) => button.contains(document.elementFromPoint(x, y)), before),
      String(width)).toBe(true);
  }
});
