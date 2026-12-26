import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MakerAccount } from "./MakerAccount";
import examples from "./makerAccountExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

// Real answers of the route from a start to a close, and its real refusals, amounts as the engine writes them
// (tests/test_maker_account_screen_examples_match_the_route.py).
type Row = Record<string, any>;
type Refused = { status: number; answer: { error: { code: string; message: string } } };
type Market = { venue: string; pair: string };
const answers = examples.answers as Record<string, Row>;
const refusals = examples.refused as Record<string, Refused>;
const row = (name: string): Row => structuredClone(answers[name]);
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const refused = (code: string, status = 409) => reply({ error: { code, message: "The route's own words." } }, status);
const route = (name: string) => reply(refusals[name].answer, refusals[name].status);
const ROUTE = "/api/v1/paper/forward-maker";
const ETH = { venue: "coinbase", pair: "ETH-USD" };
const KRAKEN = { venue: "kraken", pair: "XXBTZUSD" };
const market = (name: string) => (name.startsWith("kraken") ? KRAKEN : ETH);
const UNCHECKED = "This page could not check the account's answer, so it shows nothing. Read the account again.";
const unclear = (what: string) =>
  `No confirmed answer arrived, so this page can't tell whether ${what}. Read the account to see where it stands before you try again.`;

