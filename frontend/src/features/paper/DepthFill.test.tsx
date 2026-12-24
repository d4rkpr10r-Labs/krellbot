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

// Shared depth: one recorded ask of 2 at 100.25. A competing order takes 1 first, so the first of two
// orders for 2 fills 1 and the second fills nothing.
const queue = {
  model: "fifo_takers_v1",
  ahead: "1",
  ahead_filled: "1",
  order_quantity: "2",
  repeats: 2,
  orders: [
    { filled: "1", remaining: "1" },
    { filled: "0", remaining: "2" },
  ],
};
const shared = {
  ...receipt,
  requested: "4",
  filled: "1",
  remaining: "3",
  fee: "0.401",
  cash_delta: "-100.651",
  legs: [{ ...leg("100.25", "1", "0.401"), order: 1 }],
  queue,
};

async function openShared(reply: Response | Promise<Response>, { quantity = "2", ahead = "1", repeats = "2" } = {}) {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ schema_version: "1", items: [{ ...market, recent }] }));
  fetch.mockResolvedValueOnce(reply);
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByText("Simulate against recorded depth"));
  const toggle = (await screen.findByRole("checkbox", { name: "Share depth in arrival order" })) as HTMLInputElement;
  expect(toggle.checked).toBe(false);
  expect(screen.queryByLabelText("Competing quantity ahead")).toBeNull();
  fireEvent.click(toggle);
  fireEvent.change(screen.getByLabelText("Book sequence"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: quantity } });
  fireEvent.change(screen.getByLabelText("Competing quantity ahead"), { target: { value: ahead } });
  fireEvent.change(screen.getByLabelText("Number of identical orders"), { target: { value: repeats } });
  fireEvent.click(screen.getByRole("button", { name: "Simulate fill" }));
  return { fetch, toggle };
}

it("keeps shared depth off until chosen and shows the competing and queued fills apart", async () => {
  const { fetch, toggle } = await openShared(Response.json(shared));
  expect((await screen.findByText(/1 of 4 would fill/)).textContent).toMatch(
    /3 unfilled because the recorded levels ran out/,
  );
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
    ...market,
    sequence: 1,
    side: "buy",
    quantity: "2",
    limit: null,
    queue: { model: "fifo_takers_v1", ahead: "1", repeats: 2 },
  });
  const status = within(depth()).getByRole("status");
  expect(status.textContent).toMatch(/Consumed ahead of your orders · 1/);
  expect(status.textContent).toMatch(/Order 1 · 1 would fill · 1 unfilled/);
  expect(status.textContent).toMatch(/Order 2 · 0 would fill · 2 unfilled/);
  expect(within(status).getByRole("listitem").textContent).toBe("Order 1 · 1 at 100.25 · Fee 0.401");
  fireEvent.click(toggle);
  expect(status.textContent).toBe("");
  expect(screen.queryByLabelText("Competing quantity ahead")).toBeNull();
});

it("accepts a later order that starts on the level the order before it only partly took", async () => {
  const legs = [
    { ...leg("100", "1", "0.4"), order: 1 },
    { ...leg("100", "0.5", "0.2"), order: 2 },
    { ...leg("101", "0.5", "0.202"), order: 2 },
  ];
  const orders = [
    { filled: "1", remaining: "0" },
    { filled: "1", remaining: "0" },
  ];
  const answer = {
    ...shared,
    status: "filled",
    requested: "2",
    filled: "2",
    remaining: "0",
    unfilled_because: null,
    fee: "0.802",
    cash_delta: "-201.302",
    legs,
    queue: { ...queue, ahead: "0", ahead_filled: "0", order_quantity: "1", orders },
  };
  const { fetch } = await openShared(Response.json(answer), { quantity: "1", ahead: "0" });
  expect((await screen.findByText(/2 of 2 would fill/)).textContent).toMatch(/0 unfilled$/);
  const items = within(within(depth()).getByRole("status")).getAllByRole("listitem");
  expect(items.map((item) => item.textContent)).toEqual([
    "Order 1 · 1 at 100 · Fee 0.4",
    "Order 2 · 0.5 at 100 · Fee 0.2",
    "Order 2 · 0.5 at 101 · Fee 0.202",
  ]);
  expect(JSON.parse(fetch.mock.calls[1][1].body).queue).toEqual({ model: "fifo_takers_v1", ahead: "0", repeats: 2 });
});

