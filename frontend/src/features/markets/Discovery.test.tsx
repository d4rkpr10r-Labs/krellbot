import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";

vi.mock("../../session", () => ({ getCsrf: () => "fixture-token" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

// Shapes copied from the workstation's own replies (docs/discovery.md).
const NOW = 1_796_256_016_000;
const PIN = { provider: "kalshi", market_id: "KX-0", sequence: 2, evidence_sha256: "4b".repeat(32) };
type Row = Record<string, unknown>;
const empty = (market_id: string, reason: string, provider = "kalshi"): Row => ({
  provider, market_id, title: market_id, matches: [], reason, midpoint: null, bid: null, ask: null,
  change_points: null, trial: null, at_ms: null, book_ms: null, from_ms: null, from_bid: null, from_ask: null,
  open_ms: null, close_ms: null, source: null,
});
const mover = (extra: Row = {}): Row => ({
  provider: "kalshi", market_id: "KX-0", title: "42 degrees or higher", matches: ["mover", "new", "closing_soon"],
  reason: null, midpoint: "0.29", bid: "0.28", ask: "0.3", change_points: "-12", trial: PIN,
  at_ms: NOW - 1000, book_ms: NOW - 1000, from_ms: NOW - 16000, from_bid: "0.4", from_ask: "0.5",
  open_ms: NOW - 17000, close_ms: NOW + 3_584_000, source: "Fixture", ...extra,
});
const feed = (...items: Row[]) => ({ version: 1, now_ms: NOW, items });
const covered = (items: Row[], attempts: number, captured: number, gaps: number, provider = "kalshi") => ({
  ...feed(...items), captured, gaps,
  attempts: { kalshi: 0, polymarket: 0, [provider]: attempts }, backlog: { kalshi: 0, polymarket: 0 },
});
const event = (at_ms: number, status: string, reason: string, order?: Row) => ({ at_ms, status, reason, pack_revision: "8".repeat(64), ...(order && { order }) });
function replay(extra: Row = {}, events = [
  event(NOW - 16000, "no_trade", "no_affordable_positive_edge"), event(NOW - 1000, "waiting", "awaiting_post_intent_book"),
]) {
  return {
    version: 1,
    strategy: { source: "Discovery neutral scenario v1", capital: "10", quantity: "5", minimum_edge: "0.02",
      probability_yes: "0.5", as_of_ms: NOW - 16000, expires_at_ms: NOW + 3_584_000 },
    report: { label: "Replay of recorded data", source: "Fixture", provider: "kalshi", market_id: "KX-0",
      sha256: PIN.evidence_sha256, observation_count: events.length, first_ms: NOW - 16000, last_ms: NOW - 1000,
      gaps_over_60s: 0, pending_at_end: true, events,
      account: { owner: "strategy:offline-replay", cash: "10", fees: "0", realized_pnl: "0", positions: [] },
      evidence: { ordered_decisions_sha256: "d".repeat(64) }, ...extra },
  };
}

type Call = { path: string; method: string; body?: unknown };
type Reply = (body: unknown) => Response | Promise<Response>;
/** Markets with a fake workstation. Only the discovery routes are counted. */
function serve(routes: { feed?: Reply; scan?: Reply; trial?: Reply } = {}) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    if (url.startsWith("/api/v1/prediction-discovery")) {
      const method = init.method ?? "GET";
      if (method === "POST") expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("fixture-token");
      const path = url.slice("/api/v1/prediction-discovery".length);
      const body = init.body === undefined ? undefined : JSON.parse(String(init.body));
      calls.push({ path, method, body });
      const route = routes[path === "" ? "feed" : path === "/scan" ? "scan" : "trial"];
      if (!route) throw new Error("unexpected discovery request " + path);
      return route(body);
    }
    const provider = new URL(url, "http://localhost").searchParams.get("provider") ?? "kalshi";
    const ids = provider === "kalshi" ? Array.from({ length: 7 }, (_, i) => "KX-" + i) : ["123", "456"];
    return Response.json({ origin: "Fixture", observed_at_ms: Date.now(), stale: false, next_cursor: null,
      markets: ids.map(market_id => ({ provider, market_id, title: "Title " + market_id, status: "open", close_time: null })) });
  }));
  render(<MarketsView />);
  return calls;
}
const panel = async () => within(await screen.findByRole("region", { name: "Discovery feed" }));
async function readFeed() {
  fireEvent.click(await screen.findByRole("button", { name: "Read watchlist feed" }));
  return panel();
}
function deferred() {
  let release!: (response: Response) => void;
  const reply = new Promise<Response>(resolve => { release = resolve; });
  return { reply: () => reply, release };
}

