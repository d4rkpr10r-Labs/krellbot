import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Plan, Receipt } from "./MakerReplay";
import examples from "./makerReplayExamples.json";
import coverage from "./paperCoverage.json";
import { SpotBooks } from "./SpotBooks";

vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// The workstation's own answers, written through the real route (tests/test_maker_replay_panel_examples.py).
const answers = examples as unknown as Record<string, { request: Plan; status: number; body: Receipt }>;
const honest = ["partial_fill", "frozen", "reprice", "unfunded", "kraken"];
const unavailable = "Replay unavailable. The answer could not be checked, so nothing is shown. Try again.";
const invalid = /^Check the replay settings\./;
const labels: [keyof Plan, string][] = [
  ["first", "First book sequence"],
  ["last", "Last book sequence"],
  ["cash", "Starting cash"],
  ["inventory", "Starting units"],
  ["max_inventory", "Maximum units"],
  ["quantity", "Units per quote"],
  ["lifetime", "Lifetime (later books)"],
  ["reprice_bps", "Reprice threshold (bps)"],
  ["frozen", "Frozen book sequences (optional)"],
];

/** The recorder's last five rows for a receipt's books, as the coverage read lists them. */
function listed(body: Receipt, change: Partial<Receipt["books"][number]> = {}) {
  return body.books.slice(-5).map((b) => ({
    sequence: b.sequence,
    observed_ms: b.observed_ms,
    source_sequence: b.source_sequence,
    gap: null,
    ...change,
  }));
}

const maker = () => screen.getByText("Replay two-sided quotes").closest("details") as HTMLElement;

// A refusal has no books, so the recorder lists the lifecycle's.
const books = (name: string) => listed(answers[name].body.books ? answers[name].body : answers.partial_fill.body);

async function open(name: string, reply: Response | Promise<Response> | Error, recent = books(name)) {
  const { request } = answers[name];
  const fetch = vi.fn().mockResolvedValueOnce(
    Response.json({ schema_version: "1", items: [{ venue: request.venue, pair: request.pair, recent }] }),
  );
  if (reply instanceof Error) fetch.mockRejectedValueOnce(reply);
  else fetch.mockResolvedValueOnce(reply);
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByText("Replay two-sided quotes"));
  await within(maker()).findByLabelText("First book sequence");
  for (const [key, label] of labels) {
    const value = request[key];
    fireEvent.change(within(maker()).getByLabelText(label), {
      target: { value: Array.isArray(value) ? value.join(", ") : String(value) },
    });
  }
  const button = within(maker()).getByRole("button", { name: "Replay quotes" });
  button.focus();
  fireEvent.click(button);
  return fetch;
}

/** An answer as the workstation sent it, or with one change and its digests sealed again by an independent encoder. */
function answer(name: string, change?: (r: Receipt) => void, reseal = true) {
  const body = structuredClone(answers[name].body);
  if (change) {
    change(body);
    if (reseal) seal(body);
  }
  return Response.json(body, { status: answers[name].status });
}

function hash(value: unknown) {
  const keys = new Set<string>();
  JSON.stringify(value, (key, child) => {
    keys.add(key);
    return child;
  });
  return createHash("sha256").update(JSON.stringify(value, [...keys].sort())).digest("hex");
}

function seal(r: Receipt) {
  r.books_sha256 = hash(r.books);
  r.ordered_events_sha256 = hash(r.events);
  r.ordered_fill_sha256 = hash(r.fills);
  r.ledger_sha256 = hash(r.ledger);
  const { receipt_sha256: _, ...rest } = r;
  r.receipt_sha256 = hash(rest);
}

