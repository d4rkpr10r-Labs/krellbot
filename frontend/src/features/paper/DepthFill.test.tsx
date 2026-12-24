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
  unfilled_because: "end_of_recorded_depth",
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
  expect(screen.getByText(/Filled 2/).textContent).toMatch(/recorded levels ran out/);
  expect(screen.getByText(/estimate from one recorded book/)).toBeTruthy();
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

it("names the limit price when it left size unfilled", async () => {
  await open(Response.json({ ...receipt, unfilled_because: "limit_price" }));
  expect((await screen.findByText(/Filled 2/)).textContent).toMatch(/at the limit price/);
});

it("explains a refused snapshot and a read-only session", async () => {
  await open(Response.json({ code: "recorded_depth_unavailable" }, { status: 409 }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/can't be used/);
  cleanup();
  await open(Response.json({ code: "remote_read_only" }, { status: 403 }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/read-only/);
});
