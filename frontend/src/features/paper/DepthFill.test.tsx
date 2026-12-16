import { cleanup, fireEvent, render, screen } from "@testing-library/react";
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
const market = { venue: "kraken", pair: "XXBTZUSD" };
const sha = "a".repeat(64);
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
  legs: [{ price: "100.25", quantity: "2", fee: "0.802" }],
  receipt_sha256: sha,
  book_sha256: sha,
  fill_model: { id: "depth_constrained", size: "observed_depth_only", version: 1 },
};

async function open(response: Response) {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ schema_version: "1", items: [{ ...market, recent }] }))
    .mockResolvedValueOnce(response);
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByText("Simulate against recorded depth"));
  expect((await screen.findByRole("option", { name: /#2/ })).hasAttribute("disabled")).toBe(true);
  fireEvent.change(screen.getByLabelText("Book sequence"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: "Simulate fill" }));
  return fetch;
}

it("reports the observed partial fill and remaining size and drops stale results", async () => {
  const fetch = await open(Response.json(receipt));
  expect((await screen.findByText(/Filled 2/)).textContent).toMatch(/3 unfilled/);
  expect(screen.getByText(/-201.302/).textContent).toContain("0.802");
  const [url, req] = fetch.mock.calls[1];
  expect(url).toBe("/api/v1/paper/depth-fill");
  expect(JSON.parse(req.body)).toEqual({ ...market, sequence: 1, side: "buy", limit: null, quantity: "5" });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "4" } });
  expect(screen.queryByText(/Filled 2/)).toBeNull();
});

it("never presents a mismatched snapshot as a fill", async () => {
  await open(Response.json({ ...receipt, sequence: 99 }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/unavailable/);
  expect(screen.queryByText(/Filled 2/)).toBeNull();
});

it("keeps FIFO consumption off until selected and reports the competing and repeated fills separately", async () => {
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
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ schema_version: "1", items: [{ ...market, recent }] }))
    .mockResolvedValueOnce(Response.json({ ...receipt, requested: "4", filled: "1", remaining: "3", queue }));
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByText("Simulate against recorded depth"));
  const toggle = await screen.findByRole("checkbox", { name: "Share depth in arrival order" });
  expect((toggle as HTMLInputElement).checked).toBe(false);
  fireEvent.click(toggle);
  fireEvent.change(screen.getByLabelText("Book sequence"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Competing quantity ahead"), { target: { value: "1" } });
  fireEvent.click(screen.getByRole("button", { name: "Simulate fill" }));
  expect((await screen.findByText(/Consumed ahead/)).textContent).toContain("1");
  expect(screen.getByText(/Order 2/).textContent).toContain("2 unfilled");
  expect(JSON.parse(fetch.mock.calls[1][1].body).queue).toEqual({
    model: "fifo_takers_v1",
    ahead: "1",
    repeats: 2,
  });
  fireEvent.click(toggle);
  expect(screen.queryByText(/Consumed ahead/)).toBeNull();
});

async function compareBooks(baseline_sha256: string) {
  const delayed = (levels: number) => ({
    levels,
    delay_ms: 20000,
    status: "unavailable",
    reason: "gap",
  });
  const immediate = (levels: number) => ({
    levels,
    delay_ms: 0,
    effective_delay_ms: 0,
    sequence: 1,
    book_sha256: sha,
    ledger_delta_sha256: sha,
    ordered_fill_sha256: sha,
    status: "partial",
    filled: "2",
    remaining: "3",
    fee: "0.802",
    cash_delta: "-201.302",
  });
  const sensitivity = {
    model: "recorded_latency_v1",
    baseline_sha256,
    delay_ms: 20000,
    study_sha256: sha,
    variants: [immediate(1), immediate(50), delayed(1), delayed(50)],
  };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ schema_version: "1", items: [{ ...market, recent }] }))
    .mockResolvedValueOnce(Response.json({ ...receipt, sensitivity }));
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByText("Simulate against recorded depth"));
  fireEvent.change(await screen.findByLabelText("Book sequence"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "5" } });
  fireEvent.click(screen.getByLabelText("Compare depth and delay"));
  fireEvent.change(screen.getByLabelText("Delay in milliseconds"), { target: { value: "20000" } });
  fireEvent.click(screen.getByRole("button", { name: "Simulate fill" }));
  return fetch;
}

it("shows the four depth and latency variants and labels gaps explicitly", async () => {
  const fetch = await compareBooks(sha);
  const table = await screen.findByRole("table", { name: "Depth and delay variants" });
  expect(table.querySelectorAll("tbody tr")).toHaveLength(4);
  expect(table.textContent).toContain("Recording gap");
  expect(table.textContent).toContain("-201.302");
  expect(JSON.parse(fetch.mock.calls[1][1].body).sensitivity).toEqual({
    model: "recorded_latency_v1",
    delay_ms: 20000,
  });
  fireEvent.change(screen.getByLabelText("Delay in milliseconds"), { target: { value: "25000" } });
  expect(screen.queryByRole("table", { name: "Depth and delay variants" })).toBeNull();
});

it("refuses a comparison for another order", async () => {
  await compareBooks("d".repeat(64));
  expect((await screen.findByRole("alert")).textContent).toMatch(/unavailable/);
  expect(screen.queryByText(/Filled 2/)).toBeNull();
});