it("makes no discovery request until a read or scan is chosen", async () => {
  const calls = serve({ feed: () => Response.json(feed()) });
  fireEvent.click(await screen.findByText("Scan browser results for discovery"));
  await screen.findByRole("button", { name: "Scan contracts 1–5" });
  expect(calls).toEqual([]);
  await (await readFeed()).findByText("No saved contracts yet.");
  expect(calls).toEqual([{ path: "", method: "GET", body: undefined }]);
});

it("scans only the chosen visible group and says what the scan did not cover", async () => {
  const ids = ["KX-0", "KX-1", "KX-2", "KX-3", "KX-4"];
  const calls = serve({ scan: () => Response.json(covered(
    [mover(), empty("KX-1", "capture_gap"), ...ids.slice(2).map(id => empty(id, "need_comparable_book"))], 3, 2, 1)) });
  fireEvent.click(await screen.findByRole("button", { name: "Scan contracts 1–5" }));
  const feedPanel = await panel();
  await feedPanel.findByText("42 degrees or higher");
  expect(calls).toEqual([{ path: "/scan", method: "POST", body: { provider: "kalshi", market_ids: ids } }]);
  expect(feedPanel.getByText(/Captured 2 of 5 contracts\./).textContent).toMatch(
    /2 were read in the last 15 seconds and show earlier evidence\. 1 could not be read\./);
  expect(feedPanel.getByText(/Contracts outside this group were not scanned/)).toBeDefined();
  expect(feedPanel.getByRole("button", { name: "Scan group again" })).toBeDefined();
});

it("refuses a scan reply that leaves out or adds a contract", async () => {
  serve({ scan: () => Response.json(covered([mover(), empty("KX-9", "no_observations")], 2, 2, 0)) });
  fireEvent.click(await screen.findByRole("button", { name: "Scan contracts 6–7" }));
  const feedPanel = await panel();
  await feedPanel.findByText(/did not match the request/);
  expect(feedPanel.queryByText("42 degrees or higher")).toBeNull();
});

it("reads rows that have no capture yet beside a current one", async () => {
  serve({ feed: () => Response.json(feed(mover(), empty("KX-5", "no_observations"), empty("KX-6", "capture_gap"))) });
  const feedPanel = await readFeed();
  await feedPanel.findByText("42 degrees or higher");
  expect(feedPanel.getByText(/No recorded checks yet/)).toBeDefined();
  expect(feedPanel.getByText(/^Capture gap/)).toBeDefined();
  expect(feedPanel.queryByRole("alert")).toBeNull();
});

