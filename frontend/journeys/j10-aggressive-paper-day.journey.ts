/**
 * J10 (M39.20) A day of aggressive paper trading, read off the screen.
 *
 * From a fresh home a person arms three paper strategies at once, each with
 * its own logic: an SMA cross on BTC, a range breakout on ETH and a DCA on
 * SOL. They go in through the editor's Technical JSON and Open in Run, the
 * Advanced path, because Guided Run cannot arm yet (M39.13). Each runs on
 * its own venue (Binance, Coinbase, Kraken): one paper wallet per venue, and
 * an offline tick reads one candle file per venue. The settings are
 * aggressive: a 50% daily loss limit each, and risk caps that take the whole
 * reservation pool the three arms share. Three arms of 1,000 share one pool
 * of 1,000, so equal caps top out at 33%; the person takes 33% on BTC and
 * ETH and 34% on SOL (330 + 330 + 340 = 1,000). 35% on SOL is refused as
 * over-reserved.
 *
 * Offline ticks then replay one synthetic day per coin, bar by bar
 * (tests/fixtures/candles/README.md): a quiet start (bars 0-3), a rally
 * (4-9), a crash that gaps down through resting stops (10-15) and chop
 * (16-23). The fixtures are synthetic, and their P&L says nothing about
 * markets. Ticks never fetch, so the pairs' instrument rules are seeded as a
 * labeled fixture snapshot, as the paper acceptance suite pins them.
 *
 * Every assertion reads the screen. Engine state (wallets, journal) is read
 * only to cross-check what the screen shows. J10.1 and J10.2 pass. J10.2's
 * Home export "matches the on-screen ledger to the cent" means: each coin's
 * on-screen free cash is its exported cash rounded to the cent, and the
 * status's title (M39.41) quotes that exported cash as an exact decimal
 * string (for ETH, reconciled with its managed exit proceeds and fee). Holdings are equal by
 * Decimal value, and each pair's fills are equal by pair, side and coid. Fill
 * quantities and prices are not on screen until M39.29, so they are not
 * compared.
 *
 * J10.3 passes since M39.28. J10.4 to J10.7 pin what the product gets wrong
 * today (docs/milestones/PARKING.md; fixed by M39.29 to M39.32). Each arms
 * and ticks only what it needs, asserts its preconditions as real checks, and
 * only then marks its one pinned check as expected to fail (see `pinned`).
 */
import {mkdirSync, readFileSync, readdirSync, writeFileSync} from "node:fs";
import {join} from "node:path";
import {gunzipSync} from "node:zlib";
import type {Locator, Page} from "@playwright/test";
import {test, expect, type JourneyScope} from "../e2e/journey-harness/journey-harness";
import {REPO_ROOT} from "../e2e/journey-harness/spawn-layer";
import {tickPaperFixture, persistedState} from "./helpers/paper-steps";
import {cashOnScreen} from "./helpers/cashOnScreen";
import {chooseAdvancedRunMode, clickNav, expandDisclosure, readJournalTicks, saveJson, validateRevision, type TickRecord} from "./helpers/journey-steps";

test.beforeEach(async ({journey}) => {
  await chooseAdvancedRunMode(journey.page);
  await journey.page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(journey.page);
});

// ---- the person's three strategies ------------------------------------------

const BALANCE = "1000";
const LOSS_LIMIT_PCT = "50";
const FIXTURES = join(REPO_ROOT, "tests", "fixtures", "candles");

type Coin = "BTC" | "ETH" | "SOL";
type Strategy = {
  coin: Coin; venue: string; pair: string; base: string; quote: string; packId: string; fixture: string;
  /** Its risk cap: the most of free cash one entry may spend. */
  cap: number;
  /** How the person starts the draft: a starter to copy, or a blank one. */
  starter: string | null;
  pack(cap: number): Record<string, unknown>;
};

function pack(id: string, label: string, origin: string, venue: string, pair: string, cap: number, rules: Record<string, unknown>, stop: Record<string, unknown>) {
  return {schema_version: 1, id, version: "1.0.0", label, author: "J10 person", origin, timeframe: "1h", ...rules,
    risk: {max_account_pct: cap, stop}, markets: [{venue, pair}]};
}

const BTC: Strategy = {coin: "BTC", venue: "binance", pair: "BTCUSDT", base: "BTC", quote: "USDT", packId: "j10-btc-sma-cross", cap: 33,
  fixture: join(FIXTURES, "j10_binance_BTCUSDT_1h_rally_crash_chop_synthetic.csv"), starter: "Dual moving average",
  pack: (cap) => pack("j10-btc-sma-cross", "BTC SMA cross", "My copy of the Dual MA crossover starter, made faster for hourly bars.", "binance", "BTCUSDT", cap,
    {indicators: {fast: {fn: "sma", src: "close", len: 2}, slow: {fn: "sma", src: "close", len: 4}}, entry: ["fast", "crosses_above", "slow"], exit: ["fast", "crosses_below", "slow"]},
    {type: "pct", pct: 4})};
const ETH: Strategy = {coin: "ETH", venue: "coinbase", pair: "ETH-USD", base: "ETH", quote: "USD", packId: "j10-eth-breakout", cap: 33,
  fixture: join(FIXTURES, "j10_coinbase_ETH-USD_1h_rally_crash_chop_synthetic.csv"), starter: "Range breakout",
  pack: (cap) => pack("j10-eth-breakout", "ETH range breakout", "My copy of the Range breakout starter, made faster for hourly bars.", "coinbase", "ETH-USD", cap,
    {indicators: {top: {fn: "sma", src: "high", len: 4}, floor: {fn: "sma", src: "low", len: 4}}, entry: {all: [["close", ">", "top"], ["volume", ">", 150]]}, exit: {any: [["close", "<", "floor"], ["volume", "<=", 150]]}},
    {type: "atr", len: 4, mult: 2})};
const SOL: Strategy = {coin: "SOL", venue: "kraken", pair: "SOLUSD", base: "SOL", quote: "USD", packId: "mode-dca", cap: 34,
  fixture: join(FIXTURES, "j10_kraken_SOLUSD_1h_rally_crash_chop_synthetic.csv"), starter: null,
  pack: (cap) => ({...pack("mode-dca", "SOL DCA", "My copy of the built-in DCA mode, on SOL every hour.", "kraken", "SOLUSD", cap,
    {indicators: {anchor: {fn: "sma", src: "close", len: 2}}, entry: {all: [["close", ">", 0], ["anchor", ">", 0]]}, exit: ["close", "<=", 0]},
    {type: "pct", pct: 8}), mode: {kind: "dca"}})};
const DAY: Strategy[] = [BTC, ETH, SOL];

// ---- exact decimals (no floats near money) -----------------------------------

