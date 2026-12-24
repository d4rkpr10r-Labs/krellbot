/**
 * J12 (M43.12) A Kalshi paper run from discovery to a finalized settlement,
 * against the real guarded workstation and prediction engine.
 *
 * The workstation runs with the prediction fixture
 * (tests/fakes/prediction_workstation.py): one Kalshi market,
 * KXTEST-26DEC-T42, whose fixed book offers YES at 0.50 and NO at 0.60, 20
 * contracts each. Strategy packs come from the committed
 * tests/fixtures/predictions/probability-edge-v2.json with the journey's own
 * estimate and caps (helpers/prediction-fixtures.ts).
 *
 * J12.1 is all workstation: the person finds the market in Markets, reads
 * its rules, times and quotes, and imports two strategy packs. The one whose
 * estimate leaves no edge after fees checks the market and trades nothing,
 * with the reason. The other fills its per-order cap from the book with an
 * estimated fee. The fixture then finalizes the market with a YES result: the
 * filled run gets one payout from that result, a second check pays nothing
 * more, and the first run is refused because the market is no longer open.
 * After a reload, Run shows the same receipts.
 *
 * J12.2 needs market states the workstation fixture cannot serve. Three
 * ticks go through the same engine call as "Check market now", in the same
 * home and under the socket guard, with a scripted fixture market
 * (helpers/prediction_fixture_tick.py): a book that shows less depth after
 * the order intent (a partial fill), a closed market without a result, and a
 * YES result Kalshi has not finalized. The workstation shows each, and the
 * partial fill's decision names the strategy revision the run exports. The
 * workstation's own fixture then finalizes the market and it pays once.
 *
 * Every amount is checked against the receipts on screen: cash moves only by
 * each fill's cost and estimated fee and by the payout.
 *
 * No network: the guards fail any off-loopback request, and the backend
 * cannot reach Kalshi. Every figure is fixture data on a local paper account,
 * never market performance.
 */
import type {Locator, Page} from "@playwright/test";
import {expect, test} from "../e2e/journey-harness/journey-harness";
import {clickNav} from "./helpers/journey-steps";
import {
  finalizeFixtureMarket,
  KALSHI_FIXTURE_MARKET,
  predictionPackFile,
  tickPredictionFixture,
  type PredictionPackFixture,
} from "./helpers/prediction-fixtures";

test.use({predictionVenueFixtures: true});

test.beforeEach(async ({journey}) => {
  await journey.page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(journey.page);
});

const SOURCE = "Journey fixture estimate";
/** YES at 0.50 against a 0.50 estimate: no edge after fees on either leg. */
const NO_EDGE: PredictionPackFixture = {id: "kalshi-no-edge", probabilityYes: "0.5000", minimumEdge: "0.0100", perOrderContracts: "5.00", capital: "10", source: SOURCE};
/** YES at 0.50 against a 0.90 estimate: the per-order cap, 5, is the binding size. */
const EDGE: PredictionPackFixture = {id: "kalshi-edge", probabilityYes: "0.9000", minimumEdge: "0.0100", perOrderContracts: "5.00", capital: "10", source: SOURCE};
/** Asks for 12 contracts after seeing 20; the book after the intent shows 8. */
const THIN_BOOK: PredictionPackFixture = {id: "kalshi-thin-book", probabilityYes: "0.9000", minimumEdge: "0.0100", perOrderContracts: "12.00", capital: "20", source: SOURCE};

/** An exact decimal from the screen, in units of 10^-8. */
function exact(text: string): bigint {
  const match = /^(-?)(\d+)(?:\.(\d{1,8}))?$/.exec(text.trim());
  if (!match) throw new Error(`not an exact decimal: ${JSON.stringify(text)}`);
  return (match[1] ? -1n : 1n) * (BigInt(match[2]!) * 100_000_000n + BigInt((match[3] ?? "").padEnd(8, "0")));
}

