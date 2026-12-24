import { act, cleanup, configure, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";
import { WalletResearch } from "./WalletResearch";

vi.mock("../../session", () => ({ getCsrf: () => "wallet-csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); localStorage.clear(); });
// Waits poll the page and no test reads a clock, but a role query over a whole panel can take over a second on a
// loaded machine, and a table of cases mounts the panel many times. Longer limits keep load from failing a test.
configure({ asyncUtilTimeout: 4000 });
vi.setConfig({ testTimeout: 30_000 });

// Shapes copied from the workstation's own replies: the e2e seed (tests/test_wallet_copy.py's read_book and two saved
// trades) run through wallet_research.change and wallet_copy.experiment on main.
const ROUTE = "/api/v1/prediction-wallets";
const ADDRESS = "0x" + "a".repeat(40);
const TYPED = "0x" + "A".repeat(40);
const NOW = 1_796_256_000_000;
const SEEN = NOW + 4000;
const HISTORY = "e3".repeat(32);
const OTHER = { asset: "789", side: "BUY", conditionId: "0x" + "bb".repeat(32), transactionHash: "0x" + "ee".repeat(32),
  size: "5", price: "0.55", timestamp: NOW / 1000 + 2, first_seen_ms: SEEN, sha256: "e7".repeat(32) };
const TRADED = { ...OTHER, conditionId: "0x" + "af".repeat(32), price: "0.62", timestamp: NOW / 1000 + 1, sha256: "34".repeat(32) };
type Trade = typeof OTHER;
const refreshed = (trades: Trade[] = [OTHER, TRADED], extra = {}) => ({ address: ADDRESS, last_read_ms: SEEN,
  received: trades.length, trades, history_sha256: HISTORY, ...extra });
const tracked = { address: ADDRESS, last_read_ms: null, received: 0, trades: [], history_sha256: "11".repeat(32) };
type Body = Record<string, unknown>;

/** What wallet_copy.experiment answers for the two saved trades: one fill at the later book, one other contract. */
function experiment(query: Body) {
  const { address: _, ...settings } = query;
  const eligible = (t: Trade) => Math.max(t.timestamp * 1000 + 999, query.timing === "observed" ? t.first_seen_ms : 0)
    + Number(query.delay_seconds) * 1000;
  const base = (t: Trade) => ({ trade_sha256: t.sha256, side: t.side, source_price: t.price, source_quantity: t.size,
    source_ms: t.timestamp * 1000, first_seen_ms: t.first_seen_ms, eligible_ms: eligible(t) });
  return {
    ...settings, basis: "paper_copy_v1", cash_currency: "pUSD", recording_sha256: "10".repeat(32),
    label: "Simulated paper copy at recorded books. This is not market performance or advice.",
    visibility: query.timing === "observed" ? "first_local_read" : "assumed_end_of_source_second",
    receipts: [
      { ...base(TRADED), status: "filled", filled: "5", fee: "0.0589", leg: "yes", book_ms: NOW + 14990,
        source: "Polymarket public data", requested: "5", limit_price: "0.63", cash_change: "-3.1589",
        fills: [{ fee: "0.0589", native_price: "0.62", price: "0.62", quantity: "5" }],
        fee_model: "polymarket-usdc-taker-v1", reason: null },
      { ...base(OTHER), status: "skipped", filled: "0", fee: "0", leg: null, book_ms: null, reason: "different_condition" },
    ],
    cash: "96.8411", fees: "0.0589",
    position: { cost_basis: "3.1", fees: "0.0589", leg: "yes", lifecycle: "open",
      market: "event_contract:polymarket:production:123", observed_ms: NOW + 15000, payout: "0", quantity: "5",
      realized_pnl: "0", settled_quantity: "0", status: "open" },
    result_sha256: "48".repeat(32),
  };
}

const refusal = (status: number, code: string, message: string) =>
  Response.json({ error: { code, message } }, { status, headers: { "Cache-Control": "no-store" } });

type Request = { path: string; method: string; body?: Body; init: RequestInit };
/** main's two wallet routes over a saved list. `answer` replaces a reply; a promise holds it back. */
function workstation(start: object[], answer?: (request: Request) => Response | Promise<Response> | undefined) {
  let wallets = start;
  const requests: Request[] = [];
  const signals: AbortSignal[] = [];
  const fetch = vi.fn(async (path: string, init: RequestInit = {}) => {
    const request = { path, method: init.method ?? "GET", init, body: init.body ? JSON.parse(String(init.body)) : undefined };
    // Markets reads its own catalogue on mount. It stays loading here.
    if (!path.startsWith(ROUTE)) return new Promise<Response>(() => {});
    requests.push(request);
    if (init.signal) signals.push(init.signal);
    const replaced = answer?.(request);
    if (replaced) return replaced;
    if (path.endsWith("/copy")) return Response.json(experiment(request.body as Body));
    const action = request.body?.action;
    if (action === "track") wallets = [tracked];
    if (action === "refresh") wallets = [refreshed()];
    if (action === "remove") wallets = [];
    return Response.json({ version: 1, wallets });
  });
  vi.stubGlobal("fetch", fetch);
  return { requests, signals };
}

function defer() {
  let release!: (response: Response) => void;
  const held = new Promise<Response>(resolve => { release = resolve; });
  return { held, release };
}

async function open(market = "123") {
  const view = render(<WalletResearch market={market} />);
  const panel = within(screen.getByRole("region", { name: "Wallet research" }));
  fireEvent.click(panel.getByRole("button", { name: "Open wallet research" }));
  await panel.findByRole("button", { name: "Reload saved wallets" });
  return { panel, view };
}

async function replay(panel: ReturnType<typeof within>) {
  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  return panel.findByRole("region", { name: "Simulated copy · market 123" });
}

it("reads nothing until asked, then tracks, refreshes and removes an address it sends only in a local POST body", async () => {
  const { requests } = workstation([]);
  render(<WalletResearch market="" />);
  const panel = within(screen.getByRole("region", { name: "Wallet research" }));
  expect(requests).toEqual([]);
  fireEvent.click(panel.getByRole("button", { name: "Open wallet research" }));
  await panel.findByText("No tracked addresses.");

  fireEvent.change(panel.getByLabelText("Public proxy address"), { target: { value: " " + TYPED + " " } });
  fireEvent.click(panel.getByRole("button", { name: "Track locally" }));
  const heading = await panel.findByRole("heading", { name: ADDRESS });
  expect(document.activeElement).toBe(heading);
  expect(panel.getByText("Never refreshed")).toBeDefined();
  expect((panel.getByLabelText("Public proxy address") as HTMLInputElement).value).toBe("");

  fireEvent.click(panel.getByRole("button", { name: "Refresh public trades" }));
  await panel.findByText("Refresh finished: 2 trades received, 2 trades kept for this address in total.");
  expect(panel.getByText("2 of at most 100")).toBeDefined();
  expect(panel.getByText("2 of at most 500")).toBeDefined();

  const remove = panel.getByRole("button", { name: "Remove address" });
  fireEvent.click(remove);
  expect(remove.getAttribute("aria-expanded")).toBe("true");
  fireEvent.click(panel.getByRole("button", { name: "Cancel" }));
  expect(panel.queryByRole("button", { name: "Confirm removal" })).toBeNull();
  fireEvent.click(remove);
  expect(requests).toHaveLength(3);
  fireEvent.click(panel.getByRole("button", { name: "Confirm removal" }));
  await panel.findByText("No tracked addresses.");
  expect(panel.getByRole("status").textContent).toBe("Removed the address and its saved trades from this computer.");
  expect(document.activeElement).toBe(panel.getByRole("heading", { name: "Polymarket wallet research" }));

  expect(requests.map(r => [r.method, r.path, r.body])).toEqual([
    ["GET", ROUTE, undefined],
    ["POST", ROUTE, { action: "track", address: TYPED }],
    ["POST", ROUTE, { action: "refresh", address: ADDRESS }],
    ["POST", ROUTE, { action: "remove", address: ADDRESS }],
  ]);
  for (const { init, method } of requests) {
    expect([init.cache, init.credentials, init.redirect]).toEqual(["no-store", "same-origin", "error"]);
    if (method === "POST") expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("wallet-csrf");
  }
  expect(window.location.href).not.toMatch(/0x[0-9a-f]{40}/i);
  expect(localStorage.length + sessionStorage.length).toBe(0);
});

it("shows each refusal in the workstation's fixed message, takes focus and keeps the saved history", async () => {
  const cases: [string, (request: Request) => Response | undefined][] = [
    ["Wait 15 seconds between refreshes of one address.",
      r => r.body?.action === "refresh" ? refusal(409, "wallet_refresh_too_soon", "Wait 15 seconds between refreshes of one address.") : undefined],
    ["Refresh requires public provider data.",
      r => r.body?.action === "refresh" ? refusal(403, "prediction_offline", "Refresh requires public provider data.") : undefined],
    ["Polymarket returned trades that could not be checked. Nothing was saved.",
      r => r.body?.action === "refresh" ? refusal(502, "wallet_bad_response", "Polymarket returned trades that could not be checked. Nothing was saved.") : undefined],
    ["Tailscale sessions are read-only. Change this in Settings from a local session on this computer.",
      r => r.method === "POST" ? Response.json({ code: "remote_read_only", ok: false, effect: "refused",
        message: "Tailscale sessions are read-only. Change this in Settings from a local session on this computer." }, { status: 403 }) : undefined],
    ["Reconnect to the workstation and try again.",
      r => r.method === "POST" ? Response.json({ detail: "csrf required" }, { status: 403 }) : undefined],
  ];
  for (const [text, answer] of cases) {
    workstation([refreshed()], answer);
    const { panel } = await open();
    const refresh = panel.getByRole("button", { name: "Refresh public trades" });
    refresh.focus();
    fireEvent.click(refresh);
    const alert = await panel.findByRole("alert");
    expect(alert.textContent).toBe(text);
    expect(document.activeElement).toBe(alert);
    expect(panel.getByText("2 of at most 500")).toBeDefined();
    cleanup();
  }

  for (const [code, text] of [["wallet_history_changed", "The wallet history changed. Read it again."],
    ["wallet_copy_busy", "Another copy experiment is still running."]]) {
    workstation([refreshed()], r => r.path.endsWith("/copy") ? refusal(409, code, text) : undefined);
    const { panel } = await open();
    fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
    expect((await panel.findByRole("alert")).textContent).toBe(text);
    expect(panel.queryByRole("region", { name: /Simulated copy/ })).toBeNull();
    cleanup();
  }

  // A history that can no longer be read is not shown from an earlier read.
  let reads = 0;
  workstation([refreshed()], r => r.method === "GET" && reads++ > 0
    ? refusal(503, "wallet_history_unreadable", "The saved wallet history could not be read.") : undefined);
  const { panel } = await open();
  fireEvent.click(panel.getByRole("button", { name: "Reload saved wallets" }));
  expect((await panel.findByRole("alert")).textContent).toBe("The saved wallet history could not be read.");
  expect(panel.queryByRole("heading", { name: ADDRESS })).toBeNull();
});

it("says one neutral sentence for an answer it cannot use, and never names the wallet as the cause", async () => {
  const unusable = "The workstation's answer could not be used, so nothing from it is shown. Reload saved wallets to see what was saved.";
  const cases: ((request: Request) => Response | undefined)[] = [
    r => r.body?.action === "refresh" ? new Response("<html>proxy error</html>", { status: 502 }) : undefined,
    r => r.body?.action === "refresh" ? new Response("not json") : undefined,
    r => r.body?.action === "refresh" ? Response.json({ version: 2, wallets: [] }) : undefined,
    // A refresh answered with the address still unread did not do what was asked.
    r => r.body?.action === "refresh" ? Response.json({ version: 1, wallets: [tracked] }) : undefined,
  ];
  for (const answer of cases) {
    workstation([refreshed()], answer);
    const { panel } = await open();
    fireEvent.click(panel.getByRole("button", { name: "Refresh public trades" }));
    expect((await panel.findByRole("alert")).textContent).toBe(unusable);
    cleanup();
  }
  workstation([refreshed()], r => r.path.endsWith("/copy") ? Promise.reject(new TypeError("offline")) : undefined);
  const { panel } = await open();
  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  expect((await panel.findByRole("alert")).textContent)
    .toBe("The workstation did not answer, so no result is shown. Check that it is running, then replay again.");
});

it("keeps keyboard focus on a busy button, ignores a second press and announces progress in one mounted region", async () => {
  const read = defer();
  const copy = defer();
  const { requests } = workstation([refreshed()], r => r.method === "GET" ? read.held : r.path.endsWith("/copy") ? copy.held : undefined);
  render(<WalletResearch market="123" />);
  const panel = within(screen.getByRole("region", { name: "Wallet research" }));
  const status = panel.getByRole("status");
  expect(status.textContent).toBe("");
  const opener = panel.getByRole("button", { name: "Open wallet research" });
  opener.focus();
  fireEvent.click(opener);
  fireEvent.click(opener);
  expect(requests).toHaveLength(1);
  expect([opener.hasAttribute("disabled"), opener.getAttribute("aria-disabled")]).toEqual([false, "true"]);
  expect(document.activeElement).toBe(opener);
  expect(panel.getByRole("status")).toBe(status);
  expect(status.textContent).toBe("Reading the wallets saved on this computer…");
  await act(async () => read.release(Response.json({ version: 1, wallets: [refreshed()] })));
  expect(status.textContent).toBe("Read 1 saved address from this computer.");
  expect(document.activeElement).toBe(opener);

  const run = panel.getByRole("button", { name: "Replay paper copy" });
  run.focus();
  fireEvent.click(run);
  fireEvent.click(run);
  expect(requests.filter(r => r.path.endsWith("/copy"))).toHaveLength(1);
  expect([run.hasAttribute("disabled"), run.getAttribute("aria-disabled")]).toEqual([false, "true"]);
  expect(document.activeElement).toBe(run);
  const progress = panel.getAllByRole("status");
  expect(progress.map(region => region.textContent)).toEqual(["Read 1 saved address from this computer.",
    "Replaying the saved trades at recorded books. Hundreds of fills can take several seconds."]);
  await act(async () => copy.release(Response.json(experiment(requests[1].body as Body))));
  const heading = panel.getByRole("heading", { name: "Simulated copy · market 123" });
  expect(document.activeElement).toBe(heading);
  expect(panel.getAllByRole("status").map(region => region.textContent)).toEqual(["Read 1 saved address from this computer.", ""]);
});

it("shows a skipped trade with its reason, never as a zero fill, keeps amounts as sent and names each time's clock", async () => {
  const { requests } = workstation([refreshed()]);
  const { panel } = await open();
  const trades = within(panel.getByText("Observed trades (2)").closest("details") as HTMLElement);
  expect(trades.getByText("Trade time 2026-12-03 00:00:01 UTC by Polymarket's clock")).toBeDefined();
  expect(trades.getAllByText("First seen 2026-12-03 00:00:04.000 UTC by this computer's clock")).toHaveLength(2);
  expect(panel.getByText("2026-12-03 00:00:04.000 UTC")).toBeDefined();

  const result = within(await replay(panel));
  expect(requests.at(-1)?.body).toEqual({ address: ADDRESS, history_sha256: HISTORY, market_id: "123", timing: "observed",
    capital: 100, fraction_percent: 100, delay_seconds: 1, limit_cents: 1 });
  const [fill, skip] = result.getAllByRole("listitem").filter(item => item.parentElement?.classList.contains("wallet-rows"));
  expect(skip.textContent).toContain("BUY · outcome unknown · Skipped");
  expect(skip.textContent).toContain("This trade was on a different contract.");
  expect(skip.textContent).not.toMatch(/filled|fee 0|Book captured/);
  expect(fill.textContent).toContain("BUY YES · Simulated fill");
  expect(fill.textContent).toContain("Source trade 5 at 0.62 · 2026-12-03 00:00:01 UTC by Polymarket's clock");
  expect(fill.textContent).toContain("Eligible from 2026-12-03 00:00:05.000 UTC");
  expect(fill.textContent).toContain("Book captured 2026-12-03 00:00:14.990 UTC by this computer's clock");
  expect(fill.textContent).toContain("Simulated 5 of 5 filled · fee 0.0589 pUSD");
  expect(fill.textContent).toContain("5 at 0.62 · fee 0.0589 pUSD");
  expect(result.getByText("2 saved trades: 1 filled · 0 partly filled · 1 skipped.", { exact: false })).toBeDefined();
  expect(result.getByText("96.8411 pUSD")).toBeDefined();
  expect(result.getByText("5 YES")).toBeDefined();
  expect(result.getByText(/Not market performance or advice\. No order was placed, suggested or signed/)).toBeDefined();
  // The open contracts' cost basis and realized result are not shown as a performance figure.
  expect(result.queryByText(/3\.1\b|realized|P&L|return/i)).toBeNull();
  fireEvent.click(result.getByText("Evidence fingerprints"));
  expect(result.getByText(HISTORY)).toBeDefined();
  expect(result.getByText("48".repeat(32))).toBeDefined();

  fireEvent.change(panel.getByLabelText("Trade visibility"), { target: { value: "historical" } });
  expect(panel.queryByRole("region", { name: /Simulated copy/ })).toBeNull();
  expect(panel.getByText(/Assumes each trade was known when its second ended/)).toBeDefined();
  const assumed = within(await replay(panel));
  expect(assumed.getByText(/Assumed: each trade counted from the end of its second/)).toBeDefined();
});

it("refuses a result whose timing, eligibility or receipts contradict the request", async () => {
  const changes: ((result: ReturnType<typeof experiment>) => void)[] = [
    r => { r.visibility = "assumed_end_of_source_second"; },
    r => { r.receipts[0].eligible_ms -= 1; },
    r => { r.receipts[0].book_ms = r.receipts[0].eligible_ms; },
    r => { r.receipts.pop(); },
    r => { r.receipts[1].filled = "0.5"; },
    r => { r.receipts[1].reason = "skill"; },
    r => { Object.assign(r, { history_sha256: "ff".repeat(32) }); },
  ];
  for (const change of changes) {
    workstation([refreshed()], r => {
      if (!r.path.endsWith("/copy")) return undefined;
      const result = experiment(r.body as Body);
      change(result);
      return Response.json(result);
    });
    const { panel } = await open();
    fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
    expect((await panel.findByRole("alert")).textContent)
      .toBe("The workstation's answer could not be used, so no result is shown. Replay again.");
    expect(panel.queryByRole("region", { name: /Simulated copy/ })).toBeNull();
    cleanup();
  }
});

it("drops a late result after the market, the settings or the wallet history change, and when the panel closes", async () => {
  let held = defer();
  const { signals, requests } = workstation([refreshed()], r => r.path.endsWith("/copy") ? held.held : undefined);
  const { panel, view } = await open();
  const late = async () => {
    const result = experiment(requests.filter(r => r.path.endsWith("/copy")).at(-1)?.body as Body);
    await act(async () => held.release(Response.json(result)));
    held = defer();
  };

  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  view.rerender(<WalletResearch market="124" />);
  expect(signals.at(-1)?.aborted).toBe(true);
  expect((panel.getByLabelText("Polymarket market ID") as HTMLInputElement).value).toBe("124");
  await late();
  expect(panel.queryByRole("region", { name: /Simulated copy/ })).toBeNull();

  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  fireEvent.change(panel.getByLabelText("Paper capital (pUSD)"), { target: { value: "50" } });
  expect(signals.at(-1)?.aborted).toBe(true);
  await late();
  expect(panel.queryByRole("region", { name: /Simulated copy/ })).toBeNull();

  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  fireEvent.click(panel.getByRole("button", { name: "Refresh public trades" }));
  await panel.findByText(/Refresh finished/);
  // The same saved trades keep the experiment. A new history would have dropped it, as the market change did.
  await late();
  expect(await panel.findByRole("region", { name: "Simulated copy · market 124" })).toBeDefined();

  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  const copy = signals.at(-1);
  view.unmount();
  expect(copy?.aborted).toBe(true);
  await late();
});

it("drops the experiment of a wallet whose saved trades change", async () => {
  const held = defer();
  const { signals, requests } = workstation([refreshed([TRADED])], r => r.path.endsWith("/copy") ? held.held : undefined);
  const { panel } = await open();
  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  // The fake's refresh saves a second trade under the same digest, so give the new history its own.
  workstation([refreshed([OTHER, TRADED], { history_sha256: "22".repeat(32) })]);
  fireEvent.click(panel.getByRole("button", { name: "Reload saved wallets" }));
  await panel.findByText("Observed trades (2)");
  expect(signals.at(-1)?.aborted).toBe(true);
  await act(async () => held.release(Response.json(experiment(requests.at(-1)?.body as Body))));
  expect(panel.queryByRole("region", { name: /Simulated copy/ })).toBeNull();
});

it("states each coverage limit of a saved history and pages through its trades", async () => {
  const many = Array.from({ length: 500 }, (_, i) => ({ ...TRADED, sha256: i.toString(16).padStart(64, "0"),
    timestamp: NOW / 1000 - i }));
  workstation([{ ...refreshed(many), received: 100 }]);
  const { panel } = await open();
  expect(panel.getByText(/returned 100 trades, the most one refresh reads/)).toBeDefined();
  expect(panel.getByText(/keeps the newest 500 trades of an address, so older ones may have been dropped/)).toBeDefined();
  fireEvent.click(panel.getByText("Observed trades (500)"));
  const range = panel.getByText("Trades 1–10 of 500");
  fireEvent.click(panel.getByRole("button", { name: "Next trades" }));
  expect(range.textContent).toBe("Trades 11–20 of 500");
  expect(document.activeElement).toBe(range);
});

it("mounts in Markets without a read and fills in only a valid open Polymarket contract", async () => {
  for (const [search, filled] of [["?view=markets&provider=polymarket&market=123", "123"],
    ["?view=markets&provider=polymarket&market=12a", ""], ["?view=markets&provider=kalshi&market=123", ""]]) {
    window.history.replaceState({}, "", "/" + search);
    const { requests } = workstation([refreshed()]);
    render(<MarketsView />);
    const panel = within(screen.getByRole("region", { name: "Wallet research" }));
    // Let Markets run its mount effects and reads first.
    await act(async () => {});
    expect(requests).toEqual([]);
    fireEvent.click(panel.getByRole("button", { name: "Open wallet research" }));
    expect(((await panel.findByLabelText("Polymarket market ID")) as HTMLInputElement).value).toBe(filled);
    cleanup();
  }
});

it("returns focus to Remove address when the removal is cancelled", async () => {
  workstation([refreshed()]);
  const { panel } = await open();
  const remove = panel.getByRole("button", { name: "Remove address" });
  fireEvent.click(remove);
  const cancel = panel.getByRole("button", { name: "Cancel" });
  cancel.focus();
  fireEvent.click(cancel);
  expect(panel.queryByRole("button", { name: "Confirm removal" })).toBeNull();
  expect(document.activeElement).toBe(remove);
});

it("keeps typed experiment settings across a new saved history and another open contract, and drops only the result", async () => {
  const NEW = "22".repeat(32);
  let held: ReturnType<typeof defer> | undefined;
  const { signals, requests } = workstation([refreshed()], r => {
    // A refresh that saves more trades answers with a new history digest.
    if (r.body?.action === "refresh") return Response.json({ version: 1, wallets: [refreshed(undefined, { history_sha256: NEW })] });
    return r.path.endsWith("/copy") ? held?.held : undefined;
  });
  const copies = () => requests.flatMap((r, i) => r.path.endsWith("/copy") ? [{ body: r.body as Body, signal: signals[i] }] : []);
  const { panel, view } = await open();
  const typed = [["Polymarket market ID", "777"], ["Trade visibility", "historical"], ["Paper capital (pUSD)", "50"],
    ["Share of each trade (%)", "40"], ["Added delay (seconds)", "3"], ["Worse price allowed (cents)", "2"]];
  const field = (label: string) => panel.getByLabelText(label) as HTMLInputElement;
  const values = () => typed.map(([label]) => field(label).value);
  for (const [label, value] of typed) fireEvent.change(field(label), { target: { value } });
  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  await panel.findByRole("region", { name: "Simulated copy · market 777" });

  held = defer();
  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  fireEvent.click(panel.getByRole("button", { name: "Refresh public trades" }));
  await panel.findByText(/Refresh finished/);
  expect(copies().at(-1)?.signal.aborted).toBe(true);
  expect(panel.queryByRole("region", { name: /Simulated copy/ })).toBeNull();
  expect(values()).toEqual(typed.map(([, value]) => value));
  await act(async () => held?.release(Response.json(experiment(copies().at(-1)?.body as Body))));
  expect(panel.queryByRole("region", { name: /Simulated copy/ })).toBeNull();

  // Opening another contract leaves an ID the person typed, and the result for it.
  held = undefined;
  view.rerender(<WalletResearch market="124" />);
  expect(values()).toEqual(typed.map(([, value]) => value));
  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  await panel.findByRole("region", { name: "Simulated copy · market 777" });
  expect(copies().at(-1)?.body).toEqual({ address: ADDRESS, history_sha256: NEW, market_id: "777", timing: "historical",
    capital: 50, fraction_percent: 40, delay_seconds: 3, limit_cents: 2 });
  view.rerender(<WalletResearch market="125" />);
  expect(panel.getByRole("region", { name: "Simulated copy · market 777" })).toBeDefined();

  // An emptied field takes the next contract opened. Leaving Polymarket fills in nothing.
  fireEvent.change(field("Polymarket market ID"), { target: { value: "" } });
  view.rerender(<WalletResearch market="126" />);
  expect(field("Polymarket market ID").value).toBe("126");
  view.rerender(<WalletResearch market="127" />);
  expect(field("Polymarket market ID").value).toBe("127");
  view.rerender(<WalletResearch market="" />);
  expect(field("Polymarket market ID").value).toBe("127");
});

it("refuses a saved list that breaks what the routes keep", async () => {
  const cases: [string, object[]][] = [
    ["a trade first seen after the last refresh", [refreshed([{ ...OTHER, first_seen_ms: SEEN + 1 }, TRADED])]],
    ["trades saved for an address never refreshed", [{ ...tracked, trades: [OTHER] }]],
    ["trades received by an address never refreshed", [{ ...tracked, received: 1 }]],
    ["one trade saved twice", [refreshed([OTHER, { ...TRADED, sha256: OTHER.sha256 }])]],
    ["one address saved twice", [refreshed(), refreshed()]],
  ];
  for (const [name, wallets] of cases) {
    workstation(wallets);
    render(<WalletResearch market="123" />);
    const panel = within(screen.getByRole("region", { name: "Wallet research" }));
    fireEvent.click(panel.getByRole("button", { name: "Open wallet research" }));
    expect((await panel.findByRole("alert")).textContent, name)
      .toBe("The workstation's answer could not be used, so nothing from it is shown. Try again.");
    expect(panel.queryByRole("heading", { name: ADDRESS }), name).toBeNull();
    cleanup();
  }
});

it("refuses a receipt that does not echo its saved trade, and a result of the wrong shape", async () => {
  const changes: [string, (result: ReturnType<typeof experiment>) => void][] = [
    ["side", r => { r.receipts[0].side = "SELL"; }],
    ["price", r => { r.receipts[0].source_price = "0.63"; }],
    ["size", r => { r.receipts[0].source_quantity = "6"; }],
    ["first seen", r => { r.receipts[0].first_seen_ms += 1; }],
    ["a full fill with a partial fill's reason", r => { r.receipts[0].reason = "insufficient_depth"; }],
    ["a partial fill without its reason", r => { r.receipts[0].status = "partial"; }],
    ["a fill without fills", r => { Object.assign(r.receipts[0], { fills: [] }); }],
    ["a skip with fills", r => { Object.assign(r.receipts[1], { fills: [{ fee: "0", price: "0.55", quantity: "1" }] }); }],
    ["a position on neither outcome", r => { r.position.leg = "maybe"; }],
    ["a position quantity that is not a decimal string", r => { Object.assign(r.position, { quantity: 5 }); }],
    ["cash that is not a decimal", r => { r.cash = "-96.8411"; }],
    ["fees that are not a decimal", r => { r.fees = "5.89e-2"; }],
  ];
  let change = changes[0][1];
  workstation([refreshed()], r => {
    if (!r.path.endsWith("/copy")) return undefined;
    const result = experiment(r.body as Body);
    change(result);
    return Response.json(result);
  });
  const { panel } = await open();
  for (const [name, next] of changes) {
    change = next;
    fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
    expect((await panel.findByRole("alert")).textContent, name)
      .toBe("The workstation's answer could not be used, so no result is shown. Replay again.");
    expect(panel.queryByRole("region", { name: /Simulated copy/ }), name).toBeNull();
  }
});

it("explains the skips whose limits are easy to misread", async () => {
  const skips = [
    ["no_history", "None of the newest 500 captures of this contract that the experiment read was taken by the time the trade became eligible."],
    ["stale_book", "The book was not newer than the trade's eligible time, or the book or market data was over 60 seconds old when captured."],
    ["market_unavailable", "At that capture the market was closed, disputed or resolved, not open to trading, or did not pay 1 pUSD a contract."],
    ["ambiguous_sequence", "Another saved trade on the same contract as this one has the same second, so their order is unknown."],
  ];
  let reason = "";
  workstation([refreshed()], r => {
    if (!r.path.endsWith("/copy")) return undefined;
    const result = experiment(r.body as Body);
    result.receipts[1].reason = reason;
    return Response.json(result);
  });
  const { panel } = await open();
  for (const [code, text] of skips) {
    reason = code;
    expect(within(await replay(panel)).getByText(text)).toBeDefined();
  }
});

it("shows no open contracts for a position sold to zero or none at all", async () => {
  let position: object | null = null;
  workstation([refreshed()], r => r.path.endsWith("/copy") ? Response.json({ ...experiment(r.body as Body), position }) : undefined);
  const { panel } = await open();
  for (const next of [{ ...experiment({}).position, quantity: "0" }, null]) {
    position = next;
    const result = within(await replay(panel));
    expect(result.getByText("Simulated open contracts").nextElementSibling?.textContent).toBe("None");
  }
});

it("moves focus to a new result only while focus is still in the experiment or lost", async () => {
  let held = defer();
  const { requests } = workstation([refreshed()], r => r.path.endsWith("/copy") ? held.held : undefined);
  render(<><button type="button">Elsewhere</button><WalletResearch market="123" /></>);
  const panel = within(screen.getByRole("region", { name: "Wallet research" }));
  fireEvent.click(panel.getByRole("button", { name: "Open wallet research" }));
  await panel.findByRole("button", { name: "Reload saved wallets" });
  const answer = () => Response.json(experiment(requests.at(-1)?.body as Body));

  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
  elsewhere.focus();
  await act(async () => held.release(answer()));
  await panel.findByRole("region", { name: "Simulated copy · market 123" });
  expect(document.activeElement).toBe(elsewhere);

  held = defer();
  fireEvent.click(panel.getByRole("button", { name: "Replay paper copy" }));
  elsewhere.blur();
  await act(async () => held.release(answer()));
  expect(document.activeElement).toBe(await panel.findByRole("heading", { name: "Simulated copy · market 123" }));
});

it("makes the same refusal a second time a new alert that takes focus", async () => {
  workstation([refreshed()], r => r.body?.action === "refresh"
    ? refusal(409, "wallet_refresh_too_soon", "Wait 15 seconds between refreshes of one address.") : undefined);
  const { panel } = await open();
  const refresh = panel.getByRole("button", { name: "Refresh public trades" });
  fireEvent.click(refresh);
  const first = await panel.findByRole("alert");
  refresh.focus();
  fireEvent.click(refresh);
  // The press clears the first alert before any answer can arrive, so the next problem mounts a new one.
  expect(panel.queryByRole("alert")).toBeNull();
  const second = await panel.findByRole("alert");
  expect(second.textContent).toBe("Wait 15 seconds between refreshes of one address.");
  expect(second).not.toBe(first);
  expect(document.activeElement).toBe(second);
});

it("drops the panel's answer in flight when Markets closes", async () => {
  const held = defer();
  const { signals } = workstation([refreshed()], r => r.body?.action === "refresh" ? held.held : undefined);
  const { panel, view } = await open();
  fireEvent.click(panel.getByRole("button", { name: "Refresh public trades" }));
  view.unmount();
  expect(signals.at(-1)?.aborted).toBe(true);
  await act(async () => held.release(Response.json({ version: 1, wallets: [refreshed()] })));
});

it("sends nothing to track a ninth address or an address that is not 0x and 40 hexadecimal characters", async () => {
  const eight = Array.from({ length: 8 }, (_, i) => ({ ...tracked, address: "0x" + String(i + 1).repeat(40) }));
  const cases: [object[], string][] = [[eight, ADDRESS], [[refreshed()], "0x" + "a".repeat(39)], [[refreshed()], "0x" + "g".repeat(40)]];
  for (const [wallets, address] of cases) {
    const { requests } = workstation(wallets);
    const { panel } = await open();
    fireEvent.change(panel.getByLabelText("Public proxy address"), { target: { value: address } });
    const track = panel.getByRole("button", { name: "Track locally" });
    fireEvent.click(track);
    // A submit that skips the browser's own checks of the field sends nothing either.
    fireEvent.submit(track.closest("form") as HTMLFormElement);
    expect(requests.map(r => r.method), address).toEqual(["GET"]);
    if (wallets === eight) {
      expect(track.getAttribute("aria-disabled")).toBe("true");
      expect(panel.getByText(/Eight addresses are tracked, the most Krellbot keeps/)).toBeDefined();
    }
    cleanup();
  }
});

it("sends no replay for a setting that is empty or not a whole number in range, even past the browser's own checks", async () => {
  const { requests } = workstation([refreshed()]);
  const { panel } = await open();
  const cases = [["Added delay (seconds)", ""], ["Paper capital (pUSD)", "1.5"], ["Worse price allowed (cents)", "26"],
    ["Polymarket market ID", "0123"]];
  for (const [label, value] of cases) {
    const input = panel.getByLabelText(label) as HTMLInputElement;
    const before = input.value;
    fireEvent.change(input, { target: { value } });
    fireEvent.submit(input.form as HTMLFormElement);
    expect(requests.filter(r => r.path.endsWith("/copy")), label).toEqual([]);
    fireEvent.change(input, { target: { value: before } });
  }
  await replay(panel);

  // The browser accepts these as whole numbers, so a press must not do nothing.
  const capital = panel.getByLabelText("Paper capital (pUSD)");
  for (const [value, sent] of [["1e3", 1000], ["100.0", 100], ["00000100", 100]] as const) {
    fireEvent.change(capital, { target: { value } });
    await replay(panel);
    expect((requests.at(-1)?.body as Body).capital, value).toBe(sent);
  }
});
