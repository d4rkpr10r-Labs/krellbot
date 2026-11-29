/**
 * J9 (M39.19) A replay of the owner's first session with Krell (2026-11-28),
 * against the real guarded engine, with the scripted model playing Krell
 * (helpers/krell-first-session-script.ts).
 *
 * From a fresh home: the person reads the welcome, connects the scripted
 * model, picks Standard and answers the profile questions (about $1,000,
 * willing to risk it all, a 50% daily loss limit, "dealer's choice" on
 * coins). Krell checks the person's limits, picks BTC, ETH and SOL, finds
 * no 4h data and offers to load it; the person presses Not now and Krell
 * carries on with the cached 1h data: three drafts and three backtests in
 * one turn, then a paper arm the person confirms.
 *
 * No network. The 1h candles are seeded before the conversation through
 * the existing offline import (`krellbot data import kraken-ohlcvt`) from
 * committed synthetic fixtures (tests/fixtures/candles/README.md);
 * `load_candles` is taken only as far as its confirm card.
 *
 * J9.1 asserts: no turn is cut off mid-task and no refused call is
 * repeated; activity reads as plain lines; every backtest number on screen
 * sits under a Simulated label drawn from the tool results; the confirm
 * card shows exactly the params that ran and arms exactly one paper
 * strategy with the person's 50% limit inside their agent limits; and
 * Operations → Agent activity lists every call Krell made.
 *
 * J9.2 checks that the Armed card after a confirmed paper arm reads as a
 * plain line (M39.24), on screen and to a screen reader: no "Tool:" label
 * and no "outcome:" text.
 */
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { crc32 } from "node:zlib";
import type { Locator, Page } from "@playwright/test";
import { expect, runGuardedCli, test, type JourneyScope } from "../e2e/journey-harness/journey-harness";
import {
  startScriptedModel,
  viewRequest,
  type ChatRequestView,
  type ScriptedModelServer,
} from "../e2e/journey-harness/scripted-model";
import { REPO_ROOT } from "../e2e/journey-harness/spawn-layer";
import {
  ARM_ONLY,
  DAILY_LOSS_LIMIT_PCT,
  MARKETS,
  MISSING_TIMEFRAME,
  PAPER_BALANCE,
  PERSON,
  RISK_IT_ALL_PCT,
  SAYS,
  armOnlyScript,
  backtestLine,
  cacheFile,
  confirmedResults,
  firstSessionScript,
  promptTokens,
  seenCalls,
  type SeenCall,
  type SessionFacts,
  type SessionOptions,
} from "./helpers/krell-first-session-script";
import { clickNav } from "./helpers/journey-steps";
import { connectScriptedModel } from "./helpers/scripted-model-steps";

const TURN_TIMEOUT = 60_000;

test.beforeEach(async ({ journey }) => {
  await journey.page.goto(journey.workstation.baseURL);
  await journey.waitForSessionReady(journey.page);
});

// ---- seeding the candle cache offline ----------------------------------------

/** A one-member zip, stored (not compressed), with a fixed date so the bytes never change. */
function storedZip(name: string, data: Buffer): Buffer {
  const file = Buffer.from(name, "utf8");
  const crc = crc32(data) >>> 0;
  const DOS_DATE_1980_01_01 = 0x21;
  const local = Buffer.alloc(30);
  local.writeUInt32LE(0x04034b50, 0);
  local.writeUInt16LE(20, 4);
  local.writeUInt16LE(DOS_DATE_1980_01_01, 12);
  local.writeUInt32LE(crc, 14);
  local.writeUInt32LE(data.length, 18);
  local.writeUInt32LE(data.length, 22);
  local.writeUInt16LE(file.length, 26);
  const central = Buffer.alloc(46);
  central.writeUInt32LE(0x02014b50, 0);
  central.writeUInt16LE(20, 4);
  central.writeUInt16LE(20, 6);
  central.writeUInt16LE(DOS_DATE_1980_01_01, 14);
  central.writeUInt32LE(crc, 16);
  central.writeUInt32LE(data.length, 20);
  central.writeUInt32LE(data.length, 24);
  central.writeUInt16LE(file.length, 28);
  const centralOffset = local.length + file.length + data.length;
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(1, 8);
  end.writeUInt16LE(1, 10);
  end.writeUInt32LE(central.length + file.length, 12);
  end.writeUInt32LE(centralOffset, 16);
  return Buffer.concat([local, file, data, central, file, end]);
}