it("explains a mover by its YES bid and ask, not its midpoint", async () => {
  serve({ feed: () => Response.json(feed(
    mover(),
    mover({ market_id: "KX-1", title: "Rising", matches: ["mover"], change_points: "6", trial: { ...PIN, market_id: "KX-1" } }),
    mover({ market_id: "KX-2", title: "Small", matches: [], change_points: "4", trial: { ...PIN, market_id: "KX-2" } }),
  )) });
  const feedPanel = await readFeed();
  const row = (title: string) => within(feedPanel.getByText(title).closest("li")!);
  await feedPanel.findByText("Rising");
  expect(row("42 degrees or higher").getByText(/^Mover/).textContent).toMatch(
    /YES bid and ask both fell by at least 12 percentage points over 15 seconds/);
  expect(row("42 degrees or higher").getByText(/YES bid 0\.4 to 0\.28/).textContent).toMatch(/ask 0\.5 to 0\.3/);
  expect(row("Rising").getByText(/^Mover/).textContent).toMatch(/both rose by at least 6 percentage points/);
  expect(row("Small").queryByText(/^Mover/)).toBeNull();
  expect(row("Small").queryByText("Why this matched")).toBeNull();
  expect(row("Small").getByText(/both fell|both rose/).textContent).toMatch(/rose by at least 4 percentage points/);
  expect(feedPanel.queryByText(/midpoint moved/)).toBeNull();
});

it("posts the exact pinned trial and moves focus to the isolated replay", async () => {
  const calls = serve({ feed: () => Response.json(feed(mover())), trial: () => Response.json(replay()) });
  const feedPanel = await readFeed();
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  expect(button.getAttribute("aria-describedby")).toBeTruthy();
  button.focus();
  fireEvent.click(button);
  const heading = await feedPanel.findByRole("heading", { name: "Isolated replay · 2 observations" });
  expect(calls[1]).toEqual({ path: "/trial", method: "POST", body: PIN });
  expect(document.activeElement).toBe(heading);
  expect(feedPanel.getByText("No trade · no affordable positive edge")).toBeDefined();
  expect(feedPanel.getByText("Waiting for a later book")).toBeDefined();
  expect(feedPanel.getByText(/Simulated cash 10 · Fees 0/)).toBeDefined();
  expect(feedPanel.getByText(/not a forecast or market performance/)).toBeDefined();
});

it.each([
  ["another window", { first_ms: NOW - 31000 }],
  ["other evidence", { sha256: "c".repeat(64) }],
  ["another scenario", { probability: "0.6" }],
])("refuses a trial reply for %s", async (_, change) => {
  const { probability, ...report } = change as Row;
  const reply = replay(report);
  if (probability) reply.strategy.probability_yes = String(probability);
  serve({ feed: () => Response.json(feed(mover())), trial: () => Response.json(reply) });
  const feedPanel = await readFeed();
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  button.focus();
  fireEvent.click(button);
  const alert = await feedPanel.findByText(/Trial unavailable\. The reply did not match/);
  expect(document.activeElement).toBe(alert);
  expect(feedPanel.queryByRole("heading", { name: /Isolated replay/ })).toBeNull();
});

it("refuses a mismatched trial identity before rendering an action", async () => {
  const calls = serve({ feed: () => Response.json(feed(mover({ trial: { ...PIN, market_id: "OTHER" } }))) });
  const feedPanel = await readFeed();
  await feedPanel.findByText(/Discovery unavailable/);
  expect(feedPanel.queryByRole("button", { name: "Try on paper" })).toBeNull();
  expect(calls).toHaveLength(1);
});

it.each([
  ["feed", 403, { detail: "session required" }, "Reconnect to the workstation and try again."],
  ["feed", 409, { code: "watchlist_unreadable" }, "The watchlist could not be read. Open it to check what was saved."],
  ["feed", 503, { code: "discovery_unavailable" }, "The capture archive could not be read. Try again shortly."],
  ["scan", 403, { code: "prediction_offline" }, "Scans need public provider data. Offline sample mode is on, so nothing was read."],
  ["scan", 409, { code: "capture_busy" }, "Another capture is running. Scan again in a few seconds."],
  ["trial", 403, { detail: "csrf required" }, "Reconnect to the workstation and try again."],
  ["trial", 409, { code: "evidence_changed" }, "This evidence expired or changed. Read the feed again before another trial."],
] as const)("names a %s reply of %i %j", async (route, status, body, message) => {
  const calls = serve({
    feed: () => route === "feed" ? Response.json(body, { status }) : Response.json(feed(mover())),
    scan: () => Response.json(body, { status }),
    trial: () => Response.json(body, { status }),
  });
  if (route === "scan") fireEvent.click(await screen.findByRole("button", { name: "Scan contracts 1–5" }));
  const feedPanel = await (route === "scan" ? panel() : readFeed());
  if (route === "trial") fireEvent.click(await feedPanel.findByRole("button", { name: "Try on paper" }));
  expect((await feedPanel.findByRole("alert")).textContent).toBe(message);
  if (route === "scan") expect(feedPanel.getByRole("button", { name: "Scan group again" })).toBeDefined();
  if (route === "trial") expect(feedPanel.queryByRole("button", { name: "Try on paper" })).toBeNull();
  expect(calls).toHaveLength(route === "trial" ? 2 : 1);
});

