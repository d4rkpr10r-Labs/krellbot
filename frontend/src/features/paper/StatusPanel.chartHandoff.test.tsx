import { Profiler } from "react";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { PaperChart, PaperClient, PaperStatusSelect } from "./client";
import { StatusPanel } from "./StatusPanel";

afterEach(cleanup);

const btc = { venue: "binance", pair: "BTCUSDT" };
const sol = { venue: "kraken", pair: "SOLUSD" };

function chart(market: PaperStatusSelect): PaperChart {
  return {
    schema_version: "1", armed: true, mode: "paper", ...market,
    pnl: [], marks: [], position: [{ ts_ms: 1000, qty: "2" }],
  };
}

function fixture() {
  const pending: Array<(chart: PaperChart) => void> = [];
  const getChart = vi.fn((_market?: PaperStatusSelect) =>
    new Promise<PaperChart>(resolve => pending.push(resolve)),
  );
  const client: PaperClient = {
    getStatus: async market => ({
      schema_version: "1", armed: true, mode: "paper", ...market, entries_paused: false,
      pack_id: market?.pair === sol.pair ? "sol-run" : "btc-run",
    }),
    getChart,
    pauseEntries: vi.fn(), resumeEntries: vi.fn(), disarm: vi.fn(),
  };
  // Capture the first commit itself. A later waitFor could miss a heading
  // shown before its chart request was even registered.
  const commits: { market?: PaperStatusSelect; loading: boolean; label?: string | null }[] = [];
  function panel(select: PaperStatusSelect) {
    return (
      <Profiler id="run" onRender={() => {
        if (screen.queryByTestId("paper-status-pack")?.textContent === "sol-run on kraken SOLUSD") {
          commits.push({
            market: getChart.mock.calls.at(-1)?.[0],
            loading: screen.queryByTestId("paper-chart-loading") !== null,
            label: screen.queryByTestId("paper-position-chart-svg")?.getAttribute("aria-label"),
          });
        }
      }}>
        <StatusPanel client={client} select={select} />
      </Profiler>
    );
  }
  const view = render(panel(btc));
  return { pending, commits, getChart, change: () => view.rerender(panel(sol)) };
}

it("starts the new chart read by the first commit showing its confirmed run", async () => {
  const { pending, commits, getChart, change } = fixture();
  await waitFor(() => expect(getChart).toHaveBeenCalledWith(btc));
  await act(async () => pending[0](chart(btc)));
  expect(screen.getByTestId("paper-position-chart-svg").getAttribute("aria-label")).toContain("BTCUSDT");
  change();
  await waitFor(() => expect(getChart).toHaveBeenCalledWith(sol));
  expect(commits[0]).toEqual({ market: sol, loading: true, label: undefined });
  await act(async () => pending[1](chart(sol)));
  expect(screen.getByTestId("paper-position-chart-svg").getAttribute("aria-label")).toContain("SOLUSD");
  expect(getChart.mock.calls).toEqual([[btc], [sol]]);
});

it("keeps the current chart when the previous market answers last", async () => {
  const { pending, commits, getChart, change } = fixture();
  await waitFor(() => expect(getChart).toHaveBeenCalledWith(btc));
  change();
  await waitFor(() => expect(getChart).toHaveBeenCalledWith(sol));
  await act(async () => pending[1](chart(sol)));
  await act(async () => pending[0](chart(btc)));
  expect(screen.getByTestId("paper-position-chart-svg").getAttribute("aria-label")).toContain("SOLUSD");
  expect(commits.some(commit => commit.label?.includes("BTCUSDT"))).toBe(false);
  expect(getChart.mock.calls).toEqual([[btc], [sol]]);
});
