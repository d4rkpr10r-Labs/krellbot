import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SpotBooks } from "./SpotBooks";

vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const observed_ms = 1789999900000;
const recent = [
  { sequence: 1, source_sequence: null, observed_ms, gap: null },
  { sequence: 2, source_sequence: null, observed_ms: observed_ms + 15000, gap: "invalid_book" },
];
// A later read lists five newer observations, so snapshot #1 is no longer among them.
const later = [3, 4, 5, 6, 7].map((n) => ({
  sequence: n,
  source_sequence: null,
  observed_ms: observed_ms + 15000 * (n - 1),
  gap: null,
}));
const market = { venue: "kraken", pair: "XXBTZUSD" };
const sha = "a".repeat(64);
const leg = (price: string, quantity: string, fee: string) => ({ price, quantity, fee });
const receipt = {
  schema_version: "1",
  ...market,
  sequence: 1,
  observed_ms,
  side: "buy",
  limit: null,
  status: "partial",
  fee: "0.802",
  fee_bps: 40,
  cash_delta: "-201.302",
  requested: "5",
  filled: "2",
  remaining: "3",
  unfilled_because: "end_of_recorded_depth",
  legs: [leg("100.25", "2", "0.802")],
  receipt_sha256: sha,
  book_sha256: sha,
  fill_model: { id: "depth_constrained", size: "observed_depth_only", version: 1 },
};
const unavailable = "Estimate unavailable. Refresh the recording and try again.";

async function open(reply: Response | Promise<Response> | Error, limit = "") {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ schema_version: "1", items: [{ ...market, recent }] }));
  if (reply instanceof Error) fetch.mockRejectedValueOnce(reply);
  else fetch.mockResolvedValueOnce(reply);
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByText("Simulate against recorded depth"));
  expect((await screen.findByRole("option", { name: /#2/ })).hasAttribute("disabled")).toBe(true);
  fireEvent.change(screen.getByLabelText("Book sequence"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "5" } });
  if (limit) fireEvent.change(screen.getByLabelText("Limit price (optional)"), { target: { value: limit } });
  const button = screen.getByRole("button", { name: "Simulate fill" });
  button.focus();
  fireEvent.click(button);
  return fetch;
}

// The estimate's own disclosure: the recorder above it has a status region of its own.
const depth = () => screen.getByText("Simulate against recorded depth").closest("details") as HTMLElement;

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

it("reports the observed partial fill and remaining size and drops stale results", async () => {
  const fetch = await open(Response.json(receipt));
  expect((await screen.findByText(/2 of 5 would fill/)).textContent).toMatch(
    /3 unfilled because the recorded levels ran out/,
  );
  expect(screen.getByText(/estimate from one recorded book/)).toBeTruthy();
  expect(screen.getByText(/-201.302/).textContent).toContain("0.802");
  const [url, req] = fetch.mock.calls[1];
  expect(url).toBe("/api/v1/paper/depth-fill");
  expect(JSON.parse(req.body)).toEqual({ ...market, sequence: 1, side: "buy", limit: null, quantity: "5" });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "4" } });
  expect(screen.queryByText(/2 of 5/)).toBeNull();
});