function pending() {
  let reply: (response: Response) => void = () => {};
  const answer = new Promise<Response>((resolve) => (reply = resolve));
  // Let the late answer settle, and anything it would change render, before the test looks.
  const settle = (response: Response) =>
    act(async () => {
      reply(response);
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  return { answer, settle };
}

const status = () => within(maker()).getByRole("status");
const rows = (label: string) => within(within(maker()).getByRole("region", { name: label })).getAllByRole("row").slice(1);
const event = (r: Receipt, sequence: number, order: number, status?: string) =>
  r.events.find((e) => e.sequence === sequence && e.order === order && (!status || e.status === status)) as Receipt["events"][number];

it.each(honest)("shows the workstation's %s receipt in full, sent exactly as planned", async (name) => {
  const { request, body } = answers[name];
  const fetch = await open(name, answer(name));
  const counts = `${body.events.length} order event${body.events.length === 1 ? "" : "s"} · ${body.fills.length} simulated fill`;
  await waitFor(() => expect(status().textContent).toMatch(new RegExp("^" + counts)));
  expect(status().textContent).toMatch(/Simulated, not your paper wallet$/);
  const [url, init] = fetch.mock.calls[1];
  expect(url).toBe("/api/v1/paper/maker-replay");
  expect(init).toMatchObject({ method: "POST", headers: { "X-Krellbot-CSRF": "test-token" } });
  expect(JSON.parse(init.body)).toEqual(request);
  if (body.events.length) expect(rows("Simulated order events")).toHaveLength(body.events.length);
  if (body.fills.length) expect(rows("Simulated fills")).toHaveLength(body.fills.length);
  expect(rows("Simulated account after each book")).toHaveLength(body.books.length);
  expect(within(maker()).getByText(body.receipt_sha256)).toBeTruthy();
  expect(within(maker()).getByRole("button", { name: "Download replay" })).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
  // The rate the workstation's checked-in coverage gives the venue, and the engine's own model words.
  const rate = coverage.spot[request.venue as "coinbase" | "kraken"].fee_bps;
  expect(body.fee_bps).toBe(rate);
  expect(maker().textContent).toContain(`Each fill pays the venue's paper taker rate, ${rate} bps, exact.`);
  expect(maker().textContent).toContain(body.fill_model.assumptions);
});

it("shows a partial fill, the bound on size ahead and the reserved cash in exact amounts, with no profit claimed", async () => {
  await open("partial_fill", answer("partial_fill"));
  await waitFor(() => expect(status().textContent).toMatch(/^19 order events · 3 simulated fills/));
  const cells = (row: HTMLElement) => within(row).getAllByRole("cell").map((cell) => cell.textContent);
  // Book 3: the bid at 99 takes one unit, and no recorded size can still be ahead of it.
  expect(cells(rows("Simulated order events")[4])).toEqual(["#3", "1", "Bid", "99", "Partly filled", "1.00000000", "0"]);
  // The offer sells at its own price, 99, into recorded bids at 100 and 99.
  expect(cells(rows("Simulated fills")[2])).toEqual([
    "#6", "3", "Offer", "2.00000000", "99", "2.37600000", "1.50000000 at 100 · 0.50000000 at 99", "995.24800000",
    "1.00000000",
  ]);
  const [book, , ...account] = cells(rows("Simulated account after each book")[0]);
  expect([book, ...account]).toEqual(["#1", "99", "101", "1000", "200.376", "1", "1", "Open"]);
  const fill = within(rows("Simulated fills")[0]).getAllByRole("cell");
  expect(fill.map((cell) => cell.className)).toEqual(
    [1, 1, 0, 1, 1, 1, 1, 1, 1].map((amount) => (amount ? "kbot-paper-runs__num" : "kbot-paper-runs__word")),
  );
  expect(within(maker()).getByText(/The real place in line is unknown\. Ahead, at most/)).toBeTruthy();
  expect(within(maker()).getByText(/Nothing here is in your paper wallet, and no profit or loss is reported/)).toBeTruthy();
  expect(maker().textContent).not.toMatch(/P&L|profit of|equity/i);
});

it.each([
  ["partial_fill", ["Expired", "Cancelled: last book"]],
  ["frozen", ["Cancelled: bids frozen"]],
  ["reprice", ["Cancelled: price moved"]],
])("names why each quote in the %s receipt ended", async (name, words) => {
  await open(name, answer(name));
  await waitFor(() => expect(status().textContent).not.toBe(""));
  const events = rows("Simulated order events").map((row) => row.textContent ?? "");
  for (const word of words) expect(events.some((text) => text.includes(word))).toBe(true);
});

it("says when no quote could be placed and no fill happened", async () => {
  await open("unfunded", answer("unfunded"));
  await waitFor(() => expect(status().textContent).toMatch(/^0 order events · 0 simulated fills/));
  expect(within(maker()).getByText(/No quote was placed\. A bid needs cash for its whole size and fee/)).toBeTruthy();
  expect(within(maker()).getByText(/^No simulated fills\./)).toBeTruthy();
  expect(within(maker()).queryByRole("region", { name: "Simulated order events" })).toBeNull();
});

it("downloads exactly the receipt it checked", async () => {
  const saved: Blob[] = [];
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: (blob: Blob) => (saved.push(blob), "blob:replay"), revokeObjectURL: () => {} }));
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  await open("partial_fill", answer("partial_fill"));
  fireEvent.click(await within(maker()).findByRole("button", { name: "Download replay" }));
  expect(click).toHaveBeenCalledTimes(1);
  const text = await saved[0].text();
  expect(JSON.parse(text)).toEqual(answers.partial_fill.body);
  // The engine's own encoding, so the file's digest can be checked again without the workstation.
  const { receipt_sha256, ...rest } = JSON.parse(text);
  expect(hash(rest)).toBe(receipt_sha256);
  click.mockRestore();
});

