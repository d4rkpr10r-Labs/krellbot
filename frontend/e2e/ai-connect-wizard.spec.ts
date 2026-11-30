/**
 * M39.11 — the connect wizard, end to end. Contract: KRELL-SIGNAL-20261010.
 *
 * Real guarded workstation and the real AI routes. Krell's brain is the
 * loopback scripted model (journey-harness/scripted-model.ts), so the
 * provider list, the brain guide, the model list, the connection check and
 * Finish are the engine's own, and nothing leaves this computer. A keyless
 * custom endpoint is the only add the spawned engine can store (its keychain
 * refuses the tests-only backend, see journeys/helpers/scripted-model-steps.ts),
 * so the API-key path mocks the add with page.route and pins where the key
 * goes.
 */
import type { Locator, Page, Route } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { startScriptedModel } from "./journey-harness/scripted-model";
import { clickNav } from "../journeys/helpers/journey-steps";

const BRAIN_COPY = "Your AI is Krell's brain. It's optional, but it unlocks Krell and Krellbot's AI features.";
const CUSTOM_OPENAI = "Custom OpenAI-compatible endpoint";
const KEY = "sk-e2e-wizard-NOT-A-REAL-KEY-4242";
const MIN_TOUCH_TARGET_PX = 44;

type Guide = {
  criteria: Array<{ label: string }>;
  tiers: Array<{ id: string; label: string; reason: string; providers: string[] }>;
  providers: Record<string, { one_liner: string }>;
  variants: Array<{ id: string; label: string; strengths: string; tradeoffs: string; speed: string; cost: string }>;
};

type Connections = { connections: Array<{ id: string; model: string; active: boolean }>; active: string | null };

test.beforeEach(async ({ journey }) => {
  await journey.page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(journey.page);
});

async function engineGet<T>(page: Page, path: string): Promise<T> {
  return page.evaluate(async (url) => {
    const response = await fetch(url, { credentials: "include" });
    return (await response.json()) as T;
  }, path);
}

async function readGuide(page: Page): Promise<Guide> {
  return (await engineGet<{ guide: Guide }>(page, "/api/v1/ai/brain-guide")).guide;
}

async function connectionCount(page: Page): Promise<number> {
  return (await engineGet<Connections>(page, "/api/v1/ai/connections")).connections.length;
}

/** No sideways scroll; on a phone, every wizard control is a 44px target. */
async function expectFits(page: Page, wizard: Locator, phone: boolean): Promise<void> {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, "the page does not scroll sideways").toBeLessThanOrEqual(1);
  if (!phone) return;
  const small = await wizard.evaluate((root, min) =>
    Array.from(root.querySelectorAll<HTMLElement>("button, input:not([type='radio']), a, label.kbot-ai-connect__choice"))
      .filter((el) => el.checkVisibility())
      .map((el) => ({ what: (el.textContent || el.getAttribute("aria-label") || el.id).trim().slice(0, 40), h: el.getBoundingClientRect().height }))
      .filter((el) => el.h < min - 0.5),
  MIN_TOUCH_TARGET_PX);
  expect(small, "every wizard control is at least 44px tall").toEqual([]);
}

/** The view's filled primary buttons: the Krell welcome's go button and every `--primary` button. */
function primaries(view: Locator): Locator {
  return view.locator('button.kbot-krell__go, button[class*="--primary"]');
}

/** Past the wizard's first screen the welcome steps aside, leaving one primary button. */
async function expectWelcomeAside(view: Locator): Promise<void> {
  await expect(view.getByTestId("krell-welcome")).toHaveCount(0);
  await expect(primaries(view)).toHaveCount(1);
}

async function press(page: Page, key: string, expected: Locator): Promise<void> {
  await page.keyboard.press(key);
  await expect(expected).toBeFocused();
}