it("keeps a trial answer that arrives after the filter changed", async () => {
  const pending = deferred();
  const calls = serve({ feed: () => Response.json(feed(mover({ matches: ["mover"] }))), trial: pending.reply });
  const feedPanel = await readFeed();
  fireEvent.click(await feedPanel.findByRole("button", { name: "Try on paper" }));
  fireEvent.click(feedPanel.getByRole("button", { name: "New" }));
  expect(feedPanel.queryByText("42 degrees or higher")).toBeNull();
  pending.release(Response.json(replay()));
  await new Promise(resolve => setTimeout(resolve, 50));
  fireEvent.click(feedPanel.getByRole("button", { name: "All" }));
  expect(await feedPanel.findByRole("heading", { name: "Isolated replay · 2 observations" })).toBeDefined();
  expect(feedPanel.queryByRole("button", { name: "Try on paper" })).toBeNull();
  expect(calls).toHaveLength(2);
});

it("drops a trial answer that arrives after the feed was read again", async () => {
  const pending = deferred();
  let reads = 0;
  // The second read names the same evidence, so only the read itself can drop the old answer.
  serve({ feed: () => { reads += 1; return Response.json(feed(mover())); }, trial: pending.reply });
  const feedPanel = await readFeed();
  fireEvent.click(await feedPanel.findByRole("button", { name: "Try on paper" }));
  fireEvent.click(feedPanel.getByRole("button", { name: "Read watchlist feed" }));
  await waitFor(() => expect(reads).toBe(2));
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  pending.release(Response.json(replay()));
  // Long enough for the old answer to be read and checked.
  await new Promise(resolve => setTimeout(resolve, 50));
  expect(feedPanel.queryByRole("heading", { name: /Isolated replay/ })).toBeNull();
  expect(feedPanel.queryByRole("alert")).toBeNull();
  expect(button.hasAttribute("disabled")).toBe(false);
});

it("turns the trial off at the contract cutoff even with a fresh book", async () => {
  const calls = serve({ feed: () => Response.json(feed(mover({ close_ms: NOW }))) });
  const feedPanel = await readFeed();
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  expect(button.hasAttribute("disabled")).toBe(true);
  expect(feedPanel.getByText(/Snapshot expired/)).toBeDefined();
  fireEvent.click(button);
  expect(calls).toHaveLength(1);
});

it("turns the trial off once its book is over 60 seconds old while shown", async () => {
  serve({ feed: () => Response.json(feed(mover({ book_ms: NOW - 59_900, at_ms: NOW - 59_900, from_ms: NOW - 74_900 }))) });
  const feedPanel = await readFeed();
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  expect(button.hasAttribute("disabled")).toBe(false);
  await waitFor(() => expect(button.hasAttribute("disabled")).toBe(true), { timeout: 3000 });
  expect(feedPanel.getByText(/Snapshot expired/)).toBeDefined();
});