function sha256(path: string): string {
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

/**
 * Import the committed synthetic 1h candles for BTC, ETH and SOL through the
 * existing offline path, `krellbot data import kraken-ohlcvt`, exactly as a
 * person importing a Kraken OHLCVT archive would. Returns each cache file's
 * sha256.
 */
function seedCachedCandles(journey: JourneyScope): Map<string, string> {
  const home = journey.workstation.homeDir;
  const digests = new Map<string, string>();
  for (const market of MARKETS) {
    const csv = readFileSync(join(REPO_ROOT, "tests/fixtures/candles", `kraken_${market.symbol}_60_synthetic.csv`));
    const rows = csv.toString("utf8").trim().split("\n").length;
    const zip = join(home, "support", `${market.symbol}-ohlcvt.zip`);
    writeFileSync(zip, storedZip(`${market.symbol}_60.csv`, csv));
    const result = runGuardedCli(
      ["-m", "krellbot", "data", "import", "kraken-ohlcvt", zip, "--pair", market.symbol, "--timeframe", "1h"],
      { home, commandLog: journey.workstation.commandLog },
    );
    expect(result.status, result.stderr + result.stdout).toBe(0);
    expect(result.stdout).toContain(`rows=${rows}`);
    digests.set(market.symbol, sha256(join(home, cacheFile(market.symbol))));
  }
  return digests;
}

function cacheListing(home: string): string[] {
  return readdirSync(join(home, "cache")).sort();
}

// ---- driving the conversation ---------------------------------------------------

type Scene = { page: Page; view: Locator; model: ScriptedModelServer };

/** Name why a turn failed: the scripted model's refusals first, else the error the person saw. */
async function failTurn(scene: Scene, error: Locator): Promise<never> {
  scene.model.assertScriptDone();
  throw new Error(`Krell's turn ended on an error: ${await error.innerText()}`);
}

/** Run `act`, then wait for the turn to end with Krell saying `says`, or fail on the first new error. */
async function krellAnswers(scene: Scene, act: () => Promise<void>, says: string): Promise<void> {
  const { view } = scene;
  const errors = view.getByTestId("krell-item-error");
  const before = await errors.count();
  await act();
  const reply = view.getByTestId("krell-message-krell").filter({ hasText: says });
  await expect(reply.or(errors.nth(before)).first()).toBeVisible({ timeout: TURN_TIMEOUT });
  await expect(view.getByRole("status").filter({ hasText: "Krell is answering…" })).toHaveCount(0, { timeout: TURN_TIMEOUT });
  if ((await errors.count()) > before) await failTurn(scene, errors.nth(before));
  await expect(reply).toHaveCount(1);
}

async function say(scene: Scene, text: string, says: string): Promise<void> {
  await krellAnswers(
    scene,
    async () => {
      await scene.view.getByTestId("krell-input").fill(text);
      await scene.view.getByTestId("krell-send").click();
      await expect(scene.view.getByTestId("krell-message-user").filter({ hasText: text })).toBeVisible();
    },
    says,
  );
}

/** The confirm card for `tool`, the newest one: found by the exact tool id its Details disclosure names. */
function card(view: Locator, tool: string): Locator {
  const exactly = new RegExp(`^${tool}$`);
  return view.getByTestId("krell-item-confirm").filter({ has: view.page().locator("details code", { hasText: exactly }) }).last();
}

/** A parameter value exactly as the confirm card shows it: a string as sent, anything else as JSON. */
function exactValue(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value);
}

/** The name and value pairs of one `<dl>` on a card, as shown. */
async function facts(list: Locator): Promise<Record<string, string>> {
  return list.evaluate((dl) => {
    const out: Record<string, string> = {};
    const terms = Array.from(dl.querySelectorAll("dt"));
    for (const dt of terms) out[(dt.textContent ?? "").trim()] = (dt.nextElementSibling?.textContent ?? "").trim();
    return out;
  });
}

/**
 * The text a sighted person sees in `locator`: visually hidden text (the
 * screen-reader-only pattern, `display: none`, `visibility: hidden`, the
 * `hidden` attribute) is left out. Whitespace is collapsed.
 */