const status = () => screen.getByRole("status").textContent ?? "";
const alert = () => screen.getByRole("alert").textContent ?? "";
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const sent = (http: ReturnType<typeof vi.fn>, call: number) => JSON.parse(http.mock.calls[call][1].body);
const results = () => screen.queryByRole("heading", { name: /^Account after book #/ });
const table = (name: string) => within(screen.getByRole("region", { name }));
type Http = ReturnType<typeof vi.fn>;

async function panel(http: Http, at: Market = ETH, watched: Market[] | null = [at]) {
  vi.stubGlobal("fetch", http);
  const view = render(<MakerAccount venue={at.venue} pair={at.pair} watched={watched} />);
  fireEvent.click(screen.getByText(`Maker account for ${at.venue} ${at.pair}`));
  await screen.findByRole("button", { name: "Read account" });
  return view;
}

/** The panel after reading one of the route's answers. */
async function read(name: string, at = market(name), watched: Market[] | null = [at], answer = row(name)) {
  const http = vi.fn().mockResolvedValueOnce(reply(answer));
  await panel(http, at, watched);
  press("Read account");
  await waitFor(() => expect(results() ?? screen.queryByRole("alert")).toBeTruthy());
  return http;
}

/** Only a read is on offer: nothing about the account is shown or can be sent. */
function onlyRead() {
  expect(results()).toBeNull();
  for (const name of ["Start account", "Step on the newest book", "Request close"])
    expect(screen.queryByRole("button", { name })).toBeNull();
  expect(screen.getByRole("button", { name: "Read account" })).toBeTruthy();
}

function pending() {
  let settle: (response: Response) => void = () => {};
  const answer = new Promise<Response>((resolve) => (settle = resolve));
  return { answer, settle: (response: Response) => act(async () => settle(response)) };
}

it("reads nothing until asked, and a read that finds no account offers the start", async () => {
  const http = vi.fn().mockResolvedValueOnce(route("not_found"));
  await panel(http);
  expect(http).not.toHaveBeenCalled();
  expect(screen.getByText(/Nothing advances by itself, no order leaves this computer/)).toBeTruthy();
  expect(screen.getByText(/paper estimates from recorded books, not real fills or market performance/)).toBeTruthy();
  expect(screen.getByText(/Queue position and the size really available at a price are unknown/)).toBeTruthy();
  expect(screen.queryByRole("group", { name: "Settings for a new account" })).toBeNull();
  press("Read account");
  await waitFor(() => expect(status()).toBe("This market has no maker account yet."));
  expect(http).toHaveBeenCalledWith(
    ROUTE,
    expect.objectContaining({
      method: "POST",
      cache: "no-store",
      credentials: "same-origin",
      redirect: "error",
      body: '{"action":"read","venue":"coinbase","pair":"ETH-USD"}',
      headers: expect.objectContaining({ "Content-Type": "application/json", "X-Krellbot-CSRF": "csrf" }),
    }),
  );
  expect(screen.getByRole("group", { name: "Settings for a new account" })).toBeTruthy();
  expect(screen.getByText(/A start needs a book of this pair recorded in the last 30 seconds/)).toBeTruthy();
  expect(screen.getByText(/Starting cash must cover the units per quote at the pair's price, with the fee, or no bid is placed\./)).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("starts an account, steps it, closes it and shows the bids it sells into, each step carrying the receipt last read", async () => {
  const flow = ["start", "bid", "partial", "both", "closing", "selling", "no_bids", "closed"];
  const http = vi.fn().mockResolvedValueOnce(route("not_found"));
  for (const name of flow) http.mockResolvedValueOnce(reply(row(name)));
  await panel(http);
  press("Read account");
  await screen.findByRole("group", { name: "Settings for a new account" });
  fireEvent.change(screen.getByLabelText("Units per quote"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Reprice threshold (bps)"), { target: { value: "1000" } });
  press("Start account");
  await waitFor(() => expect(status()).toBe("Account started · Active · 1 book read · No quotes · Units 0 · Cash 1000"));
  expect(sent(http, 1)).toEqual({
    action: "start",
    venue: "coinbase",
    pair: "ETH-USD",
    settings: { cash: "1000", quantity: "2", max_inventory: "3", lifetime: 4, reprice_bps: 1000 },
  });
  expect(screen.getByText(/^The starting book placed nothing\./)).toBeTruthy();
  expect(screen.queryByRole("group", { name: "Settings for a new account" })).toBeNull();
  for (const [i, name] of ["bid", "partial", "both"].entries()) {
    press("Step on the newest book");
    await waitFor(() => expect(status()).toBe("Stepped · " + stageOf(name)));
    expect(sent(http, i + 2)).toEqual({ action: "advance", ...ETH, receipt: answers[flow[i]].receipt });
  }
  // The bid and the offer rest; the amounts are the engine's own strings.
  const quotes = table("Resting paper quotes");
  expect(quotes.getAllByRole("row").map((r) => r.textContent)).toEqual([
    "QuoteOrderPriceUnits leftPlaced at bookAhead, at most",
    "Bid1991.0000000020",
    "Offer21011.0000000042",
  ]);
  expect(screen.getByText("Cash 899.81200000, of which 100.18800000000 is held back for the bid.")).toBeTruthy();
  expect(screen.getByText("Units held 1.00000000, of which 1.00000000 are held back for the offer.")).toBeTruthy();
  expect(screen.getByText(/^Realized after fees -1\.18800000: /).textContent).toMatch(/not market performance/);
  // The close waits for the typed word.
  const close = screen.getByRole("button", { name: "Request close" }) as HTMLButtonElement;
  fireEvent.change(screen.getByLabelText(/^Type CLOSE to /), { target: { value: "close" } });
  expect(close.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText(/^Type CLOSE to /), { target: { value: "CLOSE" } });
  expect(close.disabled).toBe(false);
  press("Request close");
  await waitFor(() => expect(status()).toBe("Close requested · " + stageOf("closing")));
  expect(sent(http, 5)).toEqual({ action: "close", ...ETH, receipt: answers.both.receipt });
  expect(screen.getByText(/each step sells what the account holds into the bids that book shows/)).toBeTruthy();
  expect(table("Order events in the last step").getAllByText("Cancelled: close")).toHaveLength(2);
  expect(screen.queryByLabelText(/^Type CLOSE to /)).toBeNull();
  // Each later step sells into the bids its book shows, and says which.
  press("Step on the newest book");
  await waitFor(() => expect(status()).toBe("Stepped · " + stageOf("selling")));
  expect(sent(http, 6)).toEqual({ action: "advance", ...ETH, receipt: answers.closing.receipt });
  expect(screen.getByText(/^This step sold 0\.50000000 at 99 into the bids this book showed/)).toBeTruthy();
  expect(table("Simulated fills in the last step").getAllByRole("row")[1].textContent).toBe(
    "CloseSale into a bid0.50000000990.594000000.50000000 at 99948.718000000.50000000",
  );
  press("Step on the newest book");
  await waitFor(() => expect(status()).toBe("Stepped · " + stageOf("no_bids")));
  expect(screen.getByText(/^Nothing sold: this book showed no bid size that earlier steps had not already sold into\./)).toBeTruthy();
  press("Step on the newest book");
  await waitFor(() => expect(status()).toBe("Stepped · " + stageOf("closed")));
  expect(sent(http, 8)).toEqual({ action: "advance", ...ETH, receipt: answers.no_bids.receipt });
  expect(screen.getByText(/sold 0\.50000000 at 98 .* Nothing is left, so the account is closed\./)).toBeTruthy();
  expect(screen.getByText(/This account takes no more steps\./)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Step on the newest book" })).toBeNull();
  expect(http).toHaveBeenCalledTimes(9);
});

function stageOf(name: string) {
  const a = answers[name];
  const quotes = [...a.quotes].sort((x: Row, y: Row) => (x.side === "buy" ? -1 : 1) - (y.side === "buy" ? -1 : 1));
  const shown = quotes.length
    ? quotes.map((x: Row) => `${x.side === "buy" ? "Bid" : "Offer"} ${x.remaining} at ${x.price}`).join(" · ")
    : "No quotes";
  const status = { active: "Active", closing: "Closing", closed: "Closed" }[a.status as string];
  return `${status} · ${a.books_read} book${a.books_read === 1 ? "" : "s"} read · ${shown} · Units ${a.inventory} · Cash ${a.cash}`;
}

it.each(Object.keys(answers))("checks the route's %s answer in full and shows it", async (name) => {
  await read(name);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(results()?.textContent).toBe("Account after book #" + answers[name].last_book.sequence);
  expect(status()).toBe(stageOf(name));
});

const tampered: [string, string, (a: Row) => void][] = [
  ["another venue's", "bid", (a) => (a.venue = "kraken")],
  ["another market's account id", "bid", (a) => (a.account_id = answers.kraken_bid.account_id)],
  ["an extra field", "bid", (a) => (a.extra = true)],
  ["another fill model", "bid", (a) => (a.fill_model.version = 2)],
  ["a fee off the account's rate", "partial", (a) => (a.step.fills[0].fee = "1.18")],
  ["cash that does not follow its fills", "partial", (a) => ((a.cash = "899.812001"), (a.realized_after_fees = "-1.187999"))],
  ["units that do not follow its fills", "partial", (a) => (a.step.fills[0].inventory = "0.50000000")],
  ["a realized result that does not add up", "both", (a) => (a.realized_after_fees = "-1.188001")],
  ["cash held back that is not the bid's", "both", (a) => (a.reserved_cash = "100.18")],
  ["units held back that are not the offer's", "both", (a) => (a.reserved_units = "0.5")],
  ["a resting quote its last event does not show", "both", (a) => ((a.quotes[1].remaining = "0.5"), (a.reserved_units = "0.5"))],
  ["a resting quote larger than the units per quote", "both", (a) => (a.settings.quantity = "0.5")],
  ["a quote still resting on the book that ends its lifetime", "both", (a) => (a.settings.lifetime = 2)],
  [
    "a bid priced at the offer",
    "gap",
    (a) => ((a.quotes[0].price = "102"), (a.step.events[2].price = "102"), (a.reserved_cash = "206.448")),
  ],
  ["a step book that is not the last book", "bid", (a) => (a.step.book.best_bid = "98")],
  ["a crossed book", "bid", (a) => ((a.last_book.best_bid = "101"), (a.step.book.best_bid = "101"))],
  ["a sale into a level at another price", "selling", (a) => (a.step.fills[0].levels[0][0] = "98")],
  ["a closing account that holds nothing", "closed", (a) => (a.status = "closing")],
  ["a closed account that still quotes", "both", (a) => (a.status = "closed")],
  [
    "a start that placed a quote",
    "start",
    (a) => ((a.quotes = [{ ...answers.bid.quotes[0], placed: a.last_book.sequence }]), (a.reserved_cash = "200.376")),
  ],
  ["a book-limit cancel on an account still active", "near_limit", (a) => (a.status = "active")],
  ["a sale into a bid by an account still active", "selling", (a) => (a.status = "active")],
  ["a bid cancelled as frozen on a book that could bid", "blocked", (a) => (a.step.blocked = false)],
  ["an end-of-window cancel", "closing", (a) => (a.step.events[0].reason = "end_of_window")],
];

it.each(tampered)("shows nothing from a read whose answer has %s", async (_name, base, change) => {
  const answer = row(base);
  change(answer);
  await read(base, market(base), [market(base)], answer);
  expect(alert()).toBe(UNCHECKED);
  onlyRead();
});

it("accepts a quote one book short of its lifetime, and one of exactly the units per quote", async () => {
  const answer = row("both");
  answer.settings = { ...answer.settings, lifetime: 3, quantity: "1" };
  await read("both", ETH, [ETH], answer);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(results()).toBeTruthy();
});

it("counts a quote's lifetime in recorded books, not in the books the account has read", async () => {
  await read("both", ETH, [ETH], { ...row("both"), books_read: 10 });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(results()).toBeTruthy();
});

it.each<[string, () => Promise<Response>]>([
  ["is lost", () => Promise.reject(new TypeError("Failed to fetch"))],
  ["fails its checks", () => Promise.resolve(reply({ ...row("partial"), venue: "kraken" }))],
  ["is an answer for an earlier step", () => Promise.resolve(reply(row("bid")))],
  ["repeats the receipt it was sent", () => Promise.resolve(reply({ ...row("partial"), receipt: answers.bid.receipt }))],
  ["skips a book", () => Promise.resolve(reply(row("both")))],
  ["is the answer to a close", () => Promise.resolve(reply({ ...row("closing"), books_read: 3 }))],
  ["has a code the panel does not know", () => Promise.resolve(refused("maker_something_new"))],
  ["is a server error without the route's body", () => Promise.resolve(new Response("Internal Server Error", { status: 500 }))],
])("a step whose answer %s leaves only a read and is never sent again", async (_name, answer) => {
  const http = vi.fn().mockResolvedValueOnce(reply(row("bid"))).mockImplementationOnce(answer);
  await panel(http);
  press("Read account");
  await waitFor(() => expect(results()).toBeTruthy());
  press("Step on the newest book");
  await waitFor(() => expect(alert()).toBe(unclear("the step counted")));
  onlyRead();
  expect(http).toHaveBeenCalledTimes(2);
});

it("a start or close whose answer can't be checked says it can't tell whether it counted", async () => {
  const http = vi
    .fn()
    .mockResolvedValueOnce(route("not_found"))
    .mockResolvedValueOnce(reply({ ...row("start"), pair: "BTC-USD" }))
    .mockResolvedValueOnce(reply(row("both")))
    .mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await panel(http);
  press("Read account");
  await screen.findByRole("group", { name: "Settings for a new account" });
  press("Start account");
  await waitFor(() => expect(alert()).toBe(unclear("the account started")));
  onlyRead();
  press("Read account");
  await waitFor(() => expect(results()).toBeTruthy());
  fireEvent.change(screen.getByLabelText(/^Type CLOSE to /), { target: { value: "CLOSE" } });
  press("Request close");
  await waitFor(() => expect(alert()).toBe(unclear("the close was requested")));
  onlyRead();
});

it("a second press before the answer sends nothing more", async () => {
  const step = pending();
  const http = vi.fn().mockResolvedValueOnce(reply(row("start"))).mockReturnValueOnce(step.answer);
  await panel(http);
  press("Read account");
  await waitFor(() => expect(results()).toBeTruthy());
  press("Step on the newest book");
  expect(status()).toBe("Stepping on the newest book…");
  press("Step on the newest book");
  press("Read account");
  expect(http).toHaveBeenCalledTimes(2);
  await step.settle(reply(row("bid")));
  await waitFor(() => expect(status()).toBe("Stepped · " + stageOf("bid")));
  expect(http).toHaveBeenCalledTimes(2);
});

it("another market drops a late answer for the last one", async () => {
  const late = pending();
  const http = vi.fn().mockReturnValueOnce(late.answer);
  const view = await panel(http);
  press("Read account");
  const signal = http.mock.calls[0][1].signal as AbortSignal;
  view.rerender(<MakerAccount venue="coinbase" pair="BTC-USD" watched={null} />);
  expect(signal.aborted).toBe(true);
  expect(screen.getByText("Maker account for coinbase BTC-USD")).toBeTruthy();
  await late.settle(reply(row("both")));
  expect(results()).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(status()).toBe("");
  onlyRead();
});

it("stops a request that gets no answer in time, and then offers only a read", async () => {
  const http = vi
    .fn()
    .mockResolvedValueOnce(reply(row("bid")))
    .mockImplementationOnce(
      (_url: string, init: RequestInit) =>
        new Promise<Response>((_resolve, reject) =>
          init.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError"))),
        ),
    );
  await panel(http);
  press("Read account");
  await waitFor(() => expect(results()).toBeTruthy());
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  press("Step on the newest book");
  expect(status()).toBe("Stepping on the newest book…");
  await act(async () => {
    vi.advanceTimersByTime(59_999);
  });
  expect(screen.queryByRole("alert")).toBeNull();
  await act(async () => {
    vi.advanceTimersByTime(1);
  });
  expect(alert()).toBe(unclear("the step counted"));
  onlyRead();
});

// Each of the route's real refusals, as the panel meets it: the action that met it and the account last read.
const met: Record<string, [action: string, last: string | null]> = {
  invalid_command: ["read", null],
  fill_model_changed: ["read", null],
  unreadable: ["read", null],
  book_unavailable: ["start", null],
  entries_frozen: ["start", null],
  exists: ["start", null],
  no_new_book: ["advance", "start"],
  receipt_stale: ["advance", "bid"],
  busy: ["advance", "both"],
  closed: ["advance", "no_bids"],
  history_full: ["advance", "near_limit"],
  close_requested: ["close", "both"],
};
// After these the account as last read is gone or every later step would meet the same refusal.
const forgets = new Set(["exists", "receipt_stale", "closed", "history_full", "close_requested"]);

it("meets every real refusal of the route but the read that finds nothing", () => {
  expect(new Set([...Object.keys(met), "not_found"])).toEqual(new Set(Object.keys(refusals)));
});

it.each(Object.entries(met))("says the route's %s refusal in its own words", async (name, [action, last]) => {
  const at = name === "invalid_command" ? { venue: "coinbase", pair: "ETHUSD" } : ETH;
  const http = vi.fn();
  if (action === "start") http.mockResolvedValueOnce(route("not_found"));
  if (last) http.mockResolvedValueOnce(reply(row(last)));
  http.mockResolvedValueOnce(route(name));
  await panel(http, at);
  press("Read account");
  if (action !== "read") {
    await waitFor(() => expect(results() ?? screen.queryByRole("group", { name: "Settings for a new account" })).toBeTruthy());
    if (action === "close") fireEvent.change(screen.getByLabelText(/^Type CLOSE to /), { target: { value: "CLOSE" } });
    press(action === "start" ? "Start account" : action === "advance" ? "Step on the newest book" : "Request close");
  }
  await waitFor(() => expect(screen.queryByRole("alert")).toBeTruthy());
  const words = alert();
  const { code, message } = refusals[name].answer.error;
  expect(sent(http, http.mock.calls.length - 1).action).toBe(action);
  expect(words).not.toBe(message);
  expect(words).not.toMatch(/^No confirmed answer|^No answer this page|^This page could not check/);
  expect(words).toMatch(/\.$/);
  if (action === "read" || forgets.has(name)) onlyRead();
  else if (action === "start") expect(screen.getByRole("group", { name: "Settings for a new account" })).toBeTruthy();
  else expect(results()).toBeTruthy();
  expect(code).toMatch(/^(invalid_maker_command|maker_\w+)$/);
});

it("tells a step that finds no usable book to record due books again", async () => {
  const http = vi.fn().mockResolvedValueOnce(reply(row("bid"))).mockResolvedValueOnce(route("book_unavailable"));
  await panel(http);
  press("Read account");
  await waitFor(() => expect(results()).toBeTruthy());
  press("Step on the newest book");
  await waitFor(() => expect(alert()).toMatch(/^No recorded book this account can use was found, so nothing changed\./));
  expect(alert()).toMatch(/choose Record due books again, then step\.$/);
  expect(results()).toBeTruthy();
});

it.each<[string, Response, string]>([
  ["a login Tailscale no longer knows", reply({ detail: "Not authenticated" }, 401), "This page's session has ended. Reload the page and log in again, then read the account."],
  ["a read-only Tailscale session", reply({ code: "remote_read_only" }, 403), "This Tailscale session is read-only, so it can't use a maker account. Use a local session on this computer."],
  ["an ended session", reply({ detail: "CSRF token missing or invalid" }, 403), "This page's session has ended. Reload the page, then read the account again."],
])("the session gate's refusal for %s changes nothing", async (_name, answer, words) => {
  const http = vi.fn().mockResolvedValueOnce(reply(row("bid"))).mockResolvedValueOnce(answer);
  await panel(http);
  press("Read account");
  await waitFor(() => expect(results()).toBeTruthy());
  press("Step on the newest book");
  await waitFor(() => expect(alert()).toBe(words));
  expect(results()).toBeTruthy();
  expect(screen.getByRole("button", { name: "Step on the newest book" })).toBeTruthy();
});

it("sends lifetime and the threshold as whole numbers, and refuses others before sending", async () => {
  const http = vi.fn().mockResolvedValueOnce(route("not_found"));
  await panel(http);
  press("Read account");
  await screen.findByRole("group", { name: "Settings for a new account" });
  fireEvent.change(screen.getByLabelText("Lifetime (later books)"), { target: { value: "4.5" } });
  press("Start account");
  expect(alert()).toBe(
    "Lifetime and the reprice threshold are whole numbers: lifetime 1 to 63 later books, the threshold 0 to 10,000 bps.",
  );
  fireEvent.change(screen.getByLabelText("Starting cash"), { target: { value: "1".repeat(5000) } });
  fireEvent.change(screen.getByLabelText("Lifetime (later books)"), { target: { value: "4" } });
  press("Start account");
  expect(alert()).toMatch(/^These settings are too long to send\./);
  fireEvent.change(screen.getByLabelText("Starting cash"), { target: { value: "" } });
  expect((screen.getByRole("button", { name: "Start account" }) as HTMLButtonElement).disabled).toBe(true);
  expect(http).toHaveBeenCalledTimes(1);
});

it("says when the pair the account reads is off the watch list, and which spelling it reads", async () => {
  await read("kraken_bid", { venue: "kraken", pair: "XBTUSD" }, [{ venue: "kraken", pair: "XBTUSD" }]);
  expect(screen.getByText(/^This account started as XXBTZUSD and reads only books recorded under that spelling\./)).toBeTruthy();
  expect(screen.getByText(/^XXBTZUSD is not on the watch list, so no new books are recorded for this account\./)).toBeTruthy();
  cleanup();
  await read("kraken_bid", { venue: "kraken", pair: "XBTUSD" }, [{ venue: "kraken", pair: "XXBTZUSD" }]);
  expect(screen.queryByText(/not on the watch list/)).toBeNull();
  cleanup();
  await read("bid", ETH, null);
  expect(screen.queryByText(/not on the watch list/)).toBeNull();
  expect(screen.queryByText(/reads only books recorded under that spelling/)).toBeNull();
  cleanup();
  await read("closed", ETH, []);
  expect(screen.queryByText(/not on the watch list/)).toBeNull();
});

it("says why a book did not follow, could not bid, or closed the account near its book limit", async () => {
  await read("gap");
  expect(screen.getByText(/^This book did not follow the last one read/)).toBeTruthy();
  expect(table("Order events in the last step").getAllByText("Cancelled: book did not follow")).toHaveLength(2);
  cleanup();
  await read("blocked");
  expect(screen.getByText(/^This book could not bid: any resting bid was withdrawn before it was read/)).toBeTruthy();
  expect(screen.getByText(/A bid needs, among other things, .* On Windows, .* can also keep the bid out\.$/)).toBeTruthy();
  expect(table("Order events in the last step").getByText("Cancelled: could not bid")).toBeTruthy();
  expect(table("Simulated fills in the last step").getByText("Offer")).toBeTruthy();
  cleanup();
  await read("near_limit");
  expect(
    screen.getByText(
      "The account came within 1% of its 10,000-book limit, so it closed itself: any bid was withdrawn before this " +
        "book was read, and any offer still resting once it was read was then cancelled.",
    ),
  ).toBeTruthy();
  expect(table("Order events in the last step").getByText("Cancelled: could not bid")).toBeTruthy();
  expect(table("Order events in the last step").getByText("Cancelled: book limit")).toBeTruthy();
  expect(screen.getByText(/Keep stepping until it reads closed\.$/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Step on the newest book" })).toBeTruthy();
  cleanup();
  await read("closed_flat");
  expect(screen.getByText("Closed: the account held no units, so the close ended it.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Step on the newest book" })).toBeNull();
});

it.each(["selling", "no_bids", "near_limit"])(
  "offers and asks for no step once the %s account has read its 10,000 books",
  async (name) => {
    await read(name, ETH, [], { ...row(name), books_read: 10_000 });
    expect(screen.getByText(/^This account has read its limit of 10,000 books, so it takes no more steps/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Step on the newest book" })).toBeNull();
    const words = screen.getByRole("region", { name: "Maker account for coinbase ETH-USD" }).textContent ?? "";
    expect(words).not.toMatch(/Keep stepping|From the next book|next step|not on the watch list/);
  },
);

it("keeps one status region, moves focus to the outcome and announces errors", async () => {
  const http = vi.fn().mockResolvedValueOnce(reply(row("bid"))).mockResolvedValueOnce(route("no_new_book"));
  await panel(http);
  const region = screen.getByRole("region", { name: "Maker account for coinbase ETH-USD" });
  expect(within(region).getAllByRole("status")).toHaveLength(1);
  const button = screen.getByRole("button", { name: "Read account" });
  button.focus();
  fireEvent.click(button);
  await waitFor(() => expect(document.activeElement).toBe(results()));
  expect(within(region).getAllByRole("status")).toHaveLength(1);
  const step = screen.getByRole("button", { name: "Step on the newest book" });
  step.focus();
  fireEvent.click(step);
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("alert")));
  expect(alert()).toMatch(/^Nothing has been recorded under the account's pair since its last step/);
  expect(results()).toBeTruthy();
});
