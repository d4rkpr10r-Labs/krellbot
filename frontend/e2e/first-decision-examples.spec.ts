/**
 * Rehearse the C-09 study's three tasks as the moderator runs them
 * (docs/n1/studies/comprehension.md, ADR 1110; docs/design-system.md,
 * KRELL-SIGNAL-20261010).
 *
 * Each task gets its own new, empty, keyless home at 390 × 844. It starts in
 * the first-run wizard with Let’s go and Skip setup, opens the task's page
 * with its example closed, presses what the task card says and reads every
 * answer off the screen, then checks it against the kit's answer key. The
 * stop example sends no command. Each waiting example sends only its four
 * replays, to the local workstation through the session's own checks; the
 * harness refuses anything off loopback. Every wait is an auto-waiting
 * assertion or the response a click caused; nothing sleeps on time.
 */
import type { Locator, Page } from "@playwright/test";
import { test, expect, type JourneyScope } from "./journey-harness/journey-harness";
import { clickNav } from "../journeys/helpers/journey-steps";

test.use({ wizardColdOpen: "fresh" });

const PHONE = { width: 390, height: 844 } as const;
const REPLAY = "/api/v1/prediction-replay";

/*
 * The kit's answer key, as the moderator reads it. The key gives prices to the cent ("about",
 * "near"); tests/test_comprehension_study.py pins those cents to the saved examples.
 */
const SPOT = {
  title: "What happens when ETH opens below a stop?",
  original: "2 × ATR: the ratcheted stop sold on bar 10, the static stop on bar 11.",
  widest: "7 × ATR: both stops sold on bar 11.",
  bars: "Bar 10 opened at 3061.52 USD and fell to 3009.57 USD.",
  ratcheted: { name: "Ratcheted v1 · raise on continuing entries", stop: "3403.11", bar: 10, sold: "3059.99" },
  fixed: { name: "Static v1 · keep the entry stop", stop: "2963.89", bar: 11, sold: "2652.40" },
} as const;
const VENUES = [
  { venue: "kalshi", label: "Kalshi", unit: "USD", cash: "97.4125", fees: "0.0875" },
  { venue: "polymarket", label: "Polymarket", unit: "pUSD", cash: "97.4375", fees: "0.0625" },
] as const;

/** A positive decimal rounded half up to the cent on its digits, as the key rounds: "2963.885" → "2963.89". */
function cents(text: string): string {
  const [whole, fraction = ""] = text.replace(/,/g, "").split(".");
  const tenths = (BigInt(whole + (fraction + "000").slice(0, 3)) + 5n) / 10n;
  const digits = tenths.toString().padStart(3, "0");
  return `${digits.slice(0, -2)}.${digits.slice(-2)}`;
}

/** A new home: Let’s go, then Skip setup, as the kit says. Workspace opens with no tour. */
async function studyHome(journey: JourneyScope): Promise<Page> {
  const { page, workstation } = journey;
  await page.setViewportSize(PHONE);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(workstation.baseURL);
  const wizard = page.getByTestId("first-run-wizard");
  await expect(wizard).toHaveAttribute("data-wizard-step", "welcome");
  await wizard.getByRole("button", { name: "Let’s go", exact: true }).click();
  await wizard.getByRole("button", { name: "Skip setup", exact: true }).click();
  await expect(wizard).toHaveCount(0);
  await journey.waitForSessionReady(page);
  await expect(page.getByTestId("workspace-setup-tour")).toHaveCount(0);
  return page;
}

/** One rule's card: the stop it started bar 10 with, and the bar and price it sold at. */
async function outcome(example: Locator, name: string) {
  const text = await example.getByRole("heading", { name, exact: true }).locator("xpath=..").innerText();
  const stop = /Stop at the open of bar 10: ([\d,.]+) USD/.exec(text);
  const sale = /Stop sold on bar (\d+) at ([\d,.]+) USD/.exec(text);
  expect(stop && sale, text).toBeTruthy();
  return { text, stop: cents(stop![1]), bar: Number(sale![1]), sold: cents(sale![2]) };
}

