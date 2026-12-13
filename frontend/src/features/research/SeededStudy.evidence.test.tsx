import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SeededStudy } from "./SeededStudy";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const rule = { events: 3, observations: 6, hits: 2, up_bars: 3, extreme: 3, shifts: 6, p: "0.5" };
const report = {
  job_id: "stored", seed: 42, model: "backtest_resampling_v1", draws: 1024,
  receipt_canonical_sha256: "a".repeat(64), inputs_sha256: "b".repeat(64),
  trade_count: 10, monte_carlo: { observed_loss: "3", p95_loss: "2" },
  bootstrap: { lower_pct: "-1.001", upper_pct: "1.003" }, entry_rule: rule,
};

function run(body: unknown) {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => body }));
  render(<SeededStudy jobId="stored" />);
  fireEvent.click(screen.getByText("Seeded backtest study"));
  fireEvent.click(screen.getByRole("button", { name: "Run study" }));
}

it.each([
  ["negative loss", { monte_carlo: { observed_loss: "-0.00001", p95_loss: "2" } }],
  ["crossed interval", { bootstrap: { lower_pct: "1.00000000000000000001", upper_pct: "1.00000000000000000000" } }],
  ["array digest", { inputs_sha256: [report.inputs_sha256] }],
  ["hits exceeding upward bars", { entry_rule: { ...rule, up_bars: 1 } }],
  ["too few downward bars for misses", { entry_rule: { ...rule, hits: 1, up_bars: 5 } }],
  ["constant outcomes", { entry_rule: { ...rule, up_bars: 6, hits: 3 } }],
  ["wrong number of shifts", { entry_rule: { ...rule, shifts: 4, extreme: 2 } }],
  ["probability inconsistent with shift count", { entry_rule: { ...rule, p: "0.125" } }],
  ["probability outside the unit interval", { entry_rule: { ...rule, p: "1.00000000000000001" } }],
])("withholds a study with %s", async (_, replacements) => {
  run({ ...report, ...replacements });
  await screen.findByText(/Study unavailable/);
  expect(screen.queryByText(/Monte Carlo drawdown/)).toBeNull();
  expect(screen.queryByText(/one-sided p/)).toBeNull();
});

it("accepts an exact probability below one in a thousand, equal negative bounds and losses rounded to zero", async () => {
  run({ ...report, monte_carlo: { observed_loss: "0.00001", p95_loss: "0" },
    bootstrap: { lower_pct: "-2", upper_pct: "-2" },
    entry_rule: { events: 3, observations: 2900, hits: 3, up_bars: 5, extreme: 1, shifts: 1024, p: "0.0009765625" },
  });
  await screen.findByText(/1 of 1024 shifts/);
  expect(screen.getByText(/Monte Carlo drawdown/).title).toBe("0.00001 / 0");
});

it("distinguishes missing completed trades from a known short sample", async () => {
  run({ ...report, trade_count: null, monte_carlo: null, bootstrap: null });
  await screen.findByText(/completed-trade records are unavailable/i);
  expect(screen.queryByText(/at least two completed trades/i)).toBeNull();
});