it("moves focus to the expiry note when the focused trial button expires", async () => {
  serve({ feed: () => Response.json(feed(mover({ book_ms: NOW - 59_900, at_ms: NOW - 59_900, from_ms: NOW - 74_900 }))) });
  const feedPanel = await readFeed();
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  button.focus();
  await waitFor(() => expect(button.hasAttribute("disabled")).toBe(true), { timeout: 3000 });
  const note = feedPanel.getByText("Snapshot expired. Read again for current matches.");
  expect(note.getAttribute("tabindex")).toBe("-1");
  expect(document.activeElement).toBe(note);
});

it.each(["another control", "nothing"] as const)("leaves focus alone when a row expires while %s has it", async holder => {
  serve({ feed: () => Response.json(feed(mover({ book_ms: NOW - 59_900, at_ms: NOW - 59_900, from_ms: NOW - 74_900 }))) });
  const feedPanel = await readFeed();
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  const other = feedPanel.getByRole("button", { name: "All" });
  if (holder === "another control") other.focus();
  else (document.activeElement as HTMLElement).blur();
  const focused = document.activeElement;
  expect(focused).toBe(holder === "another control" ? other : document.body);
  await waitFor(() => expect(button.hasAttribute("disabled")).toBe(true), { timeout: 3000 });
  expect(document.activeElement).toBe(focused);
});

it("keeps a busy trial button focusable and sends one trial for two clicks", async () => {
  const pending = deferred();
  const calls = serve({ feed: () => Response.json(feed(mover())), trial: pending.reply });
  const feedPanel = await readFeed();
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  button.focus();
  fireEvent.click(button);
  expect(feedPanel.getByRole("button", { name: "Replaying…" })).toBe(button);
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect(button.hasAttribute("disabled")).toBe(false);
  expect(document.activeElement).toBe(button);
  fireEvent.click(button);
  expect(calls).toHaveLength(2);
  pending.release(Response.json(replay()));
  expect(await feedPanel.findByRole("heading", { name: "Isolated replay · 2 observations" })).toBeDefined();
});

it.each(["scan", "trial"] as const)("tells a read-only Tailscale session where to change the scope on a %s", async route => {
  const message = "Tailscale sessions are read-only. Change this in Settings from a local session on this computer.";
  const body = { code: "remote_read_only", ok: false, effect: "refused", message, detail: message };
  serve({
    feed: () => Response.json(feed(mover())),
    scan: () => Response.json(body, { status: 403 }),
    trial: () => Response.json(body, { status: 403 }),
  });
  if (route === "scan") fireEvent.click(await screen.findByRole("button", { name: "Scan contracts 1–5" }));
  const feedPanel = await (route === "scan" ? panel() : readFeed());
  if (route === "trial") fireEvent.click(await feedPanel.findByRole("button", { name: "Try on paper" }));
  expect((await feedPanel.findByRole("alert")).textContent).toBe(message);
});

it.each([
  ["a 503", () => Response.json({ code: "discovery_unavailable" }, { status: 503 }),
    "The scan may have recorded evidence, but the archive could not be read. Scan the group again."],
  ["a mismatched reply", () => Response.json(covered([mover()], 1, 1, 0)),
    "Discovery unavailable. The reply did not match the request. Scan the group again."],
  ["an unknown refusal", () => Response.json({}, { status: 500 }), "Discovery unavailable. Scan the group again."],
] as const)("asks for another scan, not a feed read, after %s", async (_, reply, message) => {
  serve({ scan: reply });
  fireEvent.click(await screen.findByRole("button", { name: "Scan contracts 1–5" }));
  const feedPanel = await panel();
  expect((await feedPanel.findByRole("alert")).textContent).toBe(message);
  expect(feedPanel.getByRole("button", { name: "Scan group again" })).toBeDefined();
});