type Dec = {units: bigint; scale: number};
function dec(text: string): Dec {
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(text.trim());
  if (!m) throw new Error(`not a decimal: ${JSON.stringify(text)}`);
  const frac = m[3] ?? "";
  return {units: BigInt(m[1] + m[2] + frac), scale: frac.length};
}
function rescale(a: Dec, scale: number): bigint { return a.units * 10n ** BigInt(scale - a.scale); }
function cmp(a: Dec, b: Dec): number {
  const s = Math.max(a.scale, b.scale); const x = rescale(a, s), y = rescale(b, s);
  return x < y ? -1 : x > y ? 1 : 0;
}
function sub(a: Dec, b: Dec): Dec { const s = Math.max(a.scale, b.scale); return {units: rescale(a, s) - rescale(b, s), scale: s}; }
function abs(a: Dec): Dec { return {units: a.units < 0n ? -a.units : a.units, scale: a.scale}; }
/** To the cent, half to even (Decimal's default). */
function cents(a: Dec): string {
  const d = a.scale >= 2 ? 10n ** BigInt(a.scale - 2) : 1n;
  let units = a.scale >= 2 ? a.units / d : a.units * 10n ** BigInt(2 - a.scale);
  const rest = a.scale >= 2 ? a.units - units * d : 0n;
  const twice = (rest < 0n ? -rest : rest) * 2n;
  if (twice > d || (twice === d && units % 2n !== 0n)) units += a.units < 0n ? -1n : 1n;
  const neg = units < 0n; const digits = (neg ? -units : units).toString().padStart(3, "0");
  return `${neg ? "-" : ""}${digits.slice(0, -2)}.${digits.slice(-2)}`;
}
/** The first signed amount in a screen line, however it is written: "-6.61", "−6.61 USD", "+1,007.12". */
function amountIn(text: string): Dec {
  const m = /([-−+]?)\s*[$€£]?\s*(\d[\d,]*(?:\.\d+)?)/.exec(text);
  if (!m) throw new Error(`no amount in ${JSON.stringify(text)}`);
  return dec(`${m[1] === "-" || m[1] === "−" ? "-" : ""}${m[2].replace(/,/g, "")}`);
}
/** A regex for `value` as a screen may write it: thousands separators and trailing zeros allowed. */
function decimalOnScreen(value: string): RegExp {
  const [whole, frac = ""] = value.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",?");
  const fraction = frac.replace(/0+$/, "");
  return new RegExp(`(?<![\\d.])${grouped}${fraction ? `\\.${fraction}0*` : "(?:\\.0+)?"}(?![\\d])`);
}

// ---- engine cross-checks -------------------------------------------------------

type Fill = {coid: string; pair: string; side: string; qty: string; price: string; fee: string; kind?: string; order_coid?: string; ts_ms: number};
type Wallet = {balances: Record<string, string>; recent_fills: Fill[]; open_orders: Array<{pair: string; qty: string; stop_price?: string}>};
function wallet(home: string, venue: string): Wallet {
  return JSON.parse(readFileSync(join(home, "run", `paper-${venue}.json`), "utf8")) as Wallet;
}
/**
 * A wallet's resting stop prices as Paper status shows them. The wallet keeps
 * them quantized ("1634.10"); the details route serves them canonical ("1634.1").
 */
function restingStops(w: Wallet): string[] {
  return w.open_orders.filter((o) => o.stop_price !== undefined).map((o) => o.stop_price!.replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, ""));
}
function ticksOf(home: string, s: Strategy): TickRecord[] {
  return readJournalTicks(home).filter((t) => t.venue === s.venue && t.pack === s.packId);
}

/**
 * Instrument rules for the three pairs, labeled as a fixture. An offline tick
 * reads them only from this snapshot (it never fetches public metadata), and
 * only SUIUSD has built-in fallback rules.
 *
 * The 0.01 price step is also the step the paper venue rounds each fee down
 * to, so J10.7's cent gaps depend on it. Every venue gets the same 1.00
 * min_notional and 0.00001 lot, so J10 does not test venue-specific
 * min-notional or lot-size refusals.
 */
function seedFixtureInstrumentRules(home: string): void {
  const records: Record<string, Record<string, unknown>> = {};
  for (const s of DAY) {
    records[s.venue] = {[s.pair]: {schema_version: "1", venue: s.venue, canonical_pair: s.pair, venue_symbol: s.pair, base_asset: s.base,
      quote_asset: s.quote, min_quantity: "0.00001", min_notional: "1", quantity_increment: "0.00001", price_increment: "0.01",
      source: {endpoint: "fixture://j10", retrieved_at: "2026-03-02T00:00:00Z", source_version: "j10-fixture", payload_sha256: "0".repeat(64)},
      usable_until: "2099-01-01T00:00:00Z"}};
  }
  mkdirSync(join(home, "run"), {recursive: true});
  writeFileSync(join(home, "run", "instrument-rules.json"), JSON.stringify({schema_version: "1", records}));
}

/**
 * The daily loss gate counts the tick clock's UTC day, not the bars' (the
 * replayed bars are all dated 2026-03-02). A scenario whose limit must hold
 * starts after 00:00 UTC if it could otherwise run across it. `needMs` is
 * about twice the scenario's measured time.
 */
async function stayInOneUtcDay(page: Page, needMs: number): Promise<void> {
  const toMidnight = 86_400_000 - (Date.now() % 86_400_000);
  if (toMidnight >= needMs) return;
  test.info().annotations.push({type: "waited", description: `waited ${Math.ceil(toMidnight / 1000)} s for 00:00 UTC`});
  test.setTimeout(test.info().timeout + toMidnight + 5_000);
  await page.waitForTimeout(toMidnight + 2_000);
}

/**
 * Run an expected failure's one pinned check. Playwright (1.62) applies
 * `test.fail()` from its call on, so everything the scenario asserted before
 * this call is a real precondition: if one fails, the scenario fails as
 * unexpected. Inside `check`, only a failure that carries one of `messages`
 * (the pinned assertions' own messages) is the pinned failure. Anything else
 * thrown there is turned back into a real failure. Once the fix lands, the
 * check passes and Playwright reports the scenario as an unexpected pass.
 */
async function pinned(reason: string, messages: string[], check: () => Promise<void>): Promise<void> {
  test.fail(true, reason);
  try {
    await check();
  } catch (error) {
    const text = error instanceof Error ? error.message : String(error);
    if (!messages.some((m) => text.includes(m))) test.info().expectedStatus = "passed";
    throw error;
  }
}

// ---- the day, bar by bar -------------------------------------------------------

type Day = {journey: JourneyScope; page: Page; home: string; strategies: Strategy[]; armed: Set<Coin>; ticks: Record<Coin, number>; nextBar: number};

/**
 * Tick each strategy's venue for each bar up to `last`, as the hourly tick
 * would, and attach what each tick printed. Keep a managed exit in the
 * tick set until the position is flat, then require an idle venue.
 */
async function tickTo(day: Day, last: number): Promise<void> {
  const first = day.nextBar;
  const lines: string[] = [];
  for (; day.nextBar <= last; day.nextBar++) {
    for (const s of day.strategies) {
      const out = tickPaperFixture(day.journey, s.fixture, day.nextBar + 1, s.venue).stdout.trim();
      lines.push(`bar ${day.nextBar} ${s.venue}: ${out}`);
      if (day.armed.has(s.coin)) day.ticks[s.coin] += 1;
      else expect(out).toBe(`no armed packs for ${s.venue}`);
    }
  }
  await test.info().attach(`ticks, bars ${first} to ${last}`, {body: lines.join("\n"), contentType: "text/plain"});
}

