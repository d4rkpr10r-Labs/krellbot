import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { SpotStopVariant } from "./SpotStopVariant";
import type { PaperRun } from "./client";

const run = { venue: "coinbase", pair: "ETH-USD", pack_id: "eth" } as PaperRun;
const FIRST_CHANGE_MS = 1772424000000;
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** A complete sweep: next open, then bar close, each at nominal, zero and doubled costs. */
function sweep() {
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
      first_change: id === "bar_close" ? { index: 4, bar_ts: FIRST_CHANGE_MS } : null,
      // The engine writes a zero result with an exponent; a screen never shows it.
      pnl: id === "bar_close" ? "-36.3094807093899816" : "0E-10",
      pnl_delta: id === "bar_close" ? "-36.3094807093899816" : "0",
      scenario_sha256: (id === "bar_close" ? "e" : "f").repeat(63) + index,
    })),
  );
  return { schema_version: "1", status: "simulated", baseline_sha256: variants[0].scenario_sha256, variants };
}

type Sweep = ReturnType<typeof sweep>;

function compare(body: Sweep) {
  const fetch = vi.fn().mockResolvedValue(Response.json(body));
  vi.stubGlobal("fetch", fetch);
  render(<SpotStopVariant run={run} />);
  fireEvent.click(screen.getByText("Replay a stop rule"));
  fireEvent.click(screen.getByRole("button", { name: "Compare timing and costs" }));
  return fetch;
}

it("compares both fill timings at three costs and resets when the stop rule changes", async () => {
  const fetch = compare(sweep());
  const table = within(await screen.findByRole("table", { name: "Simulated sensitivity" }));
  expect(table.getAllByRole("row")).toHaveLength(7);
  expect(table.getAllByText("Bar close")).toHaveLength(3);
  expect(fetch.mock.calls[0][0]).toContain("bar-sensitivity");
  fireEvent.change(screen.getByLabelText("Stop model"), { target: { value: "ratcheted_v1" } });
  expect(screen.queryByRole("table")).toBeNull();
});

it("announces the result and reads the first change and simulated P&L in plain words", async () => {
  compare(sweep());
  const status = within(await screen.findByRole("status"));
  const table = within(status.getByRole("table", { name: "Simulated sensitivity" }));
  const at = plainTime(FIRST_CHANGE_MS);
  // The fifth replayed bar, by its time, never a zero-based index.
  const firsts = table.getAllByText((_, cell) => cell?.tagName === "TD" && cell.textContent === `Bar 5, ${at.text}`);
  expect(firsts).toHaveLength(3);
  for (const cell of firsts) expect(cell.querySelector("time")?.getAttribute("dateTime")).toBe(at.iso);
  expect(table.queryByText(/index/)).toBeNull();
  // Money in the quote's cents, the exact value on hover, never exponent notation.
  expect(table.getAllByText("0.00 USD")).toHaveLength(6);
  expect(table.getAllByTitle("-36.3094807093899816 USD")).toHaveLength(6);
  expect(document.body.innerHTML).not.toMatch(/\dE[-+]?\d/);
});

it.each<[string, (body: Sweep) => void]>([
  ["an executable size", (body) => void (body.variants[3].fill_model.size = "full")],
  ["another venue", (body) => void (body.variants[2].venue = "kraken")],
  ["another pair", (body) => void (body.variants[4].pair = "BTC-USD")],
  ["another pack", (body) => void (body.variants[5].pack_id = "other")],
  [
    "the timings out of order",
    (body) => {
      // Rows 1 and 4 are both zero-cost rows, so only the timing order is wrong.
      body.variants[1].fill_model.id = "bar_close";
      body.variants[4].fill_model.id = "next_open";
    },
  ],
  ["a fee off its cost factor", (body) => void (body.variants[2].fee_bps = 360)],
  ["a slippage off its cost factor", (body) => void (body.variants[5].slippage_bps = 15)],
])("declines a sweep with %s rather than show it", async (_case, spoil) => {
  const body = sweep();
  spoil(body);
  compare(body);
  expect((await screen.findByRole("alert")).textContent).toBe("Sensitivity unavailable for these inputs.");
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