/** The value of a term in a definition list; the run card keeps the exact amount in its title. */
function fact(scope: Locator, term: string): Locator {
  return scope.locator("dt", {hasText: new RegExp(`^${term}$`)}).locator("xpath=following-sibling::dd[1]");
}

async function amount(card: Locator, term: string): Promise<bigint> {
  const value = fact(card, term);
  return exact((await value.getAttribute("title")) ?? (await value.innerText()));
}

async function expand(card: Locator, summary: RegExp): Promise<void> {
  const disclosure = card.locator("details").filter({has: card.page().locator("summary", {hasText: summary})});
  if (!(await disclosure.evaluate(element => (element as HTMLDetailsElement).open))) await disclosure.locator("summary").click();
}

type Receipt = {intent: string; status: string; filled: bigint; requested: bigint; fee: bigint; cashChange: bigint; cost: bigint};

/** The run's one paper order receipt, with the cost of its fills at their prices. */
async function onlyReceipt(card: Locator): Promise<Receipt> {
  await expect(card.locator("summary", {hasText: /^Paper order receipts/})).toHaveText("Paper order receipts (1)");
  await expand(card, /^Paper order receipts/);
  const order = card.locator("details", {has: card.page().locator("h4")});
  await expect(order.locator("h4")).toHaveText(/^prediction-paper-[0-9a-f]{64}$/);
  const line = await order.locator("p").first().innerText();
  const parsed = /^(\w+) · (\w+) · Filled ([\d.]+) of ([\d.]+) · Unfilled [\d.]+ · Estimated fee ([\d.]+) \(kalshi-fees-[\w-]+\) · Cash change (-?[\d.]+)$/.exec(line);
  if (!parsed) throw new Error(`unexpected receipt: ${line}`);
  let cost = 0n;
  for (const fill of await order.locator("li").allInnerTexts()) {
    const row = /^([\d.]+) at ([\d.]+) · Fee [\d.]+$/.exec(fill);
    if (!row) throw new Error(`unexpected fill: ${fill}`);
    cost += exact(row[1]!) * exact(row[2]!) / 100_000_000n;
  }
  return {intent: parsed[1]!, status: parsed[2]!, filled: exact(parsed[3]!), requested: exact(parsed[4]!),
    fee: exact(parsed[5]!), cashChange: exact(parsed[6]!), cost};
}

async function positionLine(card: Locator): Promise<string> {
  await expand(card, /^Positions/);
  return card.locator("details", {has: card.page().locator("summary", {hasText: /^Positions/})}).locator("li").innerText();
}

/** Import a pack from the open contract, check its strategy and caps, and start the run. */
async function startFromPack(page: Page, fixture: PredictionPackFixture): Promise<Locator> {
  await page.getByRole("button", {name: "Paper trade this market"}).click();
  await page.getByLabel("Strategy setup").selectOption("pack");
  await page.getByLabel("Strategy pack JSON").setInputFiles(predictionPackFile(fixture));
  const review = page.locator(".market-arm").filter({has: page.getByRole("heading", {name: fixture.id})});
  await expect(review).toContainText(`Kalshi · ${KALSHI_FIXTURE_MARKET} · Best edge across YES and NO`);
  for (const [term, value] of [
    ["YES probability", fixture.probabilityYes], ["Minimum edge", fixture.minimumEdge], ["Forecast source", fixture.source],
    ["Contracts per order", fixture.perOrderContracts], ["Capital per market", fixture.capital],
    ["Capital per run", fixture.capital], ["Maximum loss", fixture.capital],
  ] as const) await expect(fact(review, term)).toHaveText(value);
  await review.getByRole("button", {name: "Start paper run from pack"}).click();
  await expect(page.getByRole("region", {name: "Prediction paper runs"})).toBeFocused();
  const card = page.getByRole("article", {name: fixture.id});
  await expect(card.locator(".market-state")).toHaveText(/^armed$/i);
  await expect(card).toContainText("Waiting for the first paper check.");
  expect(await amount(card, "Paper cash")).toBe(exact(fixture.capital));
  expect(await amount(card, "Available")).toBe(exact(fixture.capital));
  expect(await amount(card, "Reserved")).toBe(0n);
  return card;
}