async function visibleText(locator: Locator): Promise<string> {
  return locator.evaluate((root) => {
    const hidden = (el: Element): boolean => {
      if (el instanceof HTMLElement && el.hidden) return true;
      const style = getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden") return true;
      const rect = el.getBoundingClientRect();
      const clipped = style.clip === "rect(0px, 0px, 0px, 0px)" || style.clipPath === "inset(50%)";
      return clipped || (style.overflow === "hidden" && rect.width <= 1 && rect.height <= 1);
    };
    const parts: string[] = [];
    const walk = (node: Node): void => {
      if (node.nodeType === Node.TEXT_NODE) {
        parts.push(node.textContent ?? "");
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE || hidden(node as Element)) return;
      parts.push(" ");
      node.childNodes.forEach(walk);
      parts.push(" ");
    };
    walk(root);
    return parts.join("").replace(/\s+/g, " ").trim();
  });
}

/** Open every collapsed "N steps" group, so each step's line is on screen. */
async function expandSteps(view: Locator): Promise<void> {
  const toggles = view.getByRole("button", { name: /^\d+ steps?$/ });
  for (const toggle of await toggles.all()) {
    if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
  }
}

/** One activity row: its visible text, its step lines (a group) and its label pills. */
type ActivityRow = { text: string; steps: string[]; pills: string[] };

async function activityRows(view: Locator): Promise<ActivityRow[]> {
  await expandSteps(view);
  const rows: ActivityRow[] = [];
  for (const row of await view.getByTestId("krell-item-tool").all()) {
    const steps: string[] = [];
    for (const step of await row.locator("ol > li").all()) steps.push(await visibleText(step));
    const pills = (await row.getByTestId("krell-label").allInnerTexts()).map((p) => p.trim());
    rows.push({ text: await visibleText(row), steps, pills });
  }
  return rows;
}

/** The conversation's top-level rows in order: what kind each is, and its text and pills. */
async function logRows(view: Locator): Promise<Array<{ testId: string; text: string; pills: string[] }>> {
  return view.getByRole("log", { name: "Conversation with Krell" }).evaluate((log) =>
    Array.from(log.querySelector("ol")?.children ?? []).map((li) => ({
      testId: li.getAttribute("data-testid") ?? "",
      text: (li.textContent ?? "").replace(/\s+/g, " ").trim(),
      pills: Array.from(li.querySelectorAll('[data-testid="krell-label"]')).map((p) => (p.textContent ?? "").trim()),
    })),
  );
}

// ---- reading what the model was sent ---------------------------------------------

/** The last turn request the scripted model answered: its history holds the whole session. */
function lastTurn(model: ScriptedModelServer): ChatRequestView {
  const answered = model.requests().filter((r) => r.kind === "chat" && r.step !== null);
  const last = answered.at(-1);
  if (!last) throw new Error("the scripted model answered no turn");
  return viewRequest(last.body as Record<string, unknown>);
}

/** A call's identity for "the same call again": its tool and its arguments with keys sorted. */
function callKey(call: Pick<SeenCall, "name" | "args">): string {
  const canonical = (value: unknown): unknown =>
    Array.isArray(value)
      ? value.map(canonical)
      : typeof value === "object" && value !== null
        ? Object.fromEntries(Object.keys(value).sort().map((key) => [key, canonical((value as Record<string, unknown>)[key])]))
        : value;
  return `${call.name} ${JSON.stringify(canonical(call.args))}`;
}

/** The outcome and code the core's audit records for a result (`AgentToolCore._audit`). */
function outcomeOf(result: Record<string, unknown>): { outcome: string; code: string } {
  const outcome =
    result.effect === "error" ? "error" : result.effect === "needs_confirm" ? "needs_confirm" : result.ok === true ? "ok" : "refused";
  return { outcome, code: typeof result.code === "string" && result.code ? result.code : outcome };
}

// ---- the session --------------------------------------------------------------

/** A typical 128k-context model's window; the scripted model enforces it when asked to. */
const CONTEXT_WINDOW = 128_000;

/** The per-turn tool cap before M39.3 raised it; a turn longer than this must not be cut off. */
const OLD_TOOL_CAP = 8;

type Replay = { scene: Scene; krell: SessionFacts };

/**
 * Seed the candles, then replay the session in order, checking each step as
 * the person would see it. `run` gets the replay once the paper arm is
 * confirmed; the scripted model is closed after it, pass or fail.
 */
