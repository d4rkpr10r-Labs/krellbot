import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LastRunsPanel } from "./LastRunsPanel";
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
