import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LastRunsPanel } from "./LastRunsPanel";
import { SpotBooks } from "./SpotBooks";
import type { PaperClient, PaperRunsClient } from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const book = {
  schema_version: "1",
  status: "observed",
  venue: "coinbase",
  pair: "ETH-USD",
  source_sequence: "123456789012345678",
  observed_ms: 1780000000000,
  asks: [["20.01", "2.500"]],
  bids: [["20", "10"]],
  truncated: false,
  payload_sha256: "a".repeat(64),
  max_levels_per_side: 50,
};

async function open(row: object) {
  const fetch = vi.fn().mockResolvedValue(Response.json(row));
  vi.stubGlobal("fetch", fetch);
  const client = {
    listRuns: vi.fn().mockResolvedValue({ schema_version: "1", runs: [] }),
  } as unknown as PaperClient & PaperRunsClient;
  render(<LastRunsPanel client={client} />);
  fireEvent.click(await screen.findByText("Spot order books"));
  fireEvent.change(await screen.findByLabelText("Spot venue"), { target: { value: "coinbase" } });
  fireEvent.change(screen.getByLabelText("Spot pair"), { target: { value: "ETH-USD" } });
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Read public book" }));
  return fetch;
}

it("reads only the requested public market and clears the preview on change", async () => {
  const fetch = await open(book);
  expect((await screen.findByText(/123456789012345678/)).textContent).toContain("sequence");
  expect(fetch.mock.calls[0][0]).toBe("/api/v1/paper/spot-book?venue=coinbase&pair=ETH-USD");
  expect(screen.getByText(/2\.500/).textContent).toContain("20.01");
  fireEvent.change(screen.getByLabelText("Spot pair"), { target: { value: "BTC-USD" } });
  expect(screen.queryByText(/2\.500/)).toBeNull();
});

it("preserves a missing sequence and names a truncated preview", async () => {
  await open({ ...book, source_sequence: null, truncated: true });
  expect((await screen.findByText(/sequence unknown/)).textContent).toMatch(/sequence unknown/);
  expect(screen.getByText(/more levels/)).toBeTruthy();
});

it.each([
  { ...book, pair: "BTC-USD" },
  { ...book, status: "gap", gap: "invalid_book" },
])("withholds unrelated or unavailable depth", async (row) => {
  await open(row);
  expect((await screen.findByRole("alert")).textContent).toContain("unavailable");
  expect(screen.queryByText(/2\.500/)).toBeNull();
});

it.each([401, 403])("says to reload after a %i, not to check the pair", async (status) => {
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  const button = await screen.findByRole("button", { name: "Read public book" });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ detail: "session required" }, { status })));
  fireEvent.click(button);
  const message = (await screen.findByRole("alert")).textContent;
  expect(message).toMatch(/session has ended.*Reload the page.*log in again/);
  expect(message).not.toContain("pair");
});

it("lets a keyboard reach the scrolling levels and counts one level in the singular", async () => {
  await open(book);
  const levels = await screen.findByRole("region", { name: "Order book levels" });
  expect(levels.getAttribute("tabindex")).toBe("0");
  expect(screen.getByText("Bids · 1 level")).toBeTruthy();
  expect(screen.getByText("Asks · 1 level")).toBeTruthy();
});

it.each([
  ["provider_unavailable", /The exchange did not send a book\./],
  ["invalid_book", /The exchange sent a book that failed the checks\./],
])("says why there is no depth after a %s gap", async (gap, words) => {
  const { asks: _asks, bids: _bids, ...rest } = book;
  await open({ ...rest, status: "gap", gap });
  expect((await screen.findByRole("alert")).textContent).toMatch(words);
});

it("keeps keyboard focus on the form while it reads and sends the read once", async () => {
  let reply: (response: Response) => void = () => undefined;
  const fetch = vi.fn().mockImplementation(() => new Promise<Response>((resolve) => (reply = resolve)));
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  const venue = (await screen.findByLabelText("Spot venue")) as HTMLSelectElement;
  const pair = screen.getByLabelText("Spot pair") as HTMLInputElement;
  const button = screen.getByRole("button", { name: "Read public book" });
  button.focus();
  fireEvent.click(button);
  await screen.findByRole("button", { name: "Reading…" });
  expect(document.activeElement).toBe(button);
  for (const control of [venue, pair, button]) {
    control.focus();
    expect(document.activeElement).toBe(control);
  }
  expect([button, venue].map((control) => control.getAttribute("aria-disabled"))).toEqual(["true", "true"]);
  expect(pair.readOnly).toBe(true);
  fireEvent.change(venue, { target: { value: "coinbase" } });
  expect([venue.value, pair.value]).toEqual(["kraken", "XXBTZUSD"]);
  fireEvent.click(button);
  expect(fetch).toHaveBeenCalledTimes(1);
  await act(async () => reply(Response.json({ ...book, venue: "kraken", pair: "XXBTZUSD" })));
  expect((await screen.findByRole("status")).textContent).toContain("XXBTZUSD");
  expect([button, venue].map((control) => control.getAttribute("aria-disabled"))).toEqual(["false", "false"]);
  expect(pair.readOnly).toBe(false);
  expect(document.activeElement).toBe(button);
});

it("never shows a reply that lands after the preview closes", async () => {
  let reply: (response: Response) => void = () => undefined;
  const fetch = vi.fn().mockImplementation(() => new Promise<Response>((resolve) => (reply = resolve)));
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByRole("button", { name: "Read public book" }));
  await screen.findByRole("button", { name: "Reading…" });
  fireEvent.click(screen.getByText("Spot order books"));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Reading…" })).toBeNull());
  expect((fetch.mock.calls[0][1] as RequestInit).signal?.aborted).toBe(true);
  reply(Response.json({ ...book, venue: "kraken", pair: "XXBTZUSD" }));
  fireEvent.click(screen.getByText("Spot order books"));
  await screen.findByRole("button", { name: "Read public book" });
  expect(screen.queryByText(/2\.500/)).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});