async function replayFirstSession(
  journey: JourneyScope,
  options: SessionOptions,
  run: (replay: Replay) => Promise<void>,
): Promise<void> {
  const page = journey.page;
  const home = journey.workstation.homeDir;
  const seeded = seedCachedCandles(journey);
  const cachedBefore = cacheListing(home);
  const { steps, facts: krell } = firstSessionScript(options);
  const model = await startScriptedModel(steps, { contextWindow: CONTEXT_WINDOW });
  try {
    const view = page.getByTestId("krell-view");
    const scene: Scene = { page, view, model };

    // 1. The welcome, the scripted model, and Standard.
    await clickNav(page, "Krell");
    const welcome = view.getByTestId("krell-welcome");
    await expect(welcome.getByRole("heading", { name: "Welcome to Krellbot!" })).toBeVisible();
    await expect(welcome).toContainText("Krell, our AI assistant, can help you below.");
    await connectScriptedModel(page, model);
    await expect(view.getByTestId("krell-message-krell").first()).toContainText("are you a standard user or an advanced user?");
    const standard = view.getByTestId("krell-quick-replies").getByRole("button", { name: "Standard", exact: true });
    await krellAnswers(scene, () => standard.click(), SAYS.standard);
    await expect(welcome).toHaveCount(0);

    // 2. The profile questions.
    await say(scene, PERSON.goals, SAYS.askBudget);
    await say(scene, PERSON.budget, SAYS.askLossLimit);
    await say(scene, PERSON.lossLimit, SAYS.askCoins);
    await expect(view.getByTestId("krell-message-krell").filter({ hasText: SAYS.askCoins })).toContainText(
      `each entry puts ${RISK_IT_ALL_PCT}% of the paper balance to work`,
    );
    await say(scene, PERSON.coins, SAYS.pickCoins);

    // 3. Draft all three: no 4h data, so Krell offers to load it, and the person says Not now.
    await say(scene, PERSON.draft, SAYS.offerLoad);
    const load = card(view, "load_candles");
    await expect(load).toBeVisible();
    expect(await facts(load.locator("dl").first())).toEqual({ Venue: "kraken", Pair: "BTC/USD", Timeframe: MISSING_TIMEFRAME, Candles: "500" });
    await krellAnswers(scene, () => load.getByRole("button", { name: "Not now", exact: true }).click(), SAYS.results);
    await expect(load.getByRole("status")).toHaveText("Not now. Nothing ran.");
    await expect(view.getByTestId("krell-item-decision").filter({ hasText: "You chose Not now for loading price data." })).toBeVisible();

    // Nothing was fetched: no new cache file, the seeded ones unchanged, and no off-loopback attempt.
    expect(cacheListing(home)).toEqual(cachedBefore);
    expect(existsSync(join(home, cacheFile("XXBTZUSD", MISSING_TIMEFRAME)))).toBe(false);
    for (const market of MARKETS) expect(sha256(join(home, cacheFile(market.symbol)))).toBe(seeded.get(market.symbol));
    journey.assertGuards();

    // 4. The paper arm the person confirms: exactly the params Krell sent, inside the person's limits.
    expect(krell.armed, "Krell offered a paper arm").not.toBeNull();
    const offered = krell.armed!;
    const arm = card(view, "paper_arm");
    await expect(arm).toBeVisible();
    const [paramsList, limitsList] = await arm.locator("dl").all();
    expect(await facts(paramsList)).toEqual({
      Strategy: String(offered.params.revision_id),
      Venue: "kraken",
      "Paper balance": PAPER_BALANCE,
      "Daily loss limit (%)": DAILY_LOSS_LIMIT_PCT,
    });
    // Details, opened: the raw parameters that will run, exactly as Krell sent them.
    const details = arm.locator("details");
    await details.locator("summary").click();
    await expect(details).toHaveAttribute("open", "");
    expect(await facts(details.locator("dl"))).toEqual(
      Object.fromEntries(Object.entries(offered.params).map(([name, value]) => [name, exactValue(value)])),
    );
    const limits = await facts(limitsList);
    expect(limits["Daily loss limit required"]).toBe("yes");
    expect(Number(PAPER_BALANCE)).toBeLessThanOrEqual(Number(limits["Largest paper balance"]));
    expect(Number(limits["Most risk per trade (%)"])).toBe(krell.riskCap);
    expect(Number(limits["Agent arms running at once"])).toBeGreaterThanOrEqual(1);
    await krellAnswers(scene, () => arm.getByRole("button", { name: "Confirm", exact: true }).click(), SAYS.armed);
    await expect(arm.getByRole("status")).toHaveText("Confirmed. Krellbot ran it once, exactly as shown.");
    model.assertScriptDone();

    await run({ scene, krell });
  } finally {
    await test.info().attach("scripted-model-requests", {
      body: JSON.stringify(model.requests(), null, 2),
      contentType: "application/json",
    });
    await model.close();
  }
}