async function saveStrategy(page: Page, s: Strategy, cap: number): Promise<void> {
  await clickNav(page, "Strategies");
  if (s.starter !== null) {
    const picker = page.getByTestId("starter-picker");
    await picker.scrollIntoViewIfNeeded();
    const use = picker.getByRole("button", {name: `Use ${s.starter}`, exact: true});
    await use.waitFor({state: "visible", timeout: 20_000});
    await use.click();
  } else {
    await page.getByRole("button", {name: "Create new owned strategy", exact: true}).click();
  }
  await saveJson(page, JSON.stringify(s.pack(cap)));
  await validateRevision(page, "validated");
}

/** Open in Run, then Start paper run on the strategy's venue with 1,000. */
async function startPaperRun(page: Page, s: Strategy): Promise<void> {
  await page.getByTestId("editor-open-in-run").click();
  await expect(page.getByTestId("paper-arm-form")).toBeVisible();
  await page.locator("#paper-arm-venue").selectOption(s.venue);
  await page.locator("#paper-arm-balance").fill(BALANCE);
  await page.getByTestId("paper-arm-submit").click();
}

function fleetRow(page: Page, s: Strategy) {
  return page.getByTestId("fleet-armed-row").and(page.locator(`[data-venue="${s.venue}"][data-pair="${s.pair}"]`));
}

/** Show a strategy in Paper status from its Armed fleet row, as a person picks one of several. */
async function openStrategy(page: Page, s: Strategy): Promise<void> {
  await fleetRow(page, s).getByTestId("fleet-armed-detail-link").click();
  await expect(page.getByTestId("paper-status-pack")).toHaveText(`${s.packId} on ${s.venue} ${s.pair}`);
  await expect(page.getByTestId("paper-position")).toBeVisible();
  await expect(page.getByTestId("paper-resting-stop")).not.toHaveText("Reading resting stop…");
  await expect(page.getByTestId("paper-run-health")).not.toContainText("Checking paper run status…");
  await expect(page.getByTestId("paper-pnl-position-chart")).not.toContainText("Reading paper chart…");
}

async function lossLimitSentence(page: Page): Promise<string> {
  const toggle = page.getByTestId("paper-daily-loss-limit-toggle");
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  const state = page.getByTestId("paper-daily-loss-limit-state");
  await expect(state).toBeVisible();
  return state.innerText();
}

/**
 * Arm `strategies` in order, each at its cap with 1,000. With `tryOverCap`,
 * SOL is first tried at one point more than the shared pool has room for
 * (35% after BTC and ETH at 33%), which is refused. With `lossLimit`, each
 * gets a 50% daily loss limit from its Paper status.
 */
async function armStrategies(journey: JourneyScope, strategies: Strategy[], {tryOverCap = false, lossLimit = true} = {}): Promise<Day> {
  const page = journey.page;
  const home = journey.workstation.homeDir;
  seedFixtureInstrumentRules(home);
  for (const [i, s] of strategies.entries()) {
    if (tryOverCap && s === SOL) {
      await saveStrategy(page, SOL, SOL.cap + 1);
      await startPaperRun(page, SOL);
      await expect(page.getByTestId("paper-arm-error")).toHaveText("combined paper reservation would exceed account cash");
    }
    await saveStrategy(page, s, s.cap);
    await startPaperRun(page, s);
    if (i === 0) {
      await expect(page.getByTestId("paper-status-pack")).toHaveText(`${s.packId} on ${s.venue} ${s.pair}`);
      // A first arm in a fresh home shows the first-win note at the bottom of Run for 4.5 s. Chromium hit-tests
      // it about a pixel above its painted top, so it can take a click meant for the panel toggle under it
      // while Playwright's own hit check still sees the toggle (docs/milestones/PARKING.md). The person presses
      // Got it if the note is still there; it may already have gone by itself.
      const note = page.getByTestId("first-win-celebrate");
      await note.getByTestId("first-win-celebrate-dismiss").click({timeout: 2_000}).catch(() => undefined);
      await expect(note).toHaveCount(0, {timeout: 10_000});
    } else {
      await expect(page.getByTestId("paper-status-multi-deploy")).toContainText(`Showing 1 of ${i + 1} armed deployments`);
    }
    await expect(page.getByTestId("paper-arm-error")).toHaveCount(0);
  }
  await refreshRun(page);
  await expect(page.getByTestId("fleet-armed-row")).toHaveCount(strategies.length);
  if (lossLimit) {
    for (const s of strategies) {
      await openStrategy(page, s);
      expect(await lossLimitSentence(page)).toBe("Off. New buys are never held for a daily loss.");
      await page.getByTestId("paper-daily-loss-limit-input").fill(LOSS_LIMIT_PCT);
      await page.getByTestId("paper-daily-loss-limit-apply").click();
      await expect(page.getByTestId("paper-daily-loss-limit-ok")).toBeVisible();
      await expect(page.getByTestId("paper-daily-loss-limit-state")).toHaveText(
        "Limit: 50% of starting cash (500). When today's loss reaches it, new buys stop until 00:00 UTC; exits and stops keep running.");
    }
  }
  return {journey, page, home, strategies, armed: new Set<Coin>(strategies.map((s) => s.coin)), ticks: {BTC: 0, ETH: 0, SOL: 0}, nextBar: 0};
}

/**
 * Read current state the way a person gets it: select Run again (every Run
 * panel re-reads once; from another view, they read as Run opens), then
 * press Portfolio's Refresh. Waits until each shows the latest tick.
 */
async function refreshRun(page: Page, day?: Day): Promise<void> {
  await clickNav(page, "Workstation");
  await expandDisclosure(page, "paper-forward-ledger-disclosure");
  await expandDisclosure(page, "paper-portfolio-disclosure");
  await expect(page.getByTestId("paper-forward-ledger-refresh")).toHaveText("Refresh");
  await page.getByTestId("portfolio-history-refresh").click();
  await expect(page.getByTestId("portfolio-history-refresh")).toHaveText("Refresh");
  await expect(page.getByTestId("portfolio-history-count")).toBeVisible();
  if (day === undefined) return;
  for (const s of day.strategies.filter((x) => day.ticks[x.coin] > 0)) {
    const ticks = new RegExp(`(?:^|\\D)${day.ticks[s.coin]} ticks\\b`);
    if (day.armed.has(s.coin)) await expect(fleetRow(page, s).getByTestId("fleet-armed-last-result")).toContainText(ticks);
    await expect(runRow(page, s)).toContainText(ticks);
  }
}

type Position = {qty: string | null; coin: string | null; cash: string; quote: string};
type Status = {entries: string; position: Position; stop: string | null; text: string};
function parsePosition(text: string): Position {
  const m = /^Owned position: (?:no open position|(\S+) (\S+)) — free cash ((?:under )?\S+) (\S+)$/.exec(text.trim());
  if (!m) throw new Error(`unexpected position line: ${JSON.stringify(text)}`);
  return {qty: m[1] ?? null, coin: m[2] ?? null, cash: m[3], quote: m[4]};
}
async function readStatus(page: Page, s: Strategy): Promise<Status> {
  await openStrategy(page, s);
  const stopLine = await page.getByTestId("paper-resting-stop").innerText();
  const stop = /^Resting stop (\d+(?:\.\d+)?) /.exec(stopLine)?.[1] ?? null;
  // The screen rounds free cash to the cent; the sentence's title quotes the exact cash (M39.41).
  const line = page.getByTestId("paper-position");
  const shown = parsePosition(await line.innerText());
  const position = parsePosition((await line.getAttribute("title")) ?? (await line.innerText()));
  expect(shown, "free cash on screen is the exact cash to the cent").toEqual({...position, cash: cashOnScreen(position.cash)});
  return {entries: await page.getByTestId("paper-status-entries").innerText(), position,
    stop, text: await settledText(page.getByTestId("paper-workstation-first-viewport"))};
}

