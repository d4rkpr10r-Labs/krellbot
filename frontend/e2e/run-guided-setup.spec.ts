/**
 * M39.12 — Run modes and guided setup.
 *
 * Real guarded workstation for the shell. The strategy list, the chosen
 * strategy's pack, installed packs, the person's limits and Krell's profile
 * are mocked with page.route, so every value on screen is known. Nothing is
 * armed: the Guided review ends at an enabled "Arm on paper" that is not pressed.
 * Contract: KRELL-SIGNAL-20261010.
 */
import type { Page, Route } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

const DRAFTS = [
  {
    schema_version: "1",
    strategy_id: "trend",
    revision_id: "rev-trend",
    parent_revision_id: null,
    state: "validated",
    runnable: true,
    created_at: "2026-11-28T10:00:00Z",
    origin: "workstation",
    id: "trend-follow",
    label: "Trend follow",
    pair: "SUIUSD",
    markets: [{ venue: "kraken", pair: "SUIUSD" }],
    timeframe: "1h",
  },
  {
    schema_version: "1",
    strategy_id: "breakout",
    revision_id: "rev-breakout",
    parent_revision_id: null,
    state: "validated",
    runnable: true,
    created_at: "2026-11-28T09:00:00Z",
    origin: "krell",
    id: "range-breakout",
    label: "Range breakout",
    pair: "BTC-USD",
    markets: [
      { venue: "coinbase", pair: "BTC-USD" },
      { venue: "kraken", pair: "XXBTZUSD" },
    ],
    timeframe: "4h",
  },
];

const POLICY = {
  schema_version: "2",
  allow_paper_arm: true,
  allow_live: false,
  allow_key_export: false,
  agents: {
    allowed_venues: null,
    allowed_pairs: null,
    max_paper_balance: "5000",
    max_risk_cap_pct: "3",
    require_daily_loss_limit: true,
    max_agent_arms: 3,
    krell_allow_pause_resume: true,
    krell_allow_disarm: true,
    mcp_allow_pause_resume: false,
    mcp_allow_disarm: false,
    token_budget_per_conversation: 250000,
    token_budget_per_month: 2500000,
  },
};

type Mock = { profileMode: "standard" | "advanced" | null };

async function mockEngine(page: Page, mock: Mock): Promise<void> {
  const json = (route: Route, body: unknown) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  await page.route(
    (url) => url.pathname.startsWith("/api/v1/strategies/drafts"),
    async (route) => {
      if (route.request().method() !== "GET") {
        return route.fallback();
      }
      const path = new URL(route.request().url()).pathname;
      if (path === "/api/v1/strategies/drafts") {
        return json(route, { schema_version: "1", drafts: DRAFTS });
      }
      const revisionId = decodeURIComponent(path.split("/").pop() ?? "");
      return json(route, {
        schema_version: "1",
        revision_id: revisionId,
        state: "validated",
        pack: { id: revisionId, risk: { max_account_pct: revisionId === "rev-breakout" ? 20 : 25 } },
      });
    },
  );
  await page.route(
    (url) => url.pathname === "/api/v1/packs",
    (route) =>
      json(route, [
        { bucket: "installed", pack_id: "launch-dca", version: "1.2.0", permissions: [], rollback_ref: null },
      ]),
  );
  await page.route(
    (url) => url.pathname === "/api/v1/user-policy",
    (route) =>
      route.request().method() === "GET"
        ? json(route, { ok: true, code: "user_policy_ok", policy: POLICY, digest: "d1" })
        : route.fallback(),
  );
  await page.route(
    (url) => url.pathname === "/api/v1/krell/conversation",
    (route) =>
      route.request().method() === "GET"
        ? json(route, {
            schema_version: "1",
            ok: true,
            effect: "unchanged",
            messages: [],
            profile: { mode: mock.profileMode, answers: {} },
            budget: null,
            connection: null,
            disclosure: null,
          })
        : route.fallback(),
  );
}

function modeButton(page: Page, name: "Guided" | "Advanced") {
  return page.getByTestId("run-mode-switch").getByRole("button", { name, exact: true });
}