// ---- J9.1 ------------------------------------------------------------------------

test("J9.1 The owner's first session replays end to end: profile, three drafts and backtests in one turn, and a confirmed paper arm inside the person's limits", async ({
  journey,
}) => {
  await replayFirstSession(journey, {}, async ({ scene, krell }) => {
    const { page, view, model } = scene;
    const home = journey.workstation.homeDir;
    const offered = krell.armed!;

    const config = JSON.parse(readFileSync(join(home, "config.json"), "utf8")) as { armed: Array<Record<string, unknown>> };
    expect(config.armed, "exactly one paper strategy is armed").toHaveLength(1);
    expect(config.armed[0]).toMatchObject({
      venue: "kraken",
      mode: "paper",
      pack_id: expect.any(String),
    });
    expect(Number(config.armed[0].starting_cash)).toBe(Number(PAPER_BALANCE));
    expect(Number(config.armed[0].daily_loss_limit_pct)).toBe(Number(DAILY_LOSS_LIMIT_PCT));
    expect(Number(config.armed[0].cap), "the armed record carries the person's risk it all").toBe(RISK_IT_ALL_PCT);
    // The armed record is the revision the card offered: its pack is that draft's pack.
    const offeredDraft = seenCalls(lastTurn(model)).find(
      (call) => call.name === "draft" && (call.result?.result as { revision_id?: string } | undefined)?.revision_id === offered.params.revision_id,
    );
    expect(offeredDraft, "the card offered a revision Krell drafted").toBeDefined();
    const offeredPack = (offeredDraft!.result!.result as { pack: { id: string; version: string; markets: Array<{ pair: string }> } }).pack;
    expect(config.armed[0]).toMatchObject({ pack_id: offeredPack.id, pack_version: offeredPack.version, pair: offeredPack.markets[0].pair });

    // ---- what the engine sent the model, over the whole session ----
    const session = lastTurn(model);
    const calls = seenCalls(session);
    const results = calls.map((call) => call.result);
    expect(results.every((r) => r !== null), "every call Krell made was answered").toBe(true);
    // No turn was cut off mid-task: no call hit the tool budget, and no turn ended on an error. The turn after
    // Not now makes 11 counted calls, more than the old cap of 8, so a cap that crept back down would cut it short.
    for (const call of calls) expect(call.result?.code, `${call.name}`).not.toBe("agent_tool_cap_reached");
    const perTurn = new Map<number, number>();
    for (const call of calls) perTurn.set(call.turn, (perTurn.get(call.turn) ?? 0) + 1);
    expect(Math.max(...perTurn.values()), "the busiest turn made more counted calls than the old cap").toBeGreaterThan(OLD_TOOL_CAP);
    await expect(view.getByTestId("krell-item-error")).toHaveCount(0);
    // No refused call was sent again: the one refusal is the 4h snapshot, and nothing repeated it. The engine's
    // repeat guard has its own Python tests (M39.3); this checks that the script's history is free of repeats.
    const refused = calls.filter((call) => call.result?.effect === "refused");
    expect(refused.map(callKey)).toEqual([callKey({ name: "market_snapshot", args: { venue: "kraken", pair: "BTC/USD", timeframe: MISSING_TIMEFRAME, bars: 5 } })]);
    for (const first of refused) {
      const again = calls.filter((call) => call !== first && callKey(call) === callKey(first));
      expect(again, `${callKey(first)} was refused and sent again`).toEqual([]);
    }
    expect(calls.some((call) => call.result?.code === "agent_repeat_refused")).toBe(false);
    // Three drafts in one turn, no format error.
    const drafts = calls.filter((call) => call.name === "draft");
    expect(drafts).toHaveLength(3);
    expect(new Set(drafts.map((call) => call.turn)).size).toBe(1);
    for (const draft of drafts) {
      expect(draft.result).toMatchObject({ ok: true, result: { runnable: true, errors: [], state: "validated" } });
    }
    const backtests = calls.filter((call) => call.name === "backtest");
    expect(backtests).toHaveLength(3);
    expect(backtests.every((call) => call.turn === drafts[0].turn)).toBe(true);

    // ---- activity reads as plain lines ----
    const rows = await activityRows(view);
    const lines = rows.map((row) => (row.steps.length ? row.steps : [row.text]));
    expect(rows).toHaveLength(9);
    expect(lines[0]).toEqual(["Saved your profile"]);
    expect(lines[1]).toEqual(["Saved your profile"]);
    expect(lines[2]).toEqual(["Checked your workspace: 0 drafts, 0 armed strategies", "Saved your profile"]);
    // The outcome first; `visibleText` puts a space at each element edge, so the colon may follow one.
    expect(rows[3].text).toMatch(/^Refused ?: No price data for BTC\/USD 4h yet .*load_candles.* market_snapshot_not_found$/);
    expect(rows[4].text).toBe("Asked before loading price data");
    // After Not now: the cached prices and the workspace check, then (after Krell's next words) the drafts and backtests.
    expect(lines[5]).toEqual([...MARKETS.map((m) => `Loaded ${m.pair} 1h prices`), "Checked your workspace: 0 drafts, 0 armed strategies"]);
    expect(lines[6]).toEqual([...MARKETS.map((m) => `Drafted '${m.label}'`), ...MARKETS.map(() => "Ran a backtest on past data")]);
    expect(rows[6].pills).toEqual(["Simulated"]);
    expect(rows[7].text).toBe("Asked before arming on paper Paper");
    expect(rows[8].text).toContain("Armed on paper");
    // Every line is plain, the Armed card's included (M39.24); J9.2 also checks what a screen reader hears.
    for (const row of rows) {
      expect(row.text, "an activity line reads like a raw tool record").not.toMatch(/Tool:|outcome:/i);
    }

    // ---- every backtest number on screen sits under a Simulated label from the tool results ----
    for (const run of backtests) expect(run.result?.labels).toEqual(["simulated"]);
    const numbers = MARKETS.map((m) => backtestLine(m, krell));
    const log = await logRows(view);
    const quoting = log.flatMap((row, index) => (numbers.some((n) => row.text.includes(n)) ? [index] : []));
    expect(quoting, "one message quotes the backtest numbers").toHaveLength(1);
    const message = log[quoting[0]];
    expect(message.testId).toBe("krell-message-krell");
    for (const line of numbers) expect(message.text).toContain(line);
    const above = log[quoting[0] - 1];
    expect(above.testId, "the numbers sit right under the backtests' activity").toBe("krell-item-tool");
    expect(above.pills).toContain("Simulated");

    // ---- Operations → Agent activity lists every call ----
    // Every call except the two that only change the screen, which are listed only when the loop refuses them.
    // A saved profile reads "Saved your profile"; every other row shows its tool's name.
    const screenOnly = new Set(["suggest_replies", "highlight"]);
    const listedAs = (tool: string, result: Record<string, unknown>) => {
      const { outcome, code } = outcomeOf(result);
      return { tool: tool === "set_profile" && outcome === "ok" ? "Saved your profile" : tool, outcome, code };
    };
    const [confirmed] = confirmedResults(session).filter((r) => r.tool === "paper_arm");
    const expected = [
      ...calls.filter((call) => !screenOnly.has(call.name)).map((call) => listedAs(call.name, call.result!)),
      listedAs("paper_arm", confirmed.result),
    ];
    const profileCalls = calls.filter((call) => call.name === "set_profile").length;
    expect(profileCalls, "the session saves the person's profile").toBeGreaterThan(0);
    expect(expected.filter((row) => row.tool === "Saved your profile"), "each profile call is saved and listed in plain words").toHaveLength(profileCalls);
    expect(expected.at(-1)).toMatchObject({ tool: "paper_arm", outcome: "ok" });
    await clickNav(page, "Operations");
    const panel = page.getByTestId("ops-agent-activity-panel");
    const toggle = page.getByTestId("ops-agent-activity-panel-toggle");
    if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
    const activity = panel.getByTestId("operations-agent-activity-row");
    await expect(activity).toHaveCount(expected.length);
    const listed = await activity.evaluateAll((trs) =>
      trs.map((tr) => {
        const cells = Array.from(tr.querySelectorAll("td")).map((td) => (td.textContent ?? "").trim());
        return { actor: cells[1], tool: cells[2], outcome: cells[3], code: cells[4] };
      }),
    );
    expect(listed.every((row) => row.actor === "krell")).toBe(true);
    expect(listed.reverse().map(({ tool, outcome, code }) => ({ tool, outcome, code }))).toEqual(expected);

    journey.assertGuards();
  });
});