/**
 * A panel's text once it has settled: no loading line, and the same on two reads in a row. Paper status's run
 * health goes back to "Checking paper run status…" whenever the panel's status read lands again, so one clean
 * read is not enough.
 */
async function settledText(panel: Locator): Promise<string> {
  let last = "";
  await expect.poll(async () => {
    const now = await panel.innerText();
    const settled = now === last && !/Checking paper run status…|Reading (?:owned position|resting stop|paper chart)…/.test(now);
    last = now;
    return settled;
  }, {message: "the panel settles", timeout: 20_000, intervals: [300]}).toBe(true);
  return last;
}

/** A table's rows as {column header (lower case): cell text}, so added columns never shift what is read. */
async function tableRows(table: Locator): Promise<Array<Record<string, string>>> {
  return table.evaluate((el) => {
    const heads = [...el.querySelectorAll("thead th")].map((th) => (th.textContent ?? "").trim().toLowerCase());
    return [...el.querySelectorAll("tbody tr")].map((tr) => {
      const cells = [...tr.querySelectorAll("td")].map((td) => (td.textContent ?? "").trim());
      return Object.fromEntries(heads.map((head, i) => [head, cells[i] ?? ""]));
    });
  });
}
function column(row: Record<string, string>, name: string): string {
  if (!(name in row)) throw new Error(`no ${JSON.stringify(name)} column in ${JSON.stringify(Object.keys(row))}`);
  return row[name];
}

function runRow(page: Page, s: Strategy) { return page.getByTestId(`paper-last-runs-row-${s.venue}-${s.pair}`); }
/** Open a strategy's run in Paper runs and read its fills: [pair, side, coid]. */
async function runFills(page: Page, s: Strategy): Promise<string[][]> {
  const row = runRow(page, s);
  const summary = (await row.locator(".kbot-paper-runs__result").innerText()).trim();
  await row.click();
  const detail = page.getByTestId("paper-last-runs-detail");
  await expect(detail.getByTestId("paper-last-runs-detail-summary")).toHaveText(summary);
  const rows = await tableRows(detail.getByTestId("paper-last-runs-fills-table"));
  return rows.map((r) => [column(r, "pair"), column(r, "side").toLowerCase(), column(r, "coid")]);
}
/**
 * The forward ledger's fill rows: [venue, pair, coid, side]. Each row's Detail reads in plain words (M40.9), so one
 * read of the table takes each row's cells, its plain words and its exact detail under Details. A fill's coid and side
 * come from that exact detail, and its plain words must name the same side.
 */
async function ledgerFills(page: Page): Promise<string[][]> {
  const rows = await page.getByTestId("paper-forward-ledger").locator("table").evaluate((el) => {
    const heads = [...el.querySelectorAll("thead th")].map((th) => (th.textContent ?? "").trim().toLowerCase());
    return [...el.querySelectorAll("tbody tr")].map((tr) => {
      const cells = [...tr.querySelectorAll("td")].map((td) => (td.textContent ?? "").trim());
      return {
        row: Object.fromEntries(heads.map((head, i) => [head, cells[i] ?? ""])) as Record<string, string>,
        words: (tr.querySelector("[data-testid=paper-forward-ledger-detail-summary]")?.textContent ?? "").trim(),
        exact: tr.querySelector("[data-testid=paper-forward-ledger-detail-json]")?.textContent ?? "",
      };
    });
  });
  return rows.filter(({row}) => column(row, "kind") === "fill").map(({row, words, exact}) => {
    const detail = JSON.parse(exact) as {coid: string; side: string};
    expect(words, `the ledger's words for fill ${detail.coid}`).toBe(detail.side === "buy" ? "Buy filled" : "Sell filled");
    return [column(row, "venue"), column(row, "pair"), detail.coid, detail.side];
  });
}

/** Every P&L or equity number on Run sits in a panel labeled Simulated or paper, and the engine serves it as paper. */
async function expectEveryPnlShownAsSimulated(page: Page): Promise<number> {
  const main = page.locator(".kbot-shell__workstation-main");
  const places = await main.getByText(/P&L|equity/i).evaluateAll((els) => els.map((el) => ({
    text: (el.textContent ?? "").trim(),
    chart: el.closest("[data-testid=paper-pnl-chart]") !== null,
    portfolio: el.closest("[data-testid=portfolio-history-panel]") !== null,
  })));
  for (const place of places) {
    expect(place.chart || place.portfolio || /not live P&L/.test(place.text), `unlabeled P&L: ${place.text}`).toBe(true);
  }
  await expect(page.getByTestId("paper-pnl-chart")).toContainText("Simulated fills");
  await expect(page.getByTestId("paper-pnl-chart").locator("svg")).toBeVisible();
  const portfolio = page.getByTestId("portfolio-history-panel");
  await expect(portfolio.locator("header")).toContainText("paper fills");
  const numbers = await portfolio.getByTestId("portfolio-deployment-pnl").count();
  expect(numbers).toBeGreaterThan(0);
  const engine = await page.evaluate(async () => Promise.all([
    fetch("/api/v1/paper/chart").then((r) => r.json()),
    fetch("/api/v1/portfolio/history").then((r) => r.json()),
  ])) as [{mode?: string}, {deployments: Array<{mode: string}>}];
  expect(engine[0].mode).toBe("paper");
  expect(new Set(engine[1].deployments.map((d) => d.mode))).toEqual(new Set(["paper"]));
  return numbers;
}

/** Operations → Journal, last 24 hours: [venue, pack, detail] newest first. */
async function journalOnScreen(page: Page, records: number): Promise<string[][]> {
  await clickNav(page, "Operations");
  await expandDisclosure(page, "ops-journal-panel");
  await page.getByTestId("ops-journal-filter").selectOption("since-24h");
  const rows = page.locator("[data-testid^=ops-journal-row-]");
  await expect(rows).toHaveCount(records);
  return rows.evaluateAll((trs) => trs.map((tr) => [...tr.querySelectorAll("td")].slice(3).map((td) => td.textContent ?? "")));
}