test("spot task: the stop example gives the key's sales and reasons, and reset brings back the same screen", async ({ journey }) => {
  const page = await studyHome(journey);
  await clickNav(page, "Workspace");
  const toggle = page.getByTestId("app-home-stop-example");
  await expect(toggle).toHaveText("Try a stop example");
  await toggle.click();
  const example = page.getByRole("region", { name: SPOT.title });
  const status = example.getByRole("status");
  await expect(status).toHaveText(SPOT.original);

  // 1. What happened: at the original distance each rule sold on its bar, at about the key's price.
  const ratcheted = await outcome(example, SPOT.ratcheted.name);
  const fixed = await outcome(example, SPOT.fixed.name);
  expect(ratcheted).toMatchObject({ bar: SPOT.ratcheted.bar, sold: SPOT.ratcheted.sold });
  expect(fixed).toMatchObject({ bar: SPOT.fixed.bar, sold: SPOT.fixed.sold });

  // 2. Why: bar 10 opened below the ratcheted stop; the static stop held above bar 10's low
  // and sold at bar 11's lower open. Both sold at an open less slippage, not at the stop.
  await expect(example).toContainText(SPOT.bars);
  expect(ratcheted.stop).toBe(SPOT.ratcheted.stop);
  expect(ratcheted.text).toContain("Bar 10 opened below the stop, so the stop sold at that open, less slippage.");
  expect(fixed.stop).toBe(SPOT.fixed.stop);
  expect(fixed.text).toContain("The low of bar 10 stayed above the stop.");
  expect(fixed.text).toContain("Bar 11 opened at 2653.73 USD, below the stop, so the stop sold at that open, less slippage");

  // 3. Again: at 7 × ATR both sold on bar 11; reset shows the original screen word for word.
  const original = await example.textContent();
  const distance = example.getByLabel("Stop distance");
  await distance.selectOption({ label: "7 × ATR" });
  await expect(status).toHaveText(SPOT.widest);
  expect(await outcome(example, SPOT.ratcheted.name)).toMatchObject({ bar: 11 });
  expect(await outcome(example, SPOT.fixed.name)).toMatchObject({ bar: 11 });
  await example.getByRole("button", { name: "Reset stop distance", exact: true }).click();
  await expect(distance).toHaveValue("2");
  await expect(example).toHaveText(original ?? "");

  // The example reads saved simulations only.
  expect(journey.guards.commands.records).toEqual([]);
});

/** What the guide sent: the bundled recording, cut to its first two or three checks. */
type Sent = { recording: { provider: string; source: string; observations: { book: { observed_at_ms: number } }[] } };
/** The fields of the workstation's replay answer this rehearsal reads. */
type Answer = {
  events: unknown[];
  account: { orders: { book_observed_ms: number; created_ms: number }[]; positions: unknown[] };
};
type Replay = { sent: Sent; body: Answer };

/** Press one replay step and return what the guide sent and what the workstation answered. */
async function replay(page: Page, guide: Locator, name: string): Promise<Replay> {
  const answered = page.waitForResponse(
    (response) => new URL(response.url()).pathname === REPLAY && response.request().method() === "POST",
  );
  await guide.getByRole("button", { name, exact: true }).click();
  const response = await answered;
  expect(response.status()).toBe(200);
  return { sent: JSON.parse(response.request().postData() ?? "{}") as Sent, body: (await response.json()) as Answer };
}