it("says in the status a screen reader hears that the fill and the quote change are estimates", async () => {
  await open(Response.json(receipt));
  await screen.findByText(/2 of 5 would fill/);
  const status = within(depth()).getByRole("status");
  expect(status.textContent).toMatch(/^2 of 5 would fill \(estimate\)/);
  expect(status.textContent).toMatch(/Estimated quote change -201\.302/);
  expect(status.textContent).not.toMatch(/Filled/);
  // It names the snapshot it came from, to the second.
  expect(status.textContent).toMatch(/From snapshot #1, recorded .*:40 [AP]M/);
});

it("mounts the estimate's status region before it holds text, so a new estimate is announced", async () => {
  const { answer, settle } = pending();
  await open(answer);
  const status = within(depth()).getByRole("status");
  expect(status.textContent).toBe("");
  await settle(Response.json(receipt));
  expect(within(depth()).getByRole("status")).toBe(status);
  expect(status.textContent).toMatch(/2 of 5 would fill/);
});

it("shows each snapshot's time to the second and gives the disclosure the shared 44px summary", async () => {
  await open(Response.json(receipt));
  expect(screen.getByRole("option", { name: /^#1 / }).textContent).toMatch(/:40 [AP]M$/);
  expect(screen.getByRole("option", { name: /^#2 / }).textContent).toMatch(/:55 [AP]M$/);
  expect(depth().className).toBe("kbot-paper-runs__export-details");
});

it("keeps the typed order, the chosen snapshot and its estimate when a refresh drops that snapshot", async () => {
  const fetch = await open(Response.json(receipt));
  await screen.findByText(/2 of 5 would fill/);
  const status = within(depth()).getByRole("status");
  fetch.mockResolvedValueOnce(Response.json({ schema_version: "1", items: [{ ...market, recent: later }] }));
  fireEvent.click(screen.getByRole("button", { name: "Refresh recordings" }));
  expect(await screen.findByRole("option", { name: /^#7 / })).toBeTruthy();
  expect(screen.queryAllByText(/^#1 /, { selector: "li" })).toEqual([]);
  expect((screen.getByLabelText("Book sequence") as HTMLSelectElement).value).toBe("1");
  expect(screen.getByRole("option", { name: /^#1 / }).textContent).toMatch(/:40 [AP]M$/);
  expect((screen.getByLabelText("Base quantity") as HTMLInputElement).value).toBe("5");
  expect(within(depth()).getByRole("status")).toBe(status);
  expect(status.textContent).toMatch(/2 of 5 would fill \(estimate\)/);
  expect(status.textContent).toMatch(/From snapshot #1, recorded .*:40 [AP]M/);
});

it("checks each answer against the snapshot as chosen, even after a refresh drops it from the list", async () => {
  const { answer, settle } = pending();
  const fetch = await open(answer);
  fetch.mockResolvedValueOnce(Response.json({ schema_version: "1", items: [{ ...market, recent: later }] }));
  fireEvent.click(screen.getByRole("button", { name: "Refresh recordings" }));
  await screen.findByRole("option", { name: /^#7 / });
  // The estimate that was running during the refresh still shows.
  await settle(Response.json(receipt));
  expect(screen.getByText(/2 of 5 would fill/)).toBeTruthy();
  // So does a new estimate for the same snapshot, which the list no longer shows.
  fetch.mockResolvedValueOnce(Response.json(receipt));
  fireEvent.click(screen.getByRole("button", { name: "Simulate fill" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Simulate fill" }).getAttribute("aria-disabled")).toBe("false"),
  );
  expect(fetch).toHaveBeenCalledTimes(4);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(within(depth()).getByRole("status").textContent).toMatch(/2 of 5 would fill.*From snapshot #1/);
  // An answer about another recording of #1 does not match the snapshot as it was chosen.
  fetch.mockResolvedValueOnce(Response.json({ ...receipt, observed_ms: observed_ms + 1000 }));
  fireEvent.click(screen.getByRole("button", { name: "Simulate fill" }));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(within(depth()).getByRole("status").textContent).toBe("");
});

it("never presents a mismatched snapshot as a fill", async () => {
  await open(Response.json({ ...receipt, sequence: 99 }));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(screen.queryByText(/2 of 5/)).toBeNull();
});

it("names the limit price when it left size unfilled", async () => {
  await open(Response.json({ ...receipt, limit: "100.25", unfilled_because: "limit_price" }), "100.25");
  expect((await screen.findByText(/2 of 5 would fill/)).textContent).toMatch(
    /3 unfilled because of the limit price/,
  );
});

it("explains a refused snapshot and a read-only session", async () => {
  await open(Response.json({ code: "recorded_depth_unavailable" }, { status: 409 }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/can't be used/);
  cleanup();
  await open(Response.json({ code: "remote_read_only" }, { status: 403 }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/read-only/);
});

it("groups the order fields with a hairline like the intrabar check and names the paper venue's rate", async () => {
  await open(Response.json(receipt));
  expect(screen.getByRole("group", { name: "Historical order" }).className).toBe("kbot-paper-runs__intrabar");
  expect(screen.getByText(/charged the paper venue's taker rate, exactly/)).toBeTruthy();
});

it("keeps focus on Simulate fill while the estimate runs and sends it once", async () => {
  const { answer, settle } = pending();
  const fetch = await open(answer);
  const fields = screen.getByRole("group", { name: "Historical order" });
  const button = fields.querySelector("button") as HTMLButtonElement;
  expect(document.activeElement).toBe(button);
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect(button.textContent).toBe("Simulating…");
  expect(fields.hasAttribute("disabled")).toBe(false);
  fireEvent.click(button);
  expect(fetch).toHaveBeenCalledTimes(2);
  await settle(Response.json(receipt));
  expect(screen.getByText(/2 of 5 would fill/)).toBeTruthy();
  expect(document.activeElement).toBe(button);
  expect(button.textContent).toBe("Simulate fill");
  expect(button.getAttribute("aria-disabled")).toBe("false");
});

it.each([
  ["Book sequence", ""],
  ["Side", "sell"],
  ["Base quantity", "4"],
  ["Limit price (optional)", "100"],
])("stops the running estimate when %s changes, so its late answer never shows", async (label, value) => {
  const { answer, settle } = pending();
  const fetch = await open(answer);
  const { signal } = fetch.mock.calls[1][1];
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
  expect(signal.aborted).toBe(true);
  await settle(Response.json(receipt));
  expect(screen.queryByText(/2 of 5/)).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByRole("button", { name: "Simulate fill" }).getAttribute("aria-disabled")).toBe("false");
});

it.each([
  [
    "the answer is a web page",
    () => new Response("<!doctype html><p>Proxy error</p>", { headers: { "Content-Type": "text/html" } }),
  ],
  ["the answer has no body", () => new Response(null)],
  ["the answer is JSON null", () => Response.json(null)],
  ["the request fails", () => new TypeError("Failed to fetch")],
])("shows fixed wording, never the raw error, when %s", async (_, reply) => {
  await open(reply());
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(screen.queryByText(/of 5/)).toBeNull();
});

it.each([
  ["an inherited reason", { unfilled_because: "constructor" }],
  ["a fee rate that is an object", { fee_bps: { bps: 40 } }],
  ["a fee rate that is not a whole number", { fee_bps: 40.5 }],
  ["a level whose price is an object", { legs: [{ ...leg("100.25", "2", "0.802"), price: { value: "1" } }] }],
  ["a level that is null", { legs: [null] }],
  ["more filled than requested", { filled: "9" }],
  ["filled and unfilled sizes that do not add up to the request", { remaining: "4" }],
  [
    "levels that do not add up to the filled size",
    { legs: [leg("100.25", "1", "0.401")], fee: "0.401", cash_delta: "-100.651" },
  ],
  ["a fee that is not the sum of the level fees", { fee: "0.9" }],
  [
    "a level fee that is not its notional at the rate",
    { legs: [leg("100.25", "2", "0.9")], fee: "0.9", cash_delta: "-201.4" },
  ],
  ["a quote change that does not follow from the levels", { cash_delta: "-200" }],
  [
    "levels out of price order",
    { legs: [leg("100.25", "1", "0.401"), leg("100", "1", "0.4")], fee: "0.801", cash_delta: "-201.051" },
  ],
  ["a status that contradicts the fill", { status: "unfilled" }],
  ["a limit reason without a limit", { unfilled_because: "limit_price" }],
  ["a hash that is not text", { book_sha256: [sha] }],
])("refuses an answer with %s", async (_, change) => {
  await open(Response.json({ ...receipt, ...change }));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(screen.queryByText(/of 5/)).toBeNull();
});

it("refuses an answer with a level past the limit", async () => {
  await open(Response.json({ ...receipt, limit: "100", unfilled_because: "limit_price" }), "100");
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(screen.queryByText(/of 5/)).toBeNull();
});