async function openRun(page: Page): Promise<void> {
  await clickNav(page, "Run");
  await expect(page.getByRole("heading", { name: "Run", level: 1 })).toBeVisible();
}

test("Run opens Guided for a new person, Advanced still shows the paper status panel, and the choice survives a reload", async ({
  journey,
}) => {
  const { page } = journey;
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockEngine(page, { profileMode: null });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);

  await openRun(page);
  await expect(page.getByTestId("run-guided")).toBeVisible();
  await expect(modeButton(page, "Guided")).toHaveAttribute("aria-pressed", "true");
  await expect(modeButton(page, "Advanced")).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("paper-status-panel")).toHaveCount(0);

  await modeButton(page, "Advanced").click();
  await expect(page.getByTestId("paper-status-panel")).toBeVisible();
  await expect(page.getByTestId("run-guided")).toHaveCount(0);
  await expect(modeButton(page, "Advanced")).toHaveAttribute("aria-pressed", "true");

  await page.reload();
  await journey.waitForSessionReady(page);
  await openRun(page);
  await expect(page.getByTestId("paper-status-panel")).toBeVisible();
  await expect(modeButton(page, "Advanced")).toHaveAttribute("aria-pressed", "true");

  await modeButton(page, "Guided").click();
  await expect(page.getByTestId("run-guided")).toBeVisible();
  await page.reload();
  await journey.waitForSessionReady(page);
  await openRun(page);
  await expect(page.getByTestId("run-guided")).toBeVisible();
  await expect(modeButton(page, "Guided")).toHaveAttribute("aria-pressed", "true");
});

test("Krell's advanced profile opens Run in Advanced without storing a choice", async ({ journey }) => {
  const { page } = journey;
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockEngine(page, { profileMode: "advanced" });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);

  await openRun(page);
  await expect(page.getByTestId("paper-status-panel")).toBeVisible();
  await expect(modeButton(page, "Advanced")).toHaveAttribute("aria-pressed", "true");
  expect(await page.evaluate(() => window.localStorage.getItem("krellbot.run.mode.v1"))).toBeNull();
});