test("connects a custom endpoint through the four screens with the keyboard alone at phone width", async ({ journey }) => {
  const page = journey.page;
  await page.setViewportSize({ width: 390, height: 844 });
  const model = await startScriptedModel([]);
  try {
    const guide = await readGuide(page);
    await clickNav(page, "Krell");
    const wizard = page.getByTestId("krell-view").getByTestId("ai-connect-wizard");
    const title = wizard.getByTestId("ai-connect-title");
    const progress = wizard.getByTestId("ai-connect-progress");

    // 1. Give Krell a brain.
    await expect(progress).toHaveText("Step 1 of 4");
    await expect(title).toHaveText("Give Krell a brain");
    await expect(wizard.getByText(BRAIN_COPY, { exact: true })).toBeVisible();
    for (const criterion of guide.criteria) await expect(wizard).toContainText(criterion.label);
    await expect(title).not.toBeFocused();
    // The welcome above holds the tab's one Skip and its one primary button.
    const view = page.getByTestId("krell-view");
    await expect(view.getByRole("button", { name: "Skip", exact: true })).toHaveCount(1);
    await expect(view.getByTestId("krell-welcome").getByRole("button", { name: "Skip", exact: true })).toBeVisible();
    await expect(wizard.getByRole("button", { name: "Skip", exact: true })).toHaveCount(0);
    await expect(wizard.getByTestId("ai-connect-next")).not.toHaveClass(/--primary/);
    await expect(primaries(view)).toHaveCount(1);
    await expectFits(page, wizard, true);
    await wizard.getByRole("button", { name: "Next", exact: true }).focus();
    await press(page, "Enter", title);

    // 2. Provider and key: the guide's tiers, in its order, with its words.
    await expect(progress).toHaveText("Step 2 of 4");
    await expectWelcomeAside(view);
    await expect(title).toHaveText("Choose your AI");
    const tiers = wizard.locator('[data-testid^="ai-connect-tier-"]');
    await expect(tiers).toHaveCount(guide.tiers.length);
    for (const [index, tier] of guide.tiers.entries()) {
      const group = tiers.nth(index);
      await expect(group).toHaveAttribute("data-testid", `ai-connect-tier-${tier.id}`);
      await expect(group).toContainText(tier.label);
      await expect(group).toContainText(tier.reason);
      await expect(group.getByRole("radio")).toHaveCount(tier.providers.length);
      for (const id of tier.providers) await expect(group).toContainText(guide.providers[id]!.one_liner);
    }
    await expectFits(page, wizard, true);
    const firstTier = tiers.first().getByRole("radio").first();
    await press(page, "Tab", firstTier);
    const custom = wizard.getByRole("radio", { name: CUSTOM_OPENAI, exact: true });
    for (let i = 0; i < 20 && !(await custom.isChecked()); i += 1) await page.keyboard.press("ArrowDown");
    await expect(custom).toBeChecked();
    const baseUrl = wizard.getByLabel("Base URL", { exact: true });
    await press(page, "Tab", baseUrl);
    await page.keyboard.type(model.baseUrl);
    await press(page, "Tab", wizard.getByLabel("API key (optional)", { exact: true }));
    await page.keyboard.press("Enter");
    await expect(title).toBeFocused();

    // 3. The model, from the server's own list, recommended first with the guide's notes.
    await expect(progress).toHaveText("Step 3 of 4");
    await expectWelcomeAside(view);
    await expect(title).toHaveText("Choose a model");
    const recommended = wizard.getByTestId("ai-connect-recommended");
    const option = recommended.getByRole("radio", { name: model.modelId, exact: true });
    await expect(option).toBeVisible();
    const balanced = guide.variants.find((v) => v.id === "balanced")!;
    const notes = wizard.getByTestId("ai-connect-variant-balanced");
    for (const text of [balanced.label, balanced.strengths, balanced.tradeoffs, `Speed: ${balanced.speed}`, `Cost: ${balanced.cost}`]) {
      await expect(notes).toContainText(text);
    }
    await expect(wizard.getByLabel("Model ID", { exact: true })).toHaveCount(0);
    await expectFits(page, wizard, true);
    await press(page, "Tab", wizard.getByLabel("Search models", { exact: true }));
    await press(page, "Tab", option);
    await page.keyboard.press("Space");
    await expect(option).toBeChecked();
    await press(page, "Tab", wizard.getByRole("button", { name: "Back", exact: true }));
    const next = wizard.getByRole("button", { name: "Next", exact: true });
    await press(page, "Tab", next);
    await page.keyboard.press("Enter");

    // 4. The engine's connection check, then Finish.
    await expect(progress).toHaveText("Step 4 of 4");
    await expectWelcomeAside(view);
    await expect(title).toHaveText("Test the connection");
    await expect(title).toBeFocused();
    await expect(wizard.getByTestId("ai-capability-tools")).toHaveText("It works. Krell can use this model and its tools.");
    await expect(wizard.getByText("Ready for Krell")).toHaveCount(0);
    await expectFits(page, wizard, true);
    await press(page, "Tab", wizard.getByRole("button", { name: "Back", exact: true }));
    await press(page, "Tab", wizard.getByRole("button", { name: "Finish", exact: true }));
    await page.keyboard.press("Enter");

    await expect(page.getByTestId("krell-view").getByTestId("krell-input")).toBeVisible();
    await expect(page.getByTestId("ai-connect-wizard")).toHaveCount(0);
    // After Finish the welcome is back, above the conversation.
    await expect(view.getByTestId("krell-welcome")).toBeVisible();
    const stored = await engineGet<Connections>(page, "/api/v1/ai/connections");
    expect(stored.connections.map((c) => c.model)).toEqual([model.modelId]);
    expect(stored.active).toBe(stored.connections[0]!.id);
    expect(model.requests().some((r) => r.kind === "models")).toBe(true);
    expect(model.requests().filter((r) => r.kind === "probe")).toHaveLength(1);
    expect(model.requests().some((r) => r.authorization)).toBe(false);
    journey.assertGuards();
  } finally {
    await model.close();
  }
});

