/**
 * No dead ends in Guided Run and the first win (M46.A8), at 1440×900 and
 * 390×844, against the real guarded workstation.
 *
 * - Guided's market step for a market with no scheduled prices offers
 *   "Load price data". Pressing it posts a `data.fetch_history` job; the
 *   job routes are fakes (the first job fails as an unreachable host does,
 *   the second stores 100 bars), so nothing leaves this computer. The step
 *   says why the first failed in the server's words, offers Try again, and
 *   then says what was stored. The strategy list, its pack and the person's
 *   limits are route fakes too.
 * - After a first paper arm, the first-win note takes no click of its own:
 *   the browser's hit test at a point on the note lands on the page under
 *   it, and only "Got it" is hit.
 * Contract: KRELL-SIGNAL-20261010.
 */
import type { Page, Route } from "@playwright/test";
import { test, expect } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";
import { armPaper } from "../journeys/helpers/paper-steps";

const VIEWPORTS = [
  { name: "1440×900", width: 1440, height: 900 },
  { name: "390×844", width: 390, height: 844 },
] as const;

const DRAFTS = [
  {
    schema_version: "1",
    strategy_id: "sol",
    revision_id: "rev-sol",
    parent_revision_id: null,
    state: "validated",
    runnable: true,
    created_at: "2026-12-01T10:00:00Z",
    origin: "workstation",
    id: "sol-trend",
    label: "SOL trend",
    pair: "SOLUSD",
    markets: [{ venue: "kraken", pair: "SOLUSD" }],
    timeframe: "1h",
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

async function mockStrategies(page: Page): Promise<void> {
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
      return json(route, {
        schema_version: "1",
        revision_id: "rev-sol",
        state: "validated",
        pack: { id: "rev-sol", risk: { max_account_pct: 25 } },
      });
    },
  );
  await page.route(
    (url) => url.pathname === "/api/v1/user-policy",
    (route) =>
      route.request().method() === "GET"
        ? json(route, { ok: true, code: "user_policy_ok", policy: POLICY, digest: "d1" })
        : route.fallback(),
  );
}

type JobFake = { posts: Array<Record<string, unknown>> };

/** `POST /api/v1/data/jobs` and its job reads: the first job fails, the next one stores 100 bars. */
async function fakePriceDataJobs(page: Page): Promise<JobFake> {
  const fake: JobFake = { posts: [] };
  const json = (route: Route, body: unknown) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  await page.route(
    (url) => url.pathname === "/api/v1/data/jobs",
    async (route) => {
      if (route.request().method() !== "POST") {
        return route.fallback();
      }
      fake.posts.push(route.request().postDataJSON() as Record<string, unknown>);
      return json(route, { schema_version: "1", id: `job-price-${fake.posts.length}`, kind: "data.fetch_history", state: "queued" });
    },
  );
  await page.route(
    (url) => url.pathname.startsWith("/api/v1/jobs/job-price-"),
    async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path === "/api/v1/jobs/job-price-1") {
        return json(route, {
          schema_version: "1",
          id: "job-price-1",
          kind: "data.fetch_history",
          state: "failed",
          error: { code: "history_host_unreachable", message: "api.kraken.com could not be reached. Nothing was stored." },
        });
      }
      if (path === "/api/v1/jobs/job-price-2") {
        return json(route, { schema_version: "1", id: "job-price-2", kind: "data.fetch_history", state: "succeeded" });
      }
      if (path === "/api/v1/jobs/job-price-2/dataset") {
        return json(route, {
          dataset_id: "kraken-solusd-1h",
          dataset_csv: "datasets/kraken-solusd-1h.csv",
          host: "api.kraken.com",
          rows: 100,
        });
      }
      return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
    },
  );
  return fake;
}

async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