// ---- J9.2 ------------------------------------------------------------------------

test("J9.2 The Armed card after a confirmed paper arm reads as a plain line, with no Tool: or outcome: label", async ({
  journey,
}) => {
  const page = journey.page;
  const model = await startScriptedModel(armOnlyScript());
  try {
    const view = page.getByTestId("krell-view");
    const scene: Scene = { page, view, model };
    await connectScriptedModel(page, model);
    await say(scene, ARM_ONLY.ask, "Drafted. Press Confirm to put it on paper.");
    const arm = card(view, "paper_arm");
    await krellAnswers(scene, () => arm.getByRole("button", { name: "Confirm", exact: true }).click(), SAYS.armed);
    model.assertScriptDone();

    // Preconditions: the arm happened and the Armed card is on screen.
    const config = JSON.parse(readFileSync(join(journey.workstation.homeDir, "config.json"), "utf8")) as { armed: unknown[] };
    expect(config.armed, "exactly one paper strategy is armed").toHaveLength(1);
    const armed = view.getByTestId("krell-item-tool").filter({ hasText: "Armed on paper" });
    await expect(armed).toHaveCount(1);
    expect(await visibleText(armed)).toContain("Armed on paper");

    // What a sighted person reads, and what a screen reader hears (the ARIA snapshot includes the
    // screen-reader-only ", outcome: " text the visible text leaves out).
    expect(await visibleText(armed), "the Armed card reads like a raw tool record").not.toMatch(/Tool:|outcome:/i);
    expect(await armed.ariaSnapshot(), "a screen reader hears a raw tool record").not.toMatch(/Tool:|outcome:/i);
  } finally {
    await model.close();
  }
});

