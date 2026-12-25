import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, it, expect, vi } from "vitest";
import { SeededStudy } from "./SeededStudy";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
const report = {
  model: "backtest_resampling_v1",
  job_id: "hourly",
  seed: 7,
  draws: 1024,
  trade_count: 6,
  receipt_canonical_sha256: "a".repeat(64),
  inputs_sha256: "b".repeat(64),
  monte_carlo: { observed_loss: "6", p95_loss: "6" },
  bootstrap: { lower_pct: "-2", upper_pct: "-2" },
  entry_rule: {
    events: 3,
    observations: 6,
    hits: 3,
    up_bars: 3,
    extreme: 1,
    shifts: 6,
    p: "0.1666666666667",
  },
};
it("runs explicitly, keeps the seed and evidence together and rejects stale job evidence", async () => {
  const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => report });
  vi.stubGlobal("fetch", fetcher);
  render(<SeededStudy jobId="hourly" />);
  fireEvent.click(screen.getByText("Seeded backtest study"));
  expect(fetcher).not.toHaveBeenCalled();
  const input = screen.getByLabelText("Study seed");
  fireEvent.change(input, { target: { value: "7" } });
  const button = screen.getByRole("button", { name: "Run study" });
  fireEvent.click(button);
  await screen.findByText(/3 of 3 entry targets/);
  expect(fetcher).toHaveBeenCalledWith("/api/v1/jobs/hourly/statistics/7", expect.anything());
  expect(screen.getByText(/1 of 6 shifts/)).toBeTruthy();
  expect(screen.getByText(/6 completed trades/)).toBeTruthy();
  expect(screen.getByText(/Small sample/)).toBeTruthy();
  fireEvent.change(input, { target: { value: "8" } });
  expect(screen.queryByText(/1 of 6 shifts/)).toBeNull();
  fireEvent.click(button);
  await screen.findByText(/Study unavailable/);
});
it("shows explicit unknowns when both diagnostics lack variation", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue({
        ok: true,
        json: async () => ({
          ...report,
          trade_count: 0,
          monte_carlo: null,
          bootstrap: null,
          entry_rule: null,
        }),
      }),
  );
  render(<SeededStudy jobId="hourly" />);
  fireEvent.click(screen.getByText("Seeded backtest study"));
  fireEvent.change(screen.getByLabelText("Study seed"), { target: { value: "7" } });
  fireEvent.click(screen.getByRole("button", { name: "Run study" }));
  await screen.findByText(/Rule significance unknown/);
  expect(screen.getByText(/Monte Carlo and bootstrap unknown/)).toBeTruthy();
});