const response = (page: Page, path: string) => page.waitForResponse(reply => new URL(reply.url()).pathname === path);

/**
 * "Check market now", then wait for its reply and for the runs read that
 * follows it, so the card on screen is the one drawn after this check.
 */
async function checkMarket(card: Locator): Promise<void> {
  const page = card.page();
  const tick = response(page, "/api/v1/prediction-paper/tick");
  const reread = response(page, "/api/v1/prediction-paper/runs");
  await card.getByRole("button", {name: "Check market now"}).click();
  expect((await tick).status(), "the workstation confirms the check").toBe(200);
  await reread;
  await expect(card.getByRole("button", {name: "Check market now"})).toBeEnabled();
  await expect(card.getByRole("alert")).toHaveCount(0);
}

/** Read the runs again after a fixture tick outside the browser. */
async function refreshRuns(page: Page): Promise<void> {
  const runs = page.getByRole("region", {name: "Prediction paper runs"});
  const reread = response(page, "/api/v1/prediction-paper/runs");
  await runs.getByRole("button", {name: "Refresh runs"}).click();
  await reread;
  await expect(runs.getByRole("status")).toHaveCount(0);
}

test("J12.1 I find an open Kalshi market, read its rules and quotes, start strategy packs with their caps, see a no-trade check with its reason and a fill with its estimated fee, and after the market finalizes one payout and the receipts", async ({journey}) => {
  const {page} = journey;

  // Discovery.
  await clickNav(page, "Markets");
  await expect(page.getByLabel("Provider")).toHaveValue("kalshi");
  const browser = page.getByRole("region", {name: "Market browser"});
  const listed = browser.getByRole("link", {name: /42 degrees or higher/});
  await expect(listed).toHaveCount(1);
  await expect(listed.locator(".market-state")).toHaveText("open");
  await expect(listed).toContainText("Closes");
  await listed.click();
  await expect(page).toHaveURL(new RegExp(`[?&]market=${KALSHI_FIXTURE_MARKET}(&|$)`));
  const details = page.getByRole("region", {name: "Contract details"});
  await expect(details.getByRole("heading", {level: 2})).toHaveText("Daily temperature?");
  await expect(details.locator(".market-source")).toContainText(" · Snapshot · ");
  await expect(fact(details, "Status")).toHaveText("open");
  await expect(fact(details, "YES outcome")).toHaveText("42 degrees or higher");
  await expect(fact(details, "Contract ID")).toHaveText(KALSHI_FIXTURE_MARKET);
  await expect(fact(details, "Closes").locator("time")).toHaveAttribute("datetime", "2026-12-04T00:00:00.000Z");
  await details.getByText("Resolution rules").click();
  await expect(details.locator(".market-rules")).toHaveText("Use the reported daily temperature.");
  await expect(details.getByRole("list", {name: "Resolution sources"})).toContainText("The Weather Company");
  await expect(fact(details, "Opens").locator("time")).toHaveAttribute("datetime", "2026-11-30T00:00:00.000Z");
  const book = page.getByRole("region", {name: "Order book"});
  await expect(book.locator(".market-source")).toContainText(" · Snapshot · ");
  for (const [side, price] of [["Buy YES", "0.5000"], ["Sell YES", "0.4000"], ["Buy NO", "0.6000"], ["Sell NO", "0.5000"]] as const) {
    await expect(book.getByRole("row", {name: side})).toHaveText(new RegExp(`^${side}\\s*${price.replace(".", "\\.")}\\s*20\\.00$`));
  }

  // A strategy and its caps; a paper run; a no-trade check, with the reason.
  const quiet = await startFromPack(page, NO_EDGE);
  await checkMarket(quiet);
  await expect(quiet).toContainText("Last decision · no trade · no affordable positive edge");
  await expect(quiet.locator("summary", {hasText: /^Paper order receipts/})).toHaveCount(0);
  expect(await amount(quiet, "Available")).toBe(exact(NO_EDGE.capital));

  // A fill: the per-order cap from the book's 20, with its estimated fee.
  const filled = await startFromPack(page, EDGE);
  await checkMarket(filled);
  await expect(filled).toContainText("Last decision · filled · forecast exceeds estimated cost");
  const receipt = await onlyReceipt(filled);
  expect(receipt).toMatchObject({intent: "buy_yes", status: "filled", filled: exact(EDGE.perOrderContracts), requested: exact(EDGE.perOrderContracts)});
  expect(receipt.fee).toBeGreaterThan(0n);
  expect(receipt.cashChange, "cash moves by the fills' cost and the estimated fee").toBe(-receipt.cost - receipt.fee);
  const afterFill = await amount(filled, "Paper cash");
  expect(afterFill).toBe(exact(EDGE.capital) + receipt.cashChange);
  expect(await amount(filled, "Available")).toBe(afterFill);
  expect(await amount(filled, "Reserved")).toBe(0n);
  expect(await amount(filled, "Fees")).toBe(receipt.fee);
  expect(await positionLine(filled)).toBe("yes · 5 contracts · Cost basis 2.5 · open");
  await expand(filled, /^Strategy and estimate$/);
  await expect(filled).toContainText("Probability edge · YES estimate 0.9 · Minimum edge 0.01 · Capital cap 10");
  await expect(filled).toContainText(`Source · ${SOURCE}`);

  // Finalized settlement: the fixture reports the market finalized YES (J12.2 walks close and result first).
  finalizeFixtureMarket(journey);
  await checkMarket(filled);
  await expect(filled).toContainText("Last decision · settled · observe position");
  expect(await positionLine(filled)).toMatch(/^yes · 0 contracts · Cost basis 0 · settled · Settled 5 · Payout 5 · Result yes · Observed \S/);
  // A YES result pays 1 per YES contract held.
  const payout = receipt.filled;
  expect(await amount(filled, "Paper cash"), "one payout from the finalized result").toBe(afterFill + payout);
  expect(await amount(filled, "Realized P&L")).toBe(payout - receipt.cost);
  await checkMarket(filled);
  await expect(filled).toContainText("Last decision · settled · observe position");
  expect(await amount(filled, "Paper cash"), "a second check never pays again").toBe(afterFill + payout);
  await checkMarket(quiet);
  await expect(quiet).toContainText("Last decision · refused · not open");
  expect(await amount(quiet, "Paper cash")).toBe(exact(NO_EDGE.capital));

  // Receipts: Run shows the same runs and receipts after a reload.
  await page.reload();
  await journey.waitForSessionReady(page);
  await clickNav(page, "Run");
  await page.getByRole("button", {name: "Prediction paper runs"}).click();
  const reread = page.getByRole("article", {name: EDGE.id});
  await expect(reread).toContainText("Last decision · settled · observe position");
  expect(await onlyReceipt(reread)).toEqual(receipt);
  expect(await positionLine(reread)).toMatch(/· Settled 5 · Payout 5 · Result yes ·/);
  expect(await amount(reread, "Paper cash")).toBe(afterFill + payout);
  await expect(page.getByRole("article", {name: NO_EDGE.id})).toContainText("Last decision · refused · not open");
  journey.assertGuards();
});