test("Guided walks strategy, market, limits and review one step at a time, Back keeps the choices, and the limits name Settings", async ({
  journey,
}) => {
  const { page } = journey;
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockEngine(page, { profileMode: null });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await openRun(page);

  const guided = page.getByTestId("run-guided");
  const progress = page.getByTestId("run-guided-progress");
  const next = page.getByTestId("run-guided-next");
  const back = page.getByTestId("run-guided-back");

  // Step 1: strategy.
  await expect(progress).toHaveText("Step 1 of 4");
  await expect(page.getByTestId("run-guided-title")).toHaveText("Pick a strategy");
  await expect(page.getByTestId("run-guided-strategy-rev-trend")).toContainText("Kraken · SUI/USD · 1h");
  await expect(page.getByTestId("run-guided-installed")).toContainText("launch-dca");
  await expect(next).toBeDisabled();
  await page.getByTestId("run-guided-strategy-rev-breakout").getByRole("radio").check();
  await next.click();

  // Step 2: market and timeframe.
  await expect(guided).toHaveAttribute("data-guided-step", "market");
  await expect(progress).toHaveText("Step 2 of 4");
  await expect(page.getByTestId("run-guided-strategy-rev-trend")).toHaveCount(0);
  await expect(page.getByTestId("run-guided-explain")).toContainText("coin pair");
  await expect(page.getByTestId("run-guided-explain")).not.toContainText("live");
  await expect(page.getByTestId("run-guided-timeframe")).toContainText("one price bar every 4 hours");
  await page.getByTestId("run-guided-market-kraken-XXBTZUSD").getByRole("radio").check();
  await expect(page.getByTestId("run-guided-market-availability")).toHaveText(
    "Scheduled public prices are available for this market.",
  );
  await next.click();

  // Step 3: balance and limits, with the bounds from Settings → Agents & limits.
  await expect(guided).toHaveAttribute("data-guided-step", "limits");
  await expect(progress).toHaveText("Step 3 of 4");
  await expect(page.getByTestId("run-guided-balance")).toHaveValue("1000");
  await page.getByTestId("run-guided-balance").fill("2000");
  await page.getByTestId("run-guided-loss-limit").fill("10");
  await expect(page.getByTestId("run-guided-risk-cap")).toContainText(
    "at most 20% of the balance into each buy, about 400 at the start",
  );
  await expect(page.getByTestId("run-guided-loss-limit-explain")).toContainText(
    "10% of 2,000 stops new buys for the day after a 200 loss",
  );
  const policy = page.getByTestId("run-guided-policy");
  await expect(policy).toContainText("at most 5,000");
  await expect(policy).toContainText("3% per buy");
  await expect(policy).toContainText("must set a daily loss limit");
  await expect(policy).toContainText("Settings → Agents & limits");
  await next.click();

  // Step 4: review, labelled paper and simulated, with arming left for later.
  await expect(guided).toHaveAttribute("data-guided-step", "review");
  await expect(progress).toHaveText("Step 4 of 4");
  const review = page.getByTestId("run-guided-review");
  await expect(review).toContainText("Range breakout");
  await expect(review).toContainText("kraken XXBTZUSD");
  await expect(page.getByTestId("run-guided-review-balance")).toContainText("2,000");
  await expect(page.getByTestId("run-guided-review-balance")).toContainText("Paper · simulated");
  await expect(page.getByTestId("run-guided-review-risk")).toContainText("At most 20%, about 400 at the start");
  await expect(page.getByTestId("run-guided-review-loss-limit")).toContainText("10%");
  await expect(page.getByTestId("run-guided-arm")).toBeEnabled();
  await expect(next).toHaveCount(0);

  // Back keeps every choice.
  await back.click();
  await expect(page.getByTestId("run-guided-balance")).toHaveValue("2000");
  await expect(page.getByTestId("run-guided-loss-limit")).toHaveValue("10");
  await back.click();
  await expect(page.getByTestId("run-guided-market-kraken-XXBTZUSD").getByRole("radio")).toBeChecked();
  await back.click();
  await expect(page.getByTestId("run-guided-strategy-rev-breakout").getByRole("radio")).toBeChecked();
  await expect(back).toBeDisabled();

  // The limits link opens Settings → Agents & limits.
  await next.click();
  await next.click();
  await policy.getByRole("button", { name: "Settings → Agents & limits" }).click();
  await expect(page.getByTestId("settings-section-agents")).toBeVisible();
});

test("Guided reads only existing routes: a fresh home shows the empty strategy step with no failed request", async ({
  journey,
}) => {
  const { page } = journey;
  const failed: string[] = [];
  const consoleErrors: string[] = [];
  page.on("response", (response) => {
    if (response.status() >= 400) {
      failed.push(`${response.status()} ${response.url()}`);
    }
  });
  page.on("console", (message) => {
    if (message.type() === "error") {
      consoleErrors.push(message.text());
    }
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await openRun(page);

  await expect(page.getByTestId("run-guided-strategies-empty")).toBeVisible();
  await expect(page.getByTestId("run-guided-strategies-empty").getByRole("button", { name: "Open Strategies" })).toBeVisible();
  await expect(page.getByTestId("run-guided-next")).toBeDisabled();
  expect(failed).toEqual([]);
  expect(consoleErrors).toEqual([]);

  // A fresh install can still find the built-in rehearsal, which lives in Advanced.
  await page.getByTestId("run-guided-rehearsal").getByRole("button", { name: "Show it in Advanced" }).click();
  await expect(page.getByTestId("paper-rehearsal-disclosure")).toBeVisible();
});

test("Guided fits a 390px phone with no sideways scroll and full-size controls", async ({ journey }) => {
  const { page } = journey;
  await page.setViewportSize({ width: 390, height: 844 });
  await mockEngine(page, { profileMode: null });
  await page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(page);
  await openRun(page);
  await expect(page.getByTestId("run-guided-strategy-rev-trend")).toBeVisible();

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
  for (const control of [
    modeButton(page, "Guided"),
    modeButton(page, "Advanced"),
    page.getByTestId("run-guided-next"),
    page.getByTestId("run-guided-strategy-rev-trend"),
  ]) {
    const box = await control.boundingBox();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
  }
});