test("a failed check, then Back, leaves no connection, and a retry adds only one", async ({ journey }) => {
  const page = journey.page;
  await page.setViewportSize({ width: 1440, height: 900 });
  // The probe goes through an empty script, so the scripted model refuses it: the check fails.
  const model = await startScriptedModel([], { probe: "script" });
  try {
    await clickNav(page, "Krell");
    const wizard = page.getByTestId("ai-connect-wizard");
    await wizard.getByRole("button", { name: "Next", exact: true }).click();
    await wizard.getByRole("radio", { name: CUSTOM_OPENAI, exact: true }).check();
    await wizard.getByLabel("Base URL", { exact: true }).fill(model.baseUrl);
    await wizard.getByRole("button", { name: "Next", exact: true }).click();
    await wizard.getByRole("radio", { name: model.modelId, exact: true }).check();
    await expectFits(page, wizard, false);

    for (let attempt = 1; attempt <= 2; attempt += 1) {
      await wizard.getByRole("button", { name: "Next", exact: true }).click();
      await expect(wizard.getByTestId("ai-capability-failed")).toBeVisible();
      await expect(wizard.getByRole("button", { name: "Finish", exact: true })).toHaveCount(0);
      expect(await connectionCount(page), `attempt ${attempt}: one connection while its check shows`).toBe(1);
      await wizard.getByRole("button", { name: "Back", exact: true }).click();
      await expect(wizard.getByTestId("ai-connect-title")).toHaveText("Choose a model");
      await expect.poll(() => connectionCount(page), { message: `attempt ${attempt}: Back removes it` }).toBe(0);
    }
    // Each attempt reached the model once, with the probe's one tool, and was refused.
    const checks = model.requests().filter((r) => r.path === "/v1/chat/completions");
    expect(checks).toHaveLength(2);
    expect(checks.every((r) => r.error !== null)).toBe(true);

    // Skip from the first screen changes nothing either. With the welcome up, its Skip is the one
    // the tab shows: it turns the welcome off and folds the wizard too.
    await wizard.getByRole("button", { name: "Back", exact: true }).click();
    await wizard.getByRole("button", { name: "Back", exact: true }).click();
    await expect(wizard.getByRole("button", { name: "Skip", exact: true })).toHaveCount(0);
    await page.getByTestId("krell-welcome").getByRole("button", { name: "Skip", exact: true }).click();
    await expect(page.getByTestId("krell-welcome")).toHaveCount(0);
    await expect(page.getByTestId("krell-no-brain")).toBeVisible();
    await expect(page.getByRole("button", { name: "Connect your AI", exact: true })).toBeFocused();
    expect(await connectionCount(page)).toBe(0);
    journey.assertGuards();
  } finally {
    await model.close();
  }
});