test("J12.2 An order that meets less depth after its intent fills partly; a closed market and an unfinalized result pay nothing, and the finalized result pays once", async ({journey}) => {
  const {page} = journey;
  await page.goto(`${journey.workstation.baseURL}?view=markets&provider=kalshi&market=${KALSHI_FIXTURE_MARKET}`);
  await journey.waitForSessionReady(page);
  await expect(page.getByRole("region", {name: "Order book"}).getByRole("row", {name: "Buy YES"})).toContainText("20.00");
  const run = await startFromPack(page, THIN_BOOK);

  // A partial fill: 12 asked after seeing 20 at 0.50; 8 left there after the intent.
  const partial = tickPredictionFixture(journey, THIN_BOOK.id, "fixture-thin-book", "thin-book", 60_000);
  expect(partial.last_decision.status).toBe("partial");
  await refreshRuns(page);
  await expect(run).toContainText("Last decision · partial · forecast exceeds estimated cost");
  const receipt = await onlyReceipt(run);
  expect(receipt).toMatchObject({intent: "buy_yes", status: "partial", filled: exact("8"), requested: exact(THIN_BOOK.perOrderContracts)});
  await expect(run).toContainText("Unfilled 4");
  expect(receipt.cashChange, "cash moves by the filled part's cost and estimated fee").toBe(-receipt.cost - receipt.fee);
  const held = await amount(run, "Paper cash");
  expect(held).toBe(exact(THIN_BOOK.capital) + receipt.cashChange);
  expect(await amount(run, "Reserved"), "the unfilled 4 reserve nothing").toBe(0n);
  expect(await amount(run, "Available")).toBe(held);
  expect(await positionLine(run)).toBe("yes · 8 contracts · Cost basis 4 · open");
  // The decision receipt names the strategy revision the person can export from the run.
  await expand(run, /^Strategy and estimate$/);
  const exported = page.waitForEvent("download");
  await run.getByRole("button", {name: "Export strategy pack"}).click();
  expect((await exported).suggestedFilename()).toBe(`${THIN_BOOK.id}.prediction-pack.json`);
  await expect(run.locator("code")).toHaveText(partial.last_decision.pack_revision);

  // Close: no result yet, so the position waits and nothing is paid.
  const closed = tickPredictionFixture(journey, THIN_BOOK.id, "fixture-closed", "closed", 40_000);
  expect(closed.account.positions[0]?.evidence).toMatchObject({lifecycle: "closed", result: ""});
  await refreshRuns(page);
  await expect(run).toContainText("Last decision · pending · observe position");
  expect(await positionLine(run)).toBe("yes · 8 contracts · Cost basis 4 · pending");
  expect(await amount(run, "Paper cash")).toBe(held);

  // Result: Kalshi reports YES but has not finalized it, so still nothing is paid.
  const determined = tickPredictionFixture(journey, THIN_BOOK.id, "fixture-determined", "determined", 20_000);
  expect(determined.account.positions[0]?.evidence).toMatchObject({lifecycle: "determined", result: "yes"});
  await refreshRuns(page);
  await expect(run).toContainText("Last decision · pending · observe position");
  expect(await positionLine(run)).toBe("yes · 8 contracts · Cost basis 4 · pending");
  expect(await amount(run, "Paper cash"), "an unfinalized result pays nothing").toBe(held);

  // Finalized settlement, from the workstation's own fixture: one payout, 1 per YES contract held.
  finalizeFixtureMarket(journey);
  await checkMarket(run);
  await expect(run).toContainText("Last decision · settled · observe position");
  expect(await positionLine(run)).toMatch(/^yes · 0 contracts · Cost basis 0 · settled · Settled 8 · Payout 8 · Result yes · Observed \S/);
  const payout = receipt.filled;
  expect(await amount(run, "Paper cash"), "one payout from the finalized result").toBe(held + payout);
  expect(await amount(run, "Realized P&L")).toBe(payout - receipt.cost);
  await checkMarket(run);
  expect(await amount(run, "Paper cash"), "a second check never pays again").toBe(held + payout);
  expect(await onlyReceipt(run)).toEqual(receipt);
  journey.assertGuards();
});