for (const { venue, label, unit, cash, fees } of VENUES) {
  test(`${label} task: the waiting example waits, fills on the later book and repeats after a restart, with four local replays only`, async ({ journey }) => {
    const page = await studyHome(journey);
    await clickNav(page, "Run");
    const runs = page.getByRole("region", { name: "Prediction paper runs" });
    const open = runs.getByRole("button", { name: "Prediction paper runs", exact: true });
    await expect(open).toHaveAttribute("aria-expanded", "false");
    await open.click();
    await expect(runs.getByText("No prediction paper runs yet.", { exact: true })).toBeVisible();
    const guide = runs.locator("details").filter({ has: page.getByText("Why is the paper run waiting?", { exact: true }) });
    const why = guide.getByText("Why is the paper run waiting?", { exact: true });
    await why.click();
    await expect(guide).toHaveJSProperty("open", true);
    const venueSelect = guide.getByLabel("Example venue");
    await venueSelect.selectOption({ label });
    await expect(guide).toContainText(`Start with 100 ${unit}.`);
    await expect(guide).toContainText("asks for 5 contracts at 0.50 each");
    const status = guide.getByRole("status");

    async function bothSteps(): Promise<[Replay, Replay]> {
      const waited = await replay(page, guide, "Replay the repeated book");
      // The guide sends the bundled recording's first two checks, whose books share one timestamp.
      expect(waited.sent.recording).toMatchObject({ provider: venue, source: "Fixture" });
      const [first, second] = waited.sent.recording.observations;
      expect(waited.sent.recording.observations).toHaveLength(2);
      expect(second.book.observed_at_ms).toBe(first.book.observed_at_ms);
      expect(waited.body).toMatchObject({ provider: venue, source: "Fixture", observation_count: 2, pending_at_end: true,
        account: { orders: [], positions: [], cash: "100", fees: "0" } });
      // 1 and 2: the decision waits, nothing is spent, because both books have the same timestamp.
      await expect(status).toContainText("Both books have the same timestamp. The decision is waiting. No cash was spent.");
      await expect(status).toContainText(`Remaining cash 100 ${unit} · Fees 0 ${unit}`);

      const filled = await replay(page, guide, "Replay a later book");
      expect(filled.sent.recording.observations).toHaveLength(3);
      expect(filled.body).toMatchObject({ provider: venue, source: "Fixture", observation_count: 3, pending_at_end: false,
        account: { cash, fees, external_positions: [] } });
      expect(filled.body.events.slice(0, 2)).toEqual(waited.body.events);
      expect(filled.body.events[2]).toMatchObject({ status: "filled", order: { intent: "buy_yes", filled: "5", fee: fees } });
      expect(filled.body.account.orders).toHaveLength(1);
      const [order] = filled.body.account.orders;
      expect(order).toMatchObject({ status: "filled", filled: "5", limit_price: "0.5" });
      // 2: the later book was recorded two seconds after the decision.
      expect(order.book_observed_ms - order.created_ms).toBe(2000);
      expect(filled.body.account.positions).toEqual([expect.objectContaining({ leg: "yes", quantity: "5", status: "open" })]);
      // 1 and 2: five YES filled at the limit, the position is open, cash and fees match the key's row.
      await expect(status).toContainText("5 YES contracts filled on the later book. It still offered enough size at the limit.");
      await expect(status).toContainText("The position is open. Its settlement is unknown.");
      await expect(status).toContainText(`Remaining cash ${cash} ${unit} · Fees ${fees} ${unit}`);
      return [waited, filled];
    }

    const firstPass = await bothSteps();
    const restart = guide.getByRole("button", { name: "Restart the example", exact: true });
    for (const control of [open, why, venueSelect, restart]) {
      expect.soft((await control.boundingBox())?.height ?? 0, "touch target at 390 px").toBeGreaterThanOrEqual(44);
    }
    expect.soft(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
      .toBeLessThanOrEqual(1);

    // 3: the restart sends nothing, and replaying both steps brings back the same answers.
    await restart.click();
    await expect(status).not.toContainText("Remaining cash");
    expect((await bothSteps()).map((step) => step.body)).toEqual(firstPass.map((step) => step.body));

    expect(journey.guards.commands.records.map((record) => {
      const sent = JSON.parse(record.body || "{}") as Partial<Sent>;
      return [record.method, new URL(record.url).pathname, sent.recording?.provider, sent.recording?.observations.length];
    })).toEqual([2, 3, 2, 3].map((count) => ["POST", REPLAY, venue, count]));
  });
}