/** Operations → Home export → Download home backup: the archive's files. */
async function homeExport(page: Page): Promise<Map<string, Buffer>> {
  await clickNav(page, "Operations");
  await expandDisclosure(page, "ops-home-export-panel");
  const pending = page.waitForEvent("download", {timeout: 30_000});
  await page.getByTestId("ops-home-export-download").click();
  const item = await pending;
  expect(await item.failure()).toBeNull();
  expect(item.suggestedFilename()).toMatch(/^krellbot-home-\d+\.tar\.gz$/);
  await expect(page.getByTestId("ops-home-export-feedback")).toHaveText("Backup downloaded.");
  return untar(gunzipSync(readFileSync((await item.path())!)));
}
function untar(tar: Buffer): Map<string, Buffer> {
  const files = new Map<string, Buffer>();
  let offset = 0;
  let longName: string | null = null;
  while (offset + 512 <= tar.length) {
    const header = tar.subarray(offset, offset + 512);
    if (header.every((b) => b === 0)) break;
    const field = (start: number, length: number) => header.subarray(start, start + length).toString("utf8").replace(/\0[\s\S]*$/, "");
    const size = parseInt(field(124, 12).trim() || "0", 8);
    const type = field(156, 1);
    const body = tar.subarray(offset + 512, offset + 512 + size);
    const prefix = field(257, 5) === "ustar" ? field(345, 155) : "";
    const name = longName ?? (prefix ? `${prefix}/${field(0, 100)}` : field(0, 100));
    longName = null;
    if (type === "x") longName = /(?:^|\n)\d+ path=([^\n]*)\n/.exec(body.toString("utf8"))?.[1] ?? null;
    else if (type === "L") longName = body.toString("utf8").replace(/\0[\s\S]*$/, "");
    else if (type === "0" || type === "") files.set(name, Buffer.from(body));
    offset += 512 + Math.ceil(size / 512) * 512;
  }
  return files;
}
function exportedWallet(files: Map<string, Buffer>, venue: string): Wallet {
  const raw = files.get(`files/run/paper-${venue}.json`);
  if (raw === undefined) throw new Error(`the export has no paper wallet for ${venue}`);
  return JSON.parse(raw.toString("utf8")) as Wallet;
}

/** Screen text with the read time (", as of 5:18:23 AM") left out: it is when the panel read, not state. */
function steady(text: string): string { return text.replace(/, as of [^\n]*/g, ", as of <read time>"); }

/** Every journal record of the day (the journal screen's "Last 24 hours"). */
function journalRecords(home: string): number {
  return readdirSync(join(home, "journal")).filter((n) => n.endsWith(".jsonl"))
    .reduce((n, name) => n + readFileSync(join(home, "journal", name), "utf8").split("\n").filter((line) => line.trim()).length, 0);
}

/** The text of a strategy's "last P&L" on its Portfolio history card. */
async function portfolioPnl(page: Page, s: Strategy): Promise<string> {
  const card = page.getByTestId("portfolio-deployment-card").and(page.locator(`[aria-label="${s.pair} ${s.packId}"]`));
  return card.getByTestId("portfolio-deployment-pnl").innerText();
}

type Charts = {pnl: string | null; positionTop: string | null};
/** The open status's charts: the P&L line and its tick labels, and the position chart's top tick label. */
async function readCharts(page: Page): Promise<Charts> {
  return page.getByTestId("paper-pnl-position-chart").evaluate((el) => {
    const pnl = el.querySelector("[data-testid=paper-pnl-chart-svg]");
    const position = el.querySelector("[data-testid=paper-position-chart-svg]");
    const ticks = (svg: Element) => [...svg.querySelectorAll(".kbot-paper-chart__tick")].map((t) => (t.textContent ?? "").trim());
    return {
      pnl: pnl ? `${pnl.querySelector("polyline")?.getAttribute("points") ?? ""} | ${ticks(pnl).join(" ")}` : null,
      positionTop: position ? ticks(position)[0] ?? null : null,
    };
  });
}

type Screens = {texts: Record<string, unknown>; positions: Map<Coin, Position>; fills: Map<Coin, string[][]>; ledger: string[][]};
/** Everything Run and Operations show about the day: each running strategy's status, the fleet, Paper runs, the ledger, Portfolio and the journal. */
async function readScreens(day: Day): Promise<Screens> {
  const page = day.page;
  await refreshRun(page, day);
  const texts: Record<string, unknown> = {};
  const positions = new Map<Coin, Position>();
  const fills = new Map<Coin, string[][]>();
  for (const s of day.strategies.filter((x) => day.armed.has(x.coin))) {
    const shown = await readStatus(page, s);
    positions.set(s.coin, shown.position);
    texts[`${s.coin} status`] = steady(shown.text);
    texts[`${s.coin} daily loss limit`] = await lossLimitSentence(page);
  }
  texts.fleet = await page.getByTestId("fleet-armed-table").innerText();
  texts["paper runs"] = await page.getByTestId("paper-last-runs-table").innerText();
  for (const s of day.strategies) fills.set(s.coin, await runFills(page, s));
  texts.fills = Object.fromEntries(fills);
  const ledger = await ledgerFills(page);
  texts.ledger = await page.getByTestId("paper-forward-ledger").locator("table").innerText();
  texts.portfolio = await page.getByTestId("portfolio-history-panel").innerText();
  texts.journal = await journalOnScreen(page, journalRecords(day.home));
  return {texts, positions, fills, ledger};
}

// ---- J10.1 and J10.2: what the product gets right ------------------------------