for (const viewport of VIEWPORTS) {
  test(`Guided's market step offers Load price data, says why it failed, then what it stored at ${viewport.name}`, async ({
    journey,
  }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await mockStrategies(page);
    const jobs = await fakePriceDataJobs(page);
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await clickNav(page, "Run");
    await expect(page.getByTestId("run-guided")).toBeVisible();

    await page.getByTestId("run-guided-strategy-rev-sol").getByRole("radio").check();
    await page.getByTestId("run-guided-next").click();
    await expect(page.getByTestId("run-guided")).toHaveAttribute("data-guided-step", "market");

    const note = page.getByTestId("run-guided-market-availability");
    await expect(note).toHaveAttribute("data-price-data", "idle");
    await expect(note).not.toContainText("has not been verified");
    await expect(page.getByTestId("run-guided-price-data-line")).toContainText("Load price data asks api.kraken.com");
    const load = page.getByTestId("run-guided-load-price-data");
    await expect(load).toHaveText("Load price data");
    await expectNoSidewaysScroll(page);

    await load.click();
    await expect(note).toHaveAttribute("data-price-data", "failed");
    await expect(page.getByTestId("run-guided-price-data-line")).toHaveText(
      "api.kraken.com could not be reached. Nothing was stored. Try again, or pick another market.",
    );
    await expect(page.getByTestId("run-guided-load-price-data")).toHaveText("Try again");
    await expect(page.getByTestId("run-guided-next")).toBeEnabled();
    await expectNoSidewaysScroll(page);

    // One job for this market's last 100 closed hourly bars: the window
    // starts on an hour, 100 hours before the last hour that closed.
    expect(jobs.posts).toHaveLength(1);
    const [first] = jobs.posts;
    expect(first).toMatchObject({ kind: "data.fetch_history", venue: "kraken", pair: "SOLUSD", timeframe: "1h" });
    const hour = 3_600_000;
    expect(Number(first.from_ms) % hour).toBe(0);
    expect(Math.floor(Number(first.to_ms) / hour) * hour - Number(first.from_ms)).toBe(100 * hour);

    await page.getByTestId("run-guided-load-price-data").click();
    await expect(note).toHaveAttribute("data-price-data", "stored");
    await expect(page.getByTestId("run-guided-price-data-line")).toHaveText(
      "Price data loaded: 100 closed price bars from api.kraken.com, saved on this computer. " +
        "The paper run asks the same place for this market's prices at each check.",
    );
    await expect(page.getByTestId("run-guided-load-price-data")).toHaveCount(0);
    expect(jobs.posts).toHaveLength(2);
    await expectNoSidewaysScroll(page);
  });

  test(`the first-win note lets clicks through to Run at ${viewport.name}`, async ({ journey }) => {
    const page = journey.page;
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    await armPaper(page, "1000");
    await clickNav(page, "Workstation");

    const note = page.getByTestId("first-win-celebrate");
    await expect(note).toBeVisible({ timeout: 20_000 });
    // Wait out the entry animation so the note is where it is painted.
    await page.waitForTimeout(400);
    const box = await note.boundingBox();
    expect(box).not.toBeNull();
    const gotIt = await page.getByTestId("first-win-celebrate-dismiss").boundingBox();
    expect(gotIt).not.toBeNull();

    const hits = await page.evaluate(
      ({ note: n, gotIt: g }) => {
        const root = document.querySelector('[data-testid="first-win-celebrate"]');
        const inNote = (x: number, y: number): boolean => {
          const hit = document.elementFromPoint(x, y);
          return hit !== null && root !== null && root.contains(hit);
        };
        const button = document.elementFromPoint(g.x + g.width / 2, g.y + g.height / 2);
        return {
          topEdge: inNote(n.x + n.width / 2, n.y + 1),
          middle: inNote(n.x + n.width / 2, n.y + n.height / 3),
          title: inNote(n.x + n.width - 12, n.y + n.height / 2),
          gotIt: button?.getAttribute("data-testid") ?? null,
        };
      },
      { note: box!, gotIt: gotIt! },
    );
    expect(hits).toEqual({ topEdge: false, middle: false, title: false, gotIt: "first-win-celebrate-dismiss" });

    await page.getByTestId("first-win-celebrate-dismiss").click();
    await expect(note).toHaveCount(0);
    await expectNoSidewaysScroll(page);
  });
}