// ---- J9.3 ------------------------------------------------------------------------

test("J9.3 The same session fits a real model: no request outgrows its 128,000-token context window, and Krell's token budget has room left after it", async ({
  journey,
}) => {
  // Backtest results reach the model bounded (M39.22): metrics, labels and ids, never the per-bar trace. The
  // scripted model refuses any request over the window as a real provider would, so the replay finishing at all
  // means every request fit; the sizes are checked again here from what the model was sent.
  await replayFirstSession(journey, { contextWindow: CONTEXT_WINDOW }, async ({ scene }) => {
    const { page, model } = scene;
    const answered = model.requests().filter((r) => r.kind === "chat" && r.step !== null);
    const sizes = answered.map((r) => promptTokens(viewRequest(r.body as Record<string, unknown>)));
    expect(sizes.length).toBeGreaterThan(0);
    expect(Math.max(...sizes), "the biggest request, in the scripted model's estimate").toBeLessThanOrEqual(CONTEXT_WINDOW);

    // The budget lives in Settings → Usage since M39.8, as "<used> of <limit> tokens" for this conversation; what
    // is left is the limit less the used count, both as the screen shows them.
    await clickNav(page, "Settings");
    await page.getByTestId("settings-nav-usage").click();
    const budget = page.getByTestId("settings-section-usage").getByTestId("krell-budget");
    await expect(budget).toBeVisible();
    await expect(budget).not.toContainText("Token budget reached");
    const conversation = await budget.getByRole("meter", { name: /^This conversation: / }).getAttribute("aria-label");
    const shown = /^This conversation: (.+) of (.+) tokens$/.exec(conversation ?? "");
    expect(shown, `the conversation's budget line: ${conversation}`).not.toBeNull();
    const [used, limit] = [shown![1], shown![2]].map((n) => Number(n.replace(/\D/g, "")));
    expect(used, "the session's reported tokens count toward the budget").toBeGreaterThan(0);
    expect(limit - used, "the budget has room left after the session").toBeGreaterThan(0);
  });
});