it("asks for another scan when a scanned row's evidence changed", async () => {
  const ids = ["KX-0", "KX-1", "KX-2", "KX-3", "KX-4"];
  serve({
    scan: () => Response.json(covered([mover(), ...ids.slice(1).map(id => empty(id, "need_comparable_book"))], 5, 5, 0)),
    trial: () => Response.json({ code: "evidence_changed" }, { status: 409 }),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Scan contracts 1–5" }));
  const feedPanel = await panel();
  fireEvent.click(await feedPanel.findByRole("button", { name: "Try on paper" }));
  expect((await feedPanel.findByRole("alert")).textContent).toBe(
    "This evidence expired or changed. Scan the group again before another trial.");
});

it("asks for another scan when a scanned row's snapshot expires", async () => {
  const ids = ["KX-0", "KX-1", "KX-2", "KX-3", "KX-4"];
  const calls = serve({ scan: () => Response.json(covered(
    [mover({ close_ms: NOW }), ...ids.slice(1).map(id => empty(id, "need_comparable_book"))], 5, 5, 0)) });
  fireEvent.click(await screen.findByRole("button", { name: "Scan contracts 1–5" }));
  const feedPanel = await panel();
  const button = await feedPanel.findByRole("button", { name: "Try on paper" });
  expect(button.hasAttribute("disabled")).toBe(true);
  expect(feedPanel.getByText(/^Snapshot expired/).textContent).toBe("Snapshot expired. Scan the group again for current matches.");
  fireEvent.click(button);
  expect(calls).toHaveLength(1);
});

it("says what brings another comparable book in a watchlist read and in a scan", async () => {
  serve({
    feed: () => Response.json(feed(empty("KX-5", "need_comparable_book"))),
    scan: () => Response.json(covered(["KX-0", "KX-1", "KX-2", "KX-3", "KX-4"].map(id => empty(id, "need_comparable_book")), 5, 5, 0)),
  });
  const feedPanel = await readFeed();
  const watched = await feedPanel.findByText(/^Need another comparable book/);
  expect(watched.textContent).toBe("Need another comparable book. Read the feed again after its next capture, or scan it in Browse contracts.");
  fireEvent.click(screen.getByRole("button", { name: "Scan contracts 1–5" }));
  await waitFor(() => expect(feedPanel.getAllByText(/^Need another comparable book/)).toHaveLength(5));
  for (const row of feedPanel.getAllByText(/^Need another comparable book/))
    expect(row.textContent).toBe("Need another comparable book. Scan the same group again after 15 seconds.");
});

it("does not call a book that stayed put a move in different directions", async () => {
  serve({ feed: () => Response.json(feed(
    mover({ market_id: "KX-1", title: "Still", matches: [], change_points: "0", from_bid: "0.28", from_ask: "0.30",
      trial: { ...PIN, market_id: "KX-1" } }),
    mover({ market_id: "KX-2", title: "Wider", matches: [], change_points: "0", bid: "0.27", ask: "0.31",
      from_bid: "0.28", from_ask: "0.3", trial: { ...PIN, market_id: "KX-2" } }),
  )) });
  const feedPanel = await readFeed();
  const row = (title: string) => within(feedPanel.getByText(title).closest("li")!);
  await feedPanel.findByText("Still");
  expect(row("Still").getByText(/did not move/).textContent).toBe("YES bid and ask did not move over 15 seconds. A mover needs five.");
  expect(row("Wider").getByText(/did not move/).textContent).toMatch(/^YES bid and ask did not move the same way over 15 seconds/);
});

it("names the 50% assumption, not a forecast, as the reason for a fill", async () => {
  const order = { intent: "buy_yes", requested: "5", filled: "5", fee: "0.07", cash_change: "-2.57" };
  const events = [event(NOW - 16000, "no_trade", "no_affordable_positive_edge"),
    event(NOW - 1000, "filled", "forecast_exceeds_estimated_cost", order)];
  serve({ feed: () => Response.json(feed(mover())), trial: () => Response.json(replay({}, events)) });
  const feedPanel = await readFeed();
  fireEvent.click(await feedPanel.findByRole("button", { name: "Try on paper" }));
  const result = within(await feedPanel.findByRole("region", { name: "Isolated replay" }));
  expect(result.getByText(/^Filled/).textContent).toBe("Filled · 50% assumption exceeds estimated cost · Buy YES · filled 5 of 5");
  expect(result.queryByText(/forecast exceeds/)).toBeNull();
});

it("announces scan coverage by changing the text of one mounted status region", async () => {
  const pending = deferred();
  const ids = ["KX-0", "KX-1", "KX-2", "KX-3", "KX-4"];
  serve({ scan: pending.reply });
  fireEvent.click(await screen.findByRole("button", { name: "Scan contracts 1–5" }));
  const feedPanel = await panel();
  const region = await feedPanel.findByRole("status");
  expect(region.textContent).toBe("Scanning 5 contracts from Kalshi…");
  pending.release(Response.json(covered(
    [mover(), empty("KX-1", "capture_gap"), ...ids.slice(2).map(id => empty(id, "need_comparable_book"))], 3, 2, 1)));
  await feedPanel.findByText("42 degrees or higher");
  expect(region.isConnected).toBe(true);
  expect(region.textContent).toMatch(/^Captured 2 of 5 contracts\..*Contracts outside this group were not scanned\.$/);
});

it("keeps the scan groups disclosure open while the browse list reloads", async () => {
  serve();
  await screen.findByRole("button", { name: "Scan contracts 1–5" });
  const details = screen.getByText("Scan browser results for discovery").closest("details")!;
  details.open = true;
  fireEvent.click(screen.getByRole("button", { name: "Refresh list" }));
  expect(details.isConnected).toBe(true);
  await screen.findByRole("button", { name: "Scan contracts 1–5" });
  expect(details.isConnected).toBe(true);
  expect(details.open).toBe(true);
});

it("names the side of each paper fill for YES and NO", async () => {
  const order = (intent: string) => ({ intent, requested: "5", filled: "5", fee: "0.07", cash_change: "-2.57" });
  const events = [
    event(NOW - 16000, "no_trade", "no_affordable_positive_edge"),
    event(NOW - 8000, "filled", "forecast_exceeds_estimated_cost", order("buy_yes")),
    event(NOW - 1000, "filled", "forecast_exceeds_estimated_cost", order("buy_no")),
  ];
  serve({ feed: () => Response.json(feed(mover())), trial: () => Response.json(replay({}, events)) });
  const feedPanel = await readFeed();
  fireEvent.click(await feedPanel.findByRole("button", { name: "Try on paper" }));
  await feedPanel.findByRole("heading", { name: "Isolated replay · 3 observations" });
  expect(feedPanel.getByText(/Buy YES · filled 5 of 5/)).toBeDefined();
  expect(feedPanel.getByText(/Buy NO · filled 5 of 5/)).toBeDefined();
});

it("scans and links contracts from either provider", async () => {
  const pin = { provider: "polymarket", market_id: "123", sequence: 4, evidence_sha256: "e".repeat(64) };
  const calls = serve({ scan: () => Response.json(covered([
    mover({ provider: "polymarket", market_id: "123", title: "Public market", trial: pin }),
    empty("456", "no_observations", "polymarket"),
  ], 2, 2, 0, "polymarket")) });
  fireEvent.change(await screen.findByLabelText("Provider"), { target: { value: "polymarket" } });
  fireEvent.click(await screen.findByRole("button", { name: "Scan contracts 1–2" }));
  const feedPanel = await panel();
  const link = await feedPanel.findByRole("link", { name: "Public market" });
  expect(calls[0].body).toEqual({ provider: "polymarket", market_ids: ["123", "456"] });
  expect(link.getAttribute("href")).toMatch(/provider=polymarket&market=123/);
  expect(feedPanel.getByText(/^Polymarket · 123/)).toBeDefined();
  expect(feedPanel.getByText(/Captured all 2 contracts\./)).toBeDefined();
});
