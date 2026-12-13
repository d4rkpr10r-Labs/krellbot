import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SpotStopVariant } from "./SpotStopVariant";
import type { PaperRun } from "./client";

const run = { venue: "coinbase", pair: "ETH-USD", pack_id: "eth" } as PaperRun;
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("compares both fill timings at three costs and resets when the stop rule changes", async () => {
  const variants = ["next_open", "bar_close"].flatMap((id) =>
    [120, 0, 240].map((fee_bps, index) => ({
      venue: run.venue,
      pair: run.pair,
      pack_id: "eth",
      stop_model: { id: "static_v1" },
      fill_model: { id, size: "unknown" },
      fee_bps,
      slippage_bps: [5, 0, 10][index],
      decision_changes: id === "bar_close" ? 4 : 0,
      first_change: id === "bar_close" ? { index: 4, bar_ts: 1772424000000 } : null,
      pnl: "1.5",
      pnl_delta: "0.1",
      scenario_sha256: (id === "bar_close" ? "e" : "f").repeat(63) + index,
    })),
  );
  const fetch = vi
    .fn()
    .mockResolvedValue(
      Response.json({
        schema_version: "1",
        status: "simulated",
        baseline_sha256: variants[0].scenario_sha256,
        variants,
      }),
    );
  vi.stubGlobal("fetch", fetch);
  render(<SpotStopVariant run={run} />);
  fireEvent.click(screen.getByText("Replay a stop rule"));
  fireEvent.click(screen.getByRole("button", { name: "Compare timing and costs" }));
  const table = within(await screen.findByRole("table", { name: "Simulated sensitivity" }));
  expect(table.getAllByRole("row")).toHaveLength(7);
  expect(table.getAllByText("Bar close")).toHaveLength(3);
  expect(table.getAllByText(/index 4/)).toHaveLength(3);
  expect(fetch.mock.calls[0][0]).toContain("bar-sensitivity");
  fireEvent.change(screen.getByLabelText("Stop model"), { target: { value: "ratcheted_v1" } });
  expect(screen.queryByRole("table")).toBeNull();
});

it("declines a partial matrix rather than implying zero delta", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ status: "simulated", variants: [] })));
  render(<SpotStopVariant run={run} />);
  fireEvent.click(screen.getByText("Replay a stop rule"));
  fireEvent.click(screen.getByRole("button", { name: "Compare timing and costs" }));
  expect((await screen.findByRole("alert")).textContent).toContain("unavailable");
  expect(screen.queryByRole("table")).toBeNull();
});