it.each([
  [
    "a later order filled after an earlier one was left short",
    {
      filled: "2",
      remaining: "2",
      fee: "0.802",
      cash_delta: "-201.302",
      legs: [
        { ...leg("100.25", "1", "0.401"), order: 1 },
        { ...leg("100.25", "1", "0.401"), order: 2 },
      ],
      queue: { ...queue, orders: [queue.orders[0], { filled: "1", remaining: "1" }] },
    },
  ],
  [
    "one order taking a level twice",
    {
      filled: "2",
      remaining: "2",
      fee: "0.802",
      cash_delta: "-201.302",
      legs: [
        { ...leg("100.25", "1", "0.401"), order: 1 },
        { ...leg("100.25", "1", "0.401"), order: 1 },
      ],
      queue: { ...queue, orders: [{ filled: "2", remaining: "0" }, queue.orders[1]] },
    },
  ],
  [
    "orders out of arrival order",
    {
      filled: "3",
      remaining: "1",
      fee: "1.2025",
      cash_delta: "-301.8275",
      legs: [
        { ...leg("100.125", "1", "0.4005"), order: 2 },
        { ...leg("100.25", "2", "0.802"), order: 1 },
      ],
      queue: { ...queue, orders: [{ filled: "2", remaining: "0" }, { filled: "1", remaining: "1" }] },
    },
  ],
  ["a level with no order", { legs: [leg("100.25", "1", "0.401")] }],
  ["a level for an order that was not sent", { legs: [{ ...leg("100.25", "1", "0.401"), order: 3 }] }],
  [
    "an order whose fill is not its levels",
    { queue: { ...queue, orders: [{ filled: "0.5", remaining: "1.5" }, queue.orders[1]] } },
  ],
  [
    "an order whose sizes do not add up to the order",
    { queue: { ...queue, orders: [queue.orders[0], { filled: "0", remaining: "1" }] } },
  ],
  ["a total that is not every order together", { requested: "5", remaining: "4" }],
  ["more taken ahead than the competing order", { queue: { ...queue, ahead_filled: "2" } }],
  // The true answer for 0.5 ahead on the same book, so only its echo of the size ahead can refuse it.
  [
    "another size ahead",
    {
      filled: "1.5",
      remaining: "2.5",
      fee: "0.6015",
      cash_delta: "-150.9765",
      legs: [{ ...leg("100.25", "1.5", "0.6015"), order: 1 }],
      queue: {
        ...queue,
        ahead: "0.5",
        ahead_filled: "0.5",
        orders: [{ filled: "1.5", remaining: "0.5" }, queue.orders[1]],
      },
    },
  ],
  // Its totals follow the three orders it names, but it lists the two that were sent. A true answer for
  // three orders would list three, and the count of orders would refuse it even without the echo.
  ["another number of orders", { requested: "6", remaining: "5", queue: { ...queue, repeats: 3 } }],
  // The true answer for two orders of 3 on the same book, so only its echo of the order size can refuse it.
  [
    "another order size",
    {
      requested: "6",
      remaining: "5",
      queue: {
        ...queue,
        order_quantity: "3",
        orders: [
          { filled: "1", remaining: "2" },
          { filled: "0", remaining: "3" },
        ],
      },
    },
  ],
  ["a phantom extra order that fills nothing", { queue: { ...queue, orders: [...queue.orders, queue.orders[1]] } }],
  ["an order left out", { queue: { ...queue, orders: [queue.orders[0]] } }],
  ["no shared scenario", { queue: undefined }],
])("refuses a shared answer with %s", async (_, change) => {
  await openShared(Response.json({ ...shared, ...change }));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(screen.queryByText(/of 4/)).toBeNull();
  expect(within(depth()).getByRole("status").textContent).toBe("");
});

it("refuses a shared answer to a single order", async () => {
  // The scenario is the order that was sent: one order of 5 with nothing ahead, and every amount agrees.
  // Its levels name no order, as a single order's do, so only the scenario never sent can refuse it.
  const alone = { ...queue, ahead: "0", ahead_filled: "0", order_quantity: "5", repeats: 1 };
  await open(Response.json({ ...receipt, queue: { ...alone, orders: [{ filled: "2", remaining: "3" }] } }));
  expect((await screen.findByRole("alert")).textContent).toBe(unavailable);
  expect(screen.queryByText(/of 5/)).toBeNull();
});

it.each([
  ["Share depth in arrival order", null],
  ["Competing quantity ahead", "2"],
  ["Number of identical orders", "3"],
])("stops the running shared estimate when %s changes", async (label, value) => {
  const { answer, settle } = pending();
  const { fetch } = await openShared(answer);
  const { signal } = fetch.mock.calls[1][1];
  if (value === null) fireEvent.click(screen.getByLabelText(label));
  else fireEvent.change(screen.getByLabelText(label), { target: { value } });
  expect(signal.aborted).toBe(true);
  await settle(Response.json(shared));
  expect(screen.queryByText(/of 4/)).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("names the shared fields when a shared scenario is refused as invalid", async () => {
  await openShared(Response.json({ code: "invalid_depth_scenario" }, { status: 400 }), { ahead: "1x" });
  expect((await screen.findByRole("alert")).textContent).toMatch(/size ahead.*1 to 16 orders/);
});

it("keeps Simulate fill unavailable while shared depth lacks a size ahead or a number of orders", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ schema_version: "1", items: [{ ...market, recent }] }));
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByText("Simulate against recorded depth"));
  const toggle = await screen.findByRole("checkbox", { name: "Share depth in arrival order" });
  fireEvent.change(screen.getByLabelText("Book sequence"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "2" } });
  const button = screen.getByRole("button", { name: "Simulate fill" }) as HTMLButtonElement;
  fireEvent.click(toggle);
  expect(button.disabled).toBe(false);
  fireEvent.change(screen.getByLabelText("Competing quantity ahead"), { target: { value: "" } });
  expect(button.disabled).toBe(true);
  fireEvent.click(button);
  fireEvent.change(screen.getByLabelText("Competing quantity ahead"), { target: { value: "1" } });
  expect(button.disabled).toBe(false);
  fireEvent.change(screen.getByLabelText("Number of identical orders"), { target: { value: "" } });
  expect(button.disabled).toBe(true);
  fireEvent.click(button);
  expect(fetch).toHaveBeenCalledTimes(1);
  // A single order needs neither field.
  fireEvent.click(toggle);
  expect(button.disabled).toBe(false);
});