test("an API key goes only to the model list and the add, and never into the page or browser storage", async ({ journey }) => {
  const page = journey.page;
  await page.setViewportSize({ width: 1440, height: 900 });
  const keyed: string[] = [];
  let active: string | null = null;
  const created = { id: "c_aaaaaaaaaaaa", preset: "anthropic", label: "Anthropic", format: "anthropic_messages",
    base_url: "https://api.anthropic.com", host: "api.anthropic.com", model: "claude-opus-9", auth: "key",
    capability: "tools", disclosure: "sent to Anthropic (api.anthropic.com)" };
  // Providers and the guide come from the engine; the keyed routes are mocked, since nothing may reach a provider.
  await page.route("**/api/v1/ai/**", async (route: Route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if ((request.postData() ?? "").includes(KEY)) keyed.push(`${request.method()} ${path}`);
    const json = (body: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    if (path === "/api/v1/ai/models") {
      return json({ ok: true, listed: true, models: [
        { id: "claude-haiku-9", display_name: "Claude Haiku 9", context_window: 200000 },
        { id: "claude-opus-9", display_name: "Claude Opus 9", context_window: 200000 },
        { id: "claude-sonnet-9", display_name: "Claude Sonnet 9", context_window: 200000 },
      ] });
    }
    if (path === "/api/v1/ai/connections" && request.method() === "POST") {
      return json({ ok: true, connection: { ...created, active: false }, probe: { capability: "tools", message: "" } });
    }
    if (path === `/api/v1/ai/connections/${created.id}/activate`) {
      active = created.id;
      return json({ ok: true, connection: { ...created, active: true } });
    }
    if (path === "/api/v1/ai/connections" && request.method() === "GET") {
      return json({ ok: true, active, connections: active ? [{ ...created, active: true }] : [] });
    }
    return route.continue();
  });
  const leaked = async (): Promise<string[]> => {
    const where: string[] = [];
    if ((await page.content()).includes(KEY)) where.push("page");
    const storage = await page.evaluate(() => JSON.stringify([{ ...window.localStorage }, { ...window.sessionStorage }]));
    if (storage.includes(KEY)) where.push("storage");
    return where;
  };

  await clickNav(page, "Settings");
  await page.getByTestId("settings-nav-ai").click();
  const wizard = page.getByTestId("settings-content").getByTestId("ai-connect-wizard");
  // Settings starts at the provider screen.
  await expect(wizard.getByTestId("ai-connect-progress")).toHaveText("Step 2 of 4");
  await expect(wizard.getByRole("button", { name: "Back", exact: true })).toHaveCount(0);
  await expect(wizard.getByRole("radio", { name: "Anthropic", exact: true })).toBeChecked();
  const key = wizard.getByLabel("API key", { exact: true });
  await expect(key).toHaveAttribute("type", "password");
  await key.fill(KEY);
  await wizard.getByRole("button", { name: "Next", exact: true }).click();

  await expect(wizard.getByTestId("ai-connect-title")).toHaveText("Choose a model");
  expect(keyed).toEqual(["POST /api/v1/ai/models"]);
  expect(await leaked()).toEqual([]);
  await expect(wizard.getByRole("radio")).toHaveCount(3); // the list has loaded
  const order = await wizard.getByRole("radio").evaluateAll((radios) => radios.map((r) => (r as HTMLInputElement).value));
  expect(order, "recommended first: flagship, then balanced, then the rest").toEqual(["claude-opus-9", "claude-sonnet-9", "claude-haiku-9"]);
  await wizard.getByLabel("Search models", { exact: true }).fill("opus");
  await expect(wizard.getByRole("radio")).toHaveCount(1);
  await wizard.getByRole("radio", { name: "Claude Opus 9", exact: true }).check();
  await wizard.getByRole("button", { name: "Next", exact: true }).click();

  await expect(wizard.getByTestId("ai-capability-tools")).toBeVisible();
  await wizard.getByRole("button", { name: "Finish", exact: true }).click();
  await expect(page.getByTestId("settings-content").getByTestId("ai-active-badge")).toBeVisible();
  expect(keyed).toEqual(["POST /api/v1/ai/models", "POST /api/v1/ai/connections"]);
  expect(await leaked()).toEqual([]);
  journey.assertGuards();
});

test("screen changes fade like the rest of the shell, and not at all under reduced motion", async ({ journey }) => {
  const page = journey.page;
  await page.setViewportSize({ width: 1440, height: 900 });
  await clickNav(page, "Krell");
  const body = page.getByTestId("ai-connect-wizard").locator(".kbot-ai-connect__body");
  expect(await body.evaluate((el) => getComputedStyle(el).animationName)).toBe("kbot-ai-connect-step");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.getByTestId("ai-connect-wizard").getByRole("button", { name: "Next", exact: true }).click();
  expect(await body.evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
  journey.assertGuards();
});