it.each([
  [
    "a gap in the window",
    "gap",
    new RegExp(
      "^Those books can't be replayed\\. Choose 2 to 64 books in a row from the pair's latest 64 observations, " +
        "each recorded under 30 seconds after the one before, with no gap or repeat\\.$",
    ),
  ],
  ["an invalid scenario", "invalid", invalid],
  ["a request too large to read", "too_large", invalid],
])("explains %s in fixed words", async (_, name, said) => {
  await open(name, answer(name));
  expect((await screen.findByRole("alert")).textContent).toMatch(said);
  expect(status().textContent).toBe("");
});

it.each([
  ["a read-only Tailscale session", () => Response.json({ code: "remote_read_only" }, { status: 403 }), /read-only, so it can't run this replay/],
  ["a lapsed session", () => Response.json({ detail: "csrf required" }, { status: 403 }), /^This page's session has ended\. Reload the page, then try again\.$/],
  ["a forgotten Tailscale login", () => new Response(null, { status: 401 }), /Reload the page and log in again/],
  ["no answer", () => new TypeError("Failed to fetch"), /^Krellbot didn't answer\./],
  ["a web page", () => new Response("<!doctype html><p>Proxy error</p>"), new RegExp("^" + unavailable + "$")],
  ["JSON null", () => Response.json(null), new RegExp("^" + unavailable + "$")],
])("explains %s and never shows the failure's own text", async (_, reply, said) => {
  await open("partial_fill", reply());
  expect((await screen.findByRole("alert")).textContent).toMatch(said);
  expect(maker().textContent).not.toMatch(/Failed to fetch|Proxy|csrf required|null/);
  expect(within(maker()).queryByRole("button", { name: "Download replay" })).toBeNull();
});

it("refuses a sequence it can't read as a whole number without sending anything", async () => {
  const fetch = await open("partial_fill", answer("partial_fill"));
  await waitFor(() => expect(status().textContent).not.toBe(""));
  fireEvent.change(within(maker()).getByLabelText("Frozen book sequences (optional)"), { target: { value: "5;6" } });
  fireEvent.click(within(maker()).getByRole("button", { name: "Replay quotes" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(invalid);
  expect(fetch).toHaveBeenCalledTimes(2);
});

const contradictions: [string, (r: Receipt) => void][] = [
  ["a fee off the paper taker rate", (r) => void (r.fills[0].fee = "1.187")],
  ["cash after a fill that does not follow from it", (r) => void (r.fills[0].cash = "899.813")],
  ["units after a fill that do not follow from it", (r) => void (r.fills[0].inventory = "3")],
  ["levels that do not add up to the fill", (r) => void (r.fills[2].levels[1][1] = "0.40000000")],
  ["a level past the quote's price", (r) => void (r.fills[0].levels[0][0] = "100")],
  ["a fill at another price than its quote", (r) => void (r.fills[0].price = "98")],
  ["a fill while recorded size could still be ahead", (r) => void (event(r, 3, 1).queue_ahead = "1")],
  ["a bound on size ahead that grows", (r) => void (event(r, 4, 1).queue_ahead = "1")],
  ["a book a resting quote has no event for", (r) => void r.events.splice(r.events.indexOf(event(r, 2, 1)), 1)],
  ["a fill with no record", (r) => void r.fills.splice(0, 1)],
  ["a quote still resting after the last book", (r) => void (r.events = r.events.filter((e) => e.reason !== "end_of_window"))],
  ["a reprice where the price moved too little", (r) => void Object.assign(event(r, 5, 2, "expired"), { status: "cancelled", reason: "reprice" })],
  ["a freeze on a book that was not frozen", (r) => void (event(r, 7, 4, "cancelled").reason = "frozen")],
  ["reserved cash that is not the resting bid's cost and fee", (r) => void (r.ledger[0].reserved_cash = "200")],
  ["reserved units that are not the resting offer", (r) => void (r.ledger[0].reserved_units = "2")],
  ["a balance that differs from the fill before it", (r) => void (r.ledger[2].cash = "899.811")],
  ["final cash that differs from the last balance", (r) => void (r.cash = "995.249")],
  ["the offer placed before the bid", (r) => void ([r.events[0], r.events[1]] = [r.events[1], r.events[0]])],
  ["an order numbered out of turn", (r) => void (r.events[0].order = 9)],
  ["a bid larger than the plan allows", (r) => void (r.events[0].remaining = "3")],
  ["books out of time order", (r) => void (r.books[1].observed_ms = r.ledger[1].observed_ms = r.books[0].observed_ms)],
  ["a crossed book", (r) => void (r.books[0].best_bid = "101")],
  ["another pair", (r) => void (r.pair = "BTC-USD")],
  ["a plan other than the one sent", (r) => void (r.plan.reprice_bps = 999)],
  ["another fill model", (r) => void (r.fill_model.id = "depth_constrained")],
  ["a fill model version it does not know", (r) => void (r.fill_model.version = 2)],
  ["an amount in exponent form", (r) => void (r.cash = "9.95248E+2")],
  ["an unexpected field", (r) => void Object.assign(r, { private_note: "sensitive" })],
  ["an unexpected field inside a fill", (r) => void Object.assign(r.fills[0], { path: "/home/secret" })],
];

it.each(contradictions)("shows nothing and saves nothing for an answer with %s, even with its digests sealed again", async (_, change) => {
  await open("partial_fill", answer("partial_fill", change));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(status().textContent).toBe("");
  expect(within(maker()).queryByRole("region")).toBeNull();
  expect(within(maker()).queryByRole("button", { name: "Download replay" })).toBeNull();
});

it.each(["books_sha256", "ordered_events_sha256", "ordered_fill_sha256", "ledger_sha256", "receipt_sha256"] as const)(
  "refuses an answer whose %s does not bind what it names",
  async (key) => {
    await open("partial_fill", answer("partial_fill", (r) => void (r[key] = "0".repeat(64)), false));
    expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
    expect(within(maker()).queryByRole("button", { name: "Download replay" })).toBeNull();
  },
);

it("refuses an answer that gives a book the recorder listed another time", async () => {
  const body = answers.partial_fill.body;
  await open("partial_fill", answer("partial_fill"), listed(body, { observed_ms: body.books[6].observed_ms + 1000 }));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
});

/** Books 1 and 2 recorded `ms` earlier, so book 3 comes 15 seconds plus `ms` after book 2. */
const earlier = (ms: number) => (r: Receipt) => {
  for (const i of [0, 1]) r.books[i].observed_ms = r.ledger[i].observed_ms = r.books[i].observed_ms - ms;
};

it("accepts books recorded just under 30 seconds apart, as the engine replays them", async () => {
  await open("partial_fill", answer("partial_fill", earlier(14_999)));
  await waitFor(() => expect(status().textContent).toMatch(/^19 order events/));
  expect(screen.queryByRole("alert")).toBeNull();
});

it.each([
  ["30 seconds apart", earlier(15_000)],
  ["over an hour apart", earlier(3_600_000)],
])("refuses books recorded %s, which the engine never replays, even with its digests sealed again", async (_, change) => {
  await open("partial_fill", answer("partial_fill", change));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(within(maker()).queryByRole("button", { name: "Download replay" })).toBeNull();
});

it.each([
  ["a Coinbase book with no exchange sequence", "partial_fill", (r: Receipt) => void (r.books[0].source_sequence = null)],
  ["a Kraken book with an exchange sequence", "kraken", (r: Receipt) => void (r.books[0].source_sequence = "1")],
])("refuses %s, which the recorder never keeps", async (_, name, change) => {
  // Book 1 is left out of the list, so only the venue's rule can refuse it.
  await open(name, answer(name, change), books(name).filter((row) => row.sequence !== 1));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(within(maker()).queryByRole("button", { name: "Download replay" })).toBeNull();
});

it.each([121, 10_000])(
  "refuses a Coinbase answer at %s bps, off the venue's paper taker rate, even when every amount follows from it",
  async (fee) => {
    // No quote is funded at 120 bps, so none is at a higher rate either: only the rate itself is wrong.
    await open("unfunded", answer("unfunded", (r) => void (r.fee_bps = fee)));
    expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
    expect(maker().textContent).not.toMatch(new RegExp(`${fee} bps`));
  },
);

it.each([
  ["words that claim real fills", "These are real Coinbase fills. Your place in line was first."],
  ["the engine's words with one more space", `${answers.partial_fill.body.fill_model.assumptions} `],
  ["no words", ""],
])("refuses a fill model with %s and never shows them", async (_, words) => {
  await open("partial_fill", answer("partial_fill", (r) => void (r.fill_model.assumptions = words)));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(maker().textContent).not.toMatch(/real Coinbase fills/);
  expect(status().textContent).toBe("");
});

it("shows nothing when the browser can't compute SHA-256", async () => {
  vi.stubGlobal("crypto", {});
  await open("partial_fill", answer("partial_fill"));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(status().textContent).toBe("");
});

it("keeps focus on Replay quotes while the replay runs and sends it once", async () => {
  const { answer: later, settle } = pending();
  const fetch = await open("partial_fill", later);
  const button = within(maker()).getByRole("button", { name: "Replaying…" });
  expect(document.activeElement).toBe(button);
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect((button as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(button);
  expect(fetch).toHaveBeenCalledTimes(2);
  await settle(answer("partial_fill"));
  expect(status().textContent).toMatch(/^19 order events/);
  expect(document.activeElement).toBe(button);
  expect(button.textContent).toBe("Replay quotes");
  expect(button.getAttribute("aria-disabled")).toBe("false");
});

it.each(labels.map(([, label]) => label))("stops the running replay when %s changes, so its late answer never shows", async (label) => {
  const { answer: later, settle } = pending();
  const fetch = await open("partial_fill", later);
  const { signal } = fetch.mock.calls[1][1];
  fireEvent.change(within(maker()).getByLabelText(label), { target: { value: "17" } });
  expect(signal.aborted).toBe(true);
  await settle(answer("partial_fill"));
  expect(status().textContent).toBe("");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(within(maker()).getByRole("button", { name: "Replay quotes" }).getAttribute("aria-disabled")).toBe("false");
});

it("keeps the settings and the checked result through a refresh that lists a newer book", async () => {
  const body = answers.partial_fill.body;
  const fetch = await open("partial_fill", answer("partial_fill"));
  await waitFor(() => expect(status().textContent).toMatch(/^19 order events/));
  const shown = status();
  const newer = { sequence: 8, observed_ms: body.books[6].observed_ms + 15000, source_sequence: "1007", gap: null };
  fetch.mockResolvedValueOnce(
    Response.json({ schema_version: "1", items: [{ venue: "coinbase", pair: "ETH-USD", recent: [...listed(body).slice(1), newer] }] }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Refresh recordings" }));
  expect(await screen.findByText(/^#8 /, { selector: "li" })).toBeTruthy();
  expect(status()).toBe(shown);
  expect(shown.textContent).toMatch(/^19 order events/);
  expect((within(maker()).getByLabelText("First book sequence") as HTMLInputElement).value).toBe("1");
});

it("offers the replay only under a pair with two or more recorded books", async () => {
  const one = listed(answers.partial_fill.body).slice(-1);
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      Response.json({
        schema_version: "1",
        items: [
          { venue: "coinbase", pair: "ETH-USD", recent: one },
          { venue: "kraken", pair: "XBTUSD", recent: listed(answers.kraken.body) },
        ],
      }),
    ),
  );
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  await screen.findByRole("heading", { name: /kraken XBTUSD/ });
  expect(screen.getAllByText("Replay two-sided quotes")).toHaveLength(1);
  const kraken = screen.getByRole("heading", { name: /kraken XBTUSD/ }).parentElement as HTMLElement;
  expect(within(kraken).getByText("Replay two-sided quotes")).toBeTruthy();
  expect(maker().className).toBe("kbot-paper-runs__export-details");
});

it("groups the settings with a hairline and scrolls each table inside its own focusable region", async () => {
  await open("partial_fill", answer("partial_fill"));
  await waitFor(() => expect(status().textContent).not.toBe(""));
  expect(within(maker()).getByRole("group", { name: "Quotes to replay" }).className).toBe("kbot-paper-runs__intrabar");
  for (const region of within(maker()).getAllByRole("region")) {
    expect(region.className).toBe("kbot-paper-runs__scroll");
    expect(region.tabIndex).toBe(0);
    expect(region.querySelector("table")?.className).toBe("kbot-paper-runs__fills");
  }
  expect(within(maker()).getAllByRole("region").map((r) => r.getAttribute("aria-label"))).toEqual([
    "Simulated order events",
    "Simulated fills",
    "Simulated account after each book",
  ]);
});

const here = dirname(fileURLToPath(import.meta.url));

it("keeps every cell of the replay's tables on one line, so a word never breaks on a phone", async () => {
  await open("partial_fill", answer("partial_fill"));
  await waitFor(() => expect(status().textContent).not.toBe(""));
  const cells = within(maker()).getAllByRole("region").flatMap((region) => within(region).getAllByRole("cell"));
  expect(cells.length).toBeGreaterThan(0);
  for (const cell of cells) expect(["kbot-paper-runs__num", "kbot-paper-runs__word"]).toContain(cell.className);
  // Amounts already read whole; words do too, inside the table only. The tables scroll in their regions instead.
  const css = readFileSync(join(here, "LastRunsPanel.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  expect(css).toMatch(
    /\.kbot-paper-runs \.kbot-paper-runs__fills \.kbot-paper-runs__word\s*\{\s*white-space:\s*nowrap;\s*overflow-wrap:\s*normal;\s*\}/,
  );
  expect(css).not.toMatch(/kbot-paper-runs__word[^{]*\{[^}]*(?:overflow-wrap:\s*anywhere|white-space:\s*normal)/);
});

it("gives each book's time its exact stamp", async () => {
  const { body } = answers.partial_fill;
  await open("partial_fill", answer("partial_fill"));
  await waitFor(() => expect(status().textContent).not.toBe(""));
  const times = rows("Simulated account after each book").map((row) => row.querySelector("time") as HTMLTimeElement);
  const stamps = body.books.map((book) => new Date(book.observed_ms).toISOString());
  expect(times.map((time) => time.dateTime)).toEqual(stamps);
  expect(times.map((time) => time.title)).toEqual(stamps);
});

it("states the balances without a wrong plural, and counts the listed rows as observations", async () => {
  await open("partial_fill", answer("partial_fill"));
  await waitFor(() => expect(status().textContent).not.toBe(""));
  expect(
    within(maker()).getByText(
      "Starting cash 1000 and units 1. After book #7: cash 995.24800000 and units 1.00000000. Nothing here is in " +
        "your paper wallet, and no profit or loss is reported.",
    ),
  ).toBeTruthy();
  expect(maker().textContent).not.toMatch(/\b1 units\b/);
  expect(within(maker()).getByText(/^Choose 2 to 64 books in a row from the pair's latest 64 observations\./)).toBeTruthy();
});

it("says sequences start at 1 when the settings are refused", async () => {
  await open("invalid", answer("invalid"));
  expect((await screen.findByRole("alert")).textContent).toMatch(
    /^Check the replay settings\. Book sequences are whole numbers from 1, the last after the first and at most 63 later\./,
  );
});

it("says what it checked before showing the replay, and what it could not check", async () => {
  await open("partial_fill", answer("partial_fill"));
  await waitFor(() => expect(status().textContent).not.toBe(""));
  const text = maker().textContent ?? "";
  expect(text).toContain(
    "It sees only each book's best bid and ask, time and exchange sequence. It does not check sizes or deeper " +
      "levels, whether a level a fill took was there, the size ahead when a quote joined, a fill that should have " +
      "happened, each book's own digest, or the time and exchange sequence of a book outside the observations " +
      "listed.",
  );
  expect(text).toContain(
    "Before showing this, the panel checked that the answer is for this pair and these settings and that its five " +
      "digests match. Its books run in time and exchange order, each under 30 seconds after the one before, and " +
      "match the times and exchange sequences the recorder listed. From each book's best bid and ask, it checked " +
      "where and when each quote was placed and ended, that each fill is at the quote's own price with no size " +
      "counted ahead, and every fee, balance and reservation, exactly.",
  );
  expect(text).not.toMatch(/follows from the settings and the books|is the one replayed/);
});
