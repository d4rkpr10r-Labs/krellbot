import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SpotBooks } from "./SpotBooks";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps deeper liquidity unknown when Kraken returns exactly the requested 50 levels", async () => {
  const row = {
    schema_version: "1", status: "observed", venue: "kraken", pair: "XXBTZUSD",
    observed_ms: 1780000000000, source_sequence: null, truncated: false,
    payload_sha256: "a".repeat(64), max_levels_per_side: 50,
    asks: Array.from({ length: 50 }, (_, i) => [String(101 + i), "2"]),
    bids: Array.from({ length: 50 }, (_, i) => [String(100 - i), "1"]),
  };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(row)));
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByRole("button", { name: "Read public book" }));
  await screen.findByText(/sequence unknown/);
  expect(screen.getByText(/deeper liquidity is unknown/i)).toBeTruthy();
  expect(screen.queryByText(/response included more levels/i)).toBeNull();
});