test("J10.1 Three aggressive paper strategies trade a rally and a crash: each one's fills and position stay its own, every P&L number shows as simulated, resting stops fire, and SOL's 50% daily loss limit holds its next buy", async ({journey}) => {
  test.setTimeout(240_000);
  const page = journey.page;
  await stayInOneUtcDay(page, 90_000);
  const day = await test.step("arm BTC, ETH and SOL with caps that fill the shared pool, and a 50% daily loss limit each", async () => {
    const armed = await armStrategies(journey, DAY, {tryOverCap: true});
    await expandDisclosure(page, "paper-armed-records-disclosure");
    await expect(page.getByTestId("paper-armed-row")).toHaveCount(3);
    for (const s of DAY) {
      const row = page.getByTestId("paper-armed-row").and(page.locator(`[data-venue="${s.venue}"][data-pair="${s.pair}"]`));
      await expect(row).toContainText(`Risk cap ${s.cap}% of free cash per entry`);
    }
    return armed;
  });

  const triggers = new Map<Coin, string>();
  await test.step("the rally: every strategy buys, and each shows only its own coin, cash and fills", async () => {
    await tickTo(day, 9);
    await refreshRun(page, day);
    const coids = new Map<Coin, Set<string>>();
    for (const s of DAY) {
      const shown = await readStatus(page, s);
      expect(shown.entries).toBe("Entries active");
      expect([shown.position.coin, shown.position.quote]).toEqual([s.base, s.quote]);
      expect(cmp(dec(shown.position.qty!), dec("0"))).toBe(1);
      expect(cmp(dec(shown.position.cash), dec(BALANCE))).toBe(-1);
      expect(shown.stop, `${s.coin} rests a stop`).not.toBeNull();
      triggers.set(s.coin, shown.stop!);
      // Cross-check: its own wallet and journal say exactly what its status shows.
      const w = wallet(day.home, s.venue);
      expect([w.balances[s.base], w.balances[s.quote]]).toEqual([shown.position.qty, shown.position.cash]);
      expect(ticksOf(day.home, s).at(-1)!.detail.owned_qty_after).toBe(shown.position.qty);
      const fills = await runFills(page, s);
      expect(fills.length).toBe(w.recent_fills.length);
      for (const [pair] of fills) expect(pair).toBe(s.pair);
      coids.set(s.coin, new Set(fills.map((f) => f[2])));
    }
    const all = [...coids.values()].flatMap((set) => [...set]);
    expect(new Set(all).size, "no fill shows under two strategies").toBe(all.length);
    for (const [venue, pair, coid] of await ledgerFills(page)) {
      const s = DAY.find((x) => x.venue === venue)!;
      expect(pair).toBe(s.pair);
      expect(coids.get(s.coin)!.has(coid)).toBe(true);
    }
    await expectEveryPnlShownAsSimulated(page);
  });

  await test.step("the crash gaps down through ETH's and SOL's resting stops, and both stops fire", async () => {
    await tickTo(day, 10);
    await refreshRun(page, day);
    const eth = await readStatus(page, ETH);
    expect(eth.position.qty).toBeNull();
    expect(eth.stop).toBeNull();
    await expect(page.getByTestId("paper-resting-stop")).toHaveText(/^Resting stop unavailable\b/);
    for (const s of [ETH, SOL]) {
      const stops = (await runFills(page, s)).filter(([, side, coid]) => side === "sell" && coid.startsWith(`stop-${s.pair}-`));
      expect(stops, `${s.coin}'s run lists its stop fill`).toHaveLength(1);
      // Cross-check: it filled at or below the trigger its status showed before the crash.
      const fill = wallet(day.home, s.venue).recent_fills.find((f) => f.coid === stops[0][2])!;
      expect(fill.kind).toBe("stop");
      expect(cmp(dec(fill.price), dec(triggers.get(s.coin)!)), `${s.coin} stop ${fill.price} vs trigger ${triggers.get(s.coin)}`).toBeLessThanOrEqual(0);
    }
  });

  await test.step("SOL keeps buying the dips until its day's loss reaches 50%, then new buys are held", async () => {
    await tickTo(day, 13);
    await refreshRun(page, day);
    let sol = await readStatus(page, SOL);
    expect(sol.position.qty, "SOL is still buying").not.toBeNull();
    expect(await lossLimitSentence(page)).toMatch(/^Limit: 50% of starting cash \(500\)\./);
    await tickTo(day, 14);
    await refreshRun(page, day);
    sol = await readStatus(page, SOL);
    expect(sol.position.qty).toBeNull();
    const loss = sub(dec(BALANCE), dec(sol.position.cash));
    expect(cmp(loss, dec("500")), `SOL is down ${cents(loss)} of 1000`).toBeGreaterThanOrEqual(0);
    expect(await lossLimitSentence(page)).toBe(
      "New buys held until 00:00 UTC: today's loss reached the limit of 50% of starting cash (500). Exits and stops keep running.");
    for (const s of [BTC, ETH]) {
      await openStrategy(page, s);
      expect(await lossLimitSentence(page), `${s.coin}'s own limit is untouched`).toMatch(/^Limit: 50% of starting cash \(500\)\./);
    }
    const before = {cash: sol.position.cash, fills: (await runFills(page, SOL)).length};
    await tickTo(day, 15);
    await refreshRun(page, day);
    sol = await readStatus(page, SOL);
    expect(sol.position.qty, "the next DCA buy is held").toBeNull();
    expect(sol.position.cash).toBe(before.cash);
    expect((await runFills(page, SOL)).length).toBe(before.fills);
    // The raw code today; M39.33 turns refusal codes into Paper status's plain sentence.
    await expect(runRow(page, SOL)).toContainText(/daily_loss_limit|today's loss reached the limit/);
    const held = ticksOf(day.home, SOL).at(-1)!.detail;
    expect([held.decision_reason, held.intent_refused, held.entry_qty]).toEqual(["entry", "daily_loss_limit", "0"]);
    await expectEveryPnlShownAsSimulated(page);
  });

  await test.step("Operations lists the held buy as an alert, and the journal says each stop filled", async () => {
    const journal = await journalOnScreen(page, journalRecords(day.home));
    expect(journal).toContainEqual(["coinbase", ETH.packId, "coinbase ETH-USD j10-eth-breakout (paper): stop filled, sold 0.10696"]);
    // "refused: daily_loss_limit (SOLUSD)" today; M39.33 words held entries as held, with their reason.
    const held = journal.filter(([venue, pack, detail]) => venue === "kraken" && pack === SOL.packId && /daily.loss.limit|today's loss reached the limit/i.test(detail));
    const engineHeld = ticksOf(day.home, SOL).filter((t) => t.detail.intent_refused === "daily_loss_limit").length;
    expect(engineHeld, "the engine held SOL's buys on bars 14 and 15").toBe(2);
    expect(held.length, "the journal lists every buy the engine held for SOL").toBe(engineHeld);
    const alert = page.getByTestId("ops-alerts").locator("li.kbot-ops__alert").filter({hasText: "Daily loss limit"});
    await expect(alert).toContainText("kraken SOLUSD");
  });
});

test("J10.2 Through the chop, pausing BTC holds its next entry and resuming lets the next one in, SOL stays held by its limit, and stopping ETH leaves the exit signal active. After an engine restart positions, the journal and the ledger read as before, and the Home export matches the on-screen ledger to the cent", async ({journey}) => {
  test.setTimeout(300_000);
  const page = journey.page;
  await stayInOneUtcDay(page, 120_000);
  const day = await armStrategies(journey, DAY);
  await tickTo(day, 15);
  await refreshRun(page, day);
  const btcFills = (await runFills(page, BTC)).length;

  await test.step("pausing BTC holds its next entry signal, and resuming lets the next one in", async () => {
    await fleetRow(page, BTC).getByTestId("fleet-armed-row-pause").click();
    await expect(fleetRow(page, BTC).getByTestId("fleet-armed-entries")).toHaveText("Entries paused");
    await tickTo(day, 17);
    await refreshRun(page, day);
    const btc = await readStatus(page, BTC);
    expect(btc.entries).toBe("Entries paused");
    expect(btc.position.qty, "no new BTC entry while paused").toBeNull();
    expect((await runFills(page, BTC)).length).toBe(btcFills);
    // Cross-check: bar 17 was an entry signal, and the pause held it.
    const held = ticksOf(day.home, BTC).at(-1)!.detail;
    expect([held.decision_reason, held.entries_paused, held.entry_qty]).toEqual(["entry", true, "0"]);
    await fleetRow(page, BTC).getByTestId("fleet-armed-row-resume").click();
    await expect(fleetRow(page, BTC).getByTestId("fleet-armed-entries")).toHaveText("Entries active");
  });

  const eth = await test.step("stopping ETH keeps exits managed through the next sell signal", async () => {
    await tickTo(day, 18);
    await refreshRun(page, day);
    const shown = await readStatus(page, ETH);
    expect(shown.position.qty, "ETH bought the bar-17 breakout").not.toBeNull();
    expect(shown.stop).not.toBeNull();
    await expect(page.getByTestId("fleet-stop-run-disclosure")).toContainText(
      "Stop paper run keeps managed exits by default. New buys end. On each paper tick, the strategy manages exits and stops until its position is sold.");
    await fleetRow(page, ETH).getByTestId("fleet-armed-row-disarm").click();
    await expect(page.getByTestId("fleet-armed-row")).toHaveCount(2);
    const beforeExit = wallet(day.home, ETH.venue);
    expect(beforeExit.balances[ETH.base]).toBe(shown.position.qty);
    expect(restingStops(beforeExit)).toEqual([shown.stop]);
    expect(beforeExit.balances[ETH.quote]).toBe(shown.position.cash);
    const fillsBefore = beforeExit.recent_fills.length;
    await tickTo(day, 19);
    day.armed.delete("ETH");
    await refreshRun(page, day);
    await expect(page.getByTestId("fleet-armed-row")).toHaveCount(2);
    await expect(fleetRow(page, ETH)).toHaveCount(0);
    await expandDisclosure(page, "paper-armed-records-disclosure");
    await expect(page.getByTestId("paper-armed-row")).toHaveCount(2);
    // Bar 19 closes under the range floor. The detached manager exits once.
    const w = wallet(day.home, ETH.venue);
    expect(cmp(dec(w.balances[ETH.base]), dec("0"))).toBe(0);
    expect(restingStops(w)).toEqual([]);
    expect(w.recent_fills.length).toBe(fillsBefore + 1);
    const sale = w.recent_fills.at(-1)!;
    expect([sale.pair, sale.side, sale.qty]).toEqual([ETH.pair, "sell", shown.position.qty]);
    expect(await runFills(page, ETH)).toContainEqual([ETH.pair, "sell", sale.coid]);
    const qty = dec(sale.qty), price = dec(sale.price);
    const proceeds = {units: qty.units * price.units, scale: qty.scale + price.scale};
    const cash = w.balances[ETH.quote];
    expect(cmp(sub(dec(cash), dec(shown.position.cash)), sub(proceeds, dec(sale.fee)))).toBe(0);
    return {cash, fills: w.recent_fills};
  });

  await test.step("BTC enters on its next signal, and SOL's buys stay held all afternoon", async () => {
    await tickTo(day, 23);
    await refreshRun(page, day);
    const btc = await readStatus(page, BTC);
    expect([btc.entries, btc.position.coin]).toEqual(["Entries active", "BTC"]);
    expect((await runFills(page, BTC)).length).toBe(btcFills + 1);
    const sol = await readStatus(page, SOL);
    expect(sol.position.qty).toBeNull();
    expect(await lossLimitSentence(page)).toMatch(/^New buys held until 00:00 UTC: today's loss reached the limit/);
    const afternoon = ticksOf(day.home, SOL).slice(15);
    expect(afternoon.map((t) => t.detail.intent_refused)).toEqual(Array(afternoon.length).fill("daily_loss_limit"));
  });

  const before = await test.step("read every screen at the end of the day", () => readScreens(day));
  const after = await test.step("after an engine restart, positions, the journal and the ledger read exactly as before", async () => {
    const files = persistedState(day.home);
    await journey.workstation.restartSameHome();
    await page.goto(journey.workstation.baseURL);
    await journey.waitForSessionReady(page);
    const screens = await readScreens(day);
    expect(screens.texts).toEqual(before.texts);
    expect(persistedState(day.home)).toEqual(files);
    return screens;
  });

  await test.step("the Home export matches the on-screen ledger to the cent: cash, holdings and fills", async () => {
    const files = await homeExport(page);
    // Cash: each coin's exported cash is the exact decimal its status quotes in its title, and its screen to the cent.
    // Holdings: equal by Decimal value (the wallet writes "0.00000" where the status says "no open position").
    for (const s of [BTC, SOL]) {
      const shown = after.positions.get(s.coin)!;
      const w = exportedWallet(files, s.venue);
      expect(w.balances[s.quote], `${s.coin} free cash`).toBe(shown.cash);
      expect(cmp(dec(w.balances[s.base] ?? "0"), dec(shown.qty ?? "0")), `${s.coin} held`).toBe(0);
    }
    // The stopped ETH run must stay flat through the afternoon and restart.
    const ethWallet = exportedWallet(files, ETH.venue);
    expect(ethWallet.balances[ETH.quote], "ETH free cash").toBe(eth.cash);
    expect(cmp(dec(ethWallet.balances[ETH.base]), dec("0")), "ETH held").toBe(0);
    expect(restingStops(ethWallet)).toEqual([]);
    expect(ethWallet.recent_fills).toEqual(eth.fills);
    // Fills: by pair, side and coid, against Paper runs and the ledger (amounts are not on screen until M39.29).
    const exported: string[][] = [];
    for (const s of DAY) {
      const fills = exportedWallet(files, s.venue).recent_fills.filter((f) => f.pair === s.pair);
      expect(fills.map((f) => [f.pair, f.side, f.coid]), `${s.coin} fills`).toEqual(after.fills.get(s.coin));
      exported.push(...fills.map((f) => [s.venue, f.pair, f.coid, f.side]));
    }
    const byCoid = (a: string[], b: string[]) => a[2].localeCompare(b[2]);
    expect([...after.ledger].sort(byCoid)).toEqual(exported.sort(byCoid));
  });
});

// ---- J10.3 (fixed by M39.28) and J10.4 to J10.7: what the product gets wrong today ---

test("J10.3 Each strategy's status shows its own P&L and position charts, not another strategy's", async ({journey}) => {
  const page = journey.page;
  const day = await armStrategies(journey, [BTC, SOL], {lossLimit: false});
  await tickTo(day, 10);
  await refreshRun(page, day);
  // Preconditions: BTC (the first arm) draws both charts, and SOL holds a position of its own.
  await readStatus(page, BTC);
  const btc = await readCharts(page);
  expect(btc.pnl, "BTC's status draws a P&L chart").not.toBeNull();
  expect(btc.positionTop, "BTC's status draws a position chart").not.toBeNull();
  const fills = {BTC: (await runFills(page, BTC)).length, SOL: (await runFills(page, SOL)).length};
  const held = (await readStatus(page, SOL)).position.qty;
  expect(held, "SOL holds a position").not.toBeNull();
  await test.info().attach("charts-under-each-status", {body: JSON.stringify({fills, btc, sol: {held, charts: await readCharts(page)}}, null, 2), contentType: "application/json"});

  // SOL's status is open. Its charts are its own when its P&L line is not BTC's and its position chart
  // tops out at what SOL holds (SOL's position only grew up to bar 10).
  const OWN_PNL = "SOL's status draws SOL's own P&L chart, not BTC's";
  const OWN_POSITION = "SOL's position chart tops out at what SOL holds";
  await expect.poll(async () => {
    const pnl = (await readCharts(page)).pnl;
    return pnl === null ? "no P&L chart" : pnl === btc.pnl ? "BTC's P&L chart" : "SOL's own";
  }, {message: OWN_PNL, timeout: 5_000}).toBe("SOL's own");
  await expect.poll(async () => {
    const top = (await readCharts(page)).positionTop;
    if (top === null) return "no position chart";
    // Within the label's own rounding: "3.07" stands for 3.06676.
    const label = dec(top.replace(/[^\d.-]/g, ""));
    return cmp(abs(sub(label, dec(held!))), {units: 5n, scale: label.scale + 1}) <= 0 ? "SOL's held quantity" : `tops out at ${top}`;
  }, {message: OWN_POSITION, timeout: 5_000}).toBe("SOL's held quantity");
});

test("J10.4 A resting stop's fill shows its price on screen, at or below the trigger it rested at", async ({journey}) => {
  const page = journey.page;
  const day = await armStrategies(journey, [ETH], {lossLimit: false});
  await tickTo(day, 9);
  await refreshRun(page, day);
  const trigger = (await readStatus(page, ETH)).stop;
  expect(trigger, "ETH rests a stop before the crash").not.toBeNull();
  await tickTo(day, 10);
  await refreshRun(page, day);
  // Preconditions: ETH's run lists the stop fill, and the engine filled it at or below the trigger shown.
  const stopRow = (await runFills(page, ETH)).find(([, side, coid]) => side === "sell" && coid.startsWith("stop-ETH-USD-"));
  expect(stopRow, "ETH's run lists its stop fill").toBeDefined();
  const engine = wallet(day.home, ETH.venue).recent_fills.find((f) => f.coid === stopRow![2])!;
  expect(engine.kind).toBe("stop");
  expect(cmp(dec(engine.price), dec(trigger!)), `the engine filled at ${engine.price}, trigger ${trigger}`).toBeLessThanOrEqual(0);
  const detail = page.getByTestId("paper-last-runs-detail");
  await test.info().attach("eth-stop-fill", {body: JSON.stringify({trigger, engineFillPrice: engine.price, runDetail: await detail.innerText()}, null, 2), contentType: "application/json"});

  // The fill's price, next to that fill anywhere on Run: its row in Paper runs, or in a fills view.
  const PRICE_SHOWN = "the stop fill's price shows next to that fill on Run";
  const price = decimalOnScreen(engine.price);
  await expect.poll(async () => {
    const rows = await page.locator(".kbot-shell__workstation-main").locator("tr, li, [role=row]").evaluateAll((els, coid) =>
      els.map((el) => el.textContent ?? "").filter((text) => text.includes(coid as string)), stopRow![2]);
    return rows.some((text) => price.test(text));
  }, {message: PRICE_SHOWN, timeout: 5_000}).toBe(true);
  // That row's Stop trigger cell shows the trigger its status showed before the crash, and its Price a lower fill.
  const shown = (await tableRows(detail.getByTestId("paper-last-runs-fills-table"))).find((r) => column(r, "coid") === stopRow![2])!;
  expect(cmp(amountIn(column(shown, "stop trigger")), dec(trigger!)), `Stop trigger cell: ${column(shown, "stop trigger")}`).toBe(0);
  expect(cmp(amountIn(column(shown, "price")), dec(engine.price)), `Price cell: ${column(shown, "price")}`).toBe(0);
  expect(cmp(amountIn(column(shown, "price")), amountIn(column(shown, "stop trigger")))).toBe(-1);
});

test("J10.5 After Stop paper run on one of two strategies, Paper status shows the one still running", async ({journey}) => {
  const page = journey.page;
  await armStrategies(journey, [BTC, ETH], {lossLimit: false});
  await openStrategy(page, ETH);
  await page.getByTestId("paper-status-panel").getByRole("button", {name: "Stop paper run", exact: true}).click();
  // Preconditions: ETH's arm is gone and BTC's still runs.
  await page.getByTestId("fleet-armed-head").getByRole("button", {name: "Refresh", exact: true}).click();
  await expect(page.getByTestId("fleet-armed-row")).toHaveCount(1);
  await expect(fleetRow(page, BTC)).toHaveCount(1);
  await test.info().attach("paper-status-after-stop", {body: await page.getByTestId("paper-status-panel").innerText(), contentType: "text/plain"});

  await expect(page.getByTestId("paper-status-pack"), "Paper status shows BTC, still running").toHaveText(`${BTC.packId} on ${BTC.venue} ${BTC.pair}`, {timeout: 5_000});
});

test("J10.6 After Stop paper run, the open position and resting stop it leaves in place still show on screen", async ({journey}) => {
  const page = journey.page;
  const day = await armStrategies(journey, [ETH], {lossLimit: false});
  await tickTo(day, 17);
  await refreshRun(page, day);
  const eth = await readStatus(page, ETH);
  expect(eth.position.qty, "ETH bought the bar-17 breakout").not.toBeNull();
  expect(eth.stop, "ETH rests a stop").not.toBeNull();
  await fleetRow(page, ETH).getByTestId("fleet-armed-row-disarm").click();
  await expect(page.getByTestId("fleet-armed-row")).toHaveCount(0);
  day.armed.delete("ETH");
  await refreshRun(page, day);
  // Preconditions: the position and its stop really are still there.
  const w = wallet(day.home, ETH.venue);
  expect([w.balances[ETH.base], restingStops(w)]).toEqual([eth.position.qty, [eth.stop]]);
  const card = page.getByTestId("portfolio-deployment-card").and(page.locator(`[aria-label="${ETH.pair} ${ETH.packId}"]`));
  await test.info().attach("eth-after-stop", {body: JSON.stringify({held: eth.position.qty, stop: eth.stop,
    paperRun: await runRow(page, ETH).innerText(), portfolio: await card.innerText()}, null, 2), contentType: "application/json"});

  await expect(card).toContainText("This record alone cannot confirm whether exits are managed.");
  await expect(runRow(page, ETH)).toContainText("This record alone cannot confirm whether exits are managed.");
  const HELD_SHOWN = "Run shows the ETH left in place";
  const STOP_SHOWN = "Run shows the stop left in place";
  const main = page.locator(".kbot-shell__workstation-main");
  await expect(main, HELD_SHOWN).toContainText(new RegExp(`${decimalOnScreen(eth.position.qty!).source}\\s*ETH`), {timeout: 5_000});
  await expect(main, STOP_SHOWN).toContainText(decimalOnScreen(eth.stop!), {timeout: 5_000});
});

test("J10.7 A strategy's P&L on screen matches the Home export's wallet to the cent", async ({journey}) => {
  const page = journey.page;
  const day = await armStrategies(journey, [BTC], {lossLimit: false});
  await tickTo(day, 10);
  await refreshRun(page, day);
  // Preconditions: BTC is flat after its bar-10 exit, so its P&L is exactly its cash less 1,000; the export's cash is
  // the free cash its status quotes (to the cent on screen, exactly in its title); the screen shows a P&L.
  const status = await readStatus(page, BTC);
  expect(status.position.qty, "BTC is flat after bar 10").toBeNull();
  const pnlText = await portfolioPnl(page, BTC);
  const shown = amountIn(pnlText);
  const files = await homeExport(page);
  expect(
    [...files.keys()].some((name) => name.startsWith("files/.chromium-profile/")),
    "the workstation backup keeps the Chromium session outside the archive",
  ).toBe(false);
  const cash = exportedWallet(files, BTC.venue).balances[BTC.quote];
  expect(cash, "BTC's exported cash is its on-screen free cash").toBe(status.position.cash);
  const exported = sub(dec(cash), dec(BALANCE));
  await test.info().attach("pnl-vs-export", {body: JSON.stringify({fills: wallet(day.home, BTC.venue).recent_fills.length, exportedCash: cash,
    pnlOnScreen: pnlText, screenCents: cents(shown), exportCents: cents(exported), gap: cents(sub(exported, shown))}, null, 2), contentType: "application/json"});

  const TO_THE_CENT = "BTC's P&L on screen, to the cent, is its exported cash less 1,000";
  expect(cents(shown), TO_THE_CENT).toBe(cents(exported));
});
