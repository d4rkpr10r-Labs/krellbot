import { Profiler } from "react";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperPositionAge, PaperStatusSelect } from "./client";

afterEach(cleanup);

const sui = { venue: "kraken", pair: "SUIUSD" };
const eth = { venue: "coinbase", pair: "ETH-USD" };

function held(market: PaperStatusSelect, bars: number): PaperPositionAge {
  const opened = 1772427600000;
  return {
    schema_version: "1", mode: "paper", ...market, pack_id: market === eth ? "eth-run" : "sui-run",
    state: "held", opened_bar_ts: opened, latest_bar_ts: opened + bars * 3600000, timeframe: "1h",
    age_bars: bars, reason: null,
  };
}

function fixture() {
  const pending: Array<(value: PaperPositionAge) => void> = [];
  const reads: PaperStatusSelect[] = [];
  const client: PaperClient = {
    getStatus: async market => ({
      schema_version: "1", armed: true, mode: "paper", ...market, entries_paused: false,
      pack_id: market?.pair === eth.pair ? "eth-run" : "sui-run",
    }),
    getPositionAge: market => {
      reads.push(market);
      return new Promise(resolve => pending.push(resolve));
    },
    pauseEntries: vi.fn(), resumeEntries: vi.fn(), disarm: vi.fn(),
  };
  const paints: { request?: PaperStatusSelect; age?: string | null }[] = [];
  function panel(select: PaperStatusSelect) {
    return <Profiler id="age" onRender={() => {
      const heading = screen.queryByTestId("paper-status-pack")?.textContent;
      if (heading === "eth-run on coinbase ETH-USD") {
        paints.push({ request: reads.at(-1), age: screen.queryByTestId("paper-position-age")?.textContent });
      }
    }}><StatusPanel client={client} select={select}/></Profiler>;
  }
  const view = render(panel(sui));
  return { pending, reads, paints, change: () => view.rerender(panel(eth)) };
}

it("starts the Coinbase age read by the first commit showing its confirmed heading", async () => {
  const { reads, paints, pending, change } = fixture();
  await waitFor(() => expect(reads).toEqual([sui]));
  await act(async () => pending[0](held(sui, 12)));
  expect(screen.getByTestId("paper-position-age").textContent).toContain("held 12 bars");
  change();
  await waitFor(() => expect(reads).toEqual([sui, eth]));
  expect(paints[0]?.request).toEqual(eth);
  expect(paints.every(paint => paint.age === undefined)).toBe(true);
  await act(async () => pending[1](held(eth, 3)));
  expect(screen.getByTestId("paper-position-age").textContent).toContain("held 3 bars");
  expect(reads).toEqual([sui, eth]);
});

it("discards the old request when it finishes after the new run's age", async () => {
  const { reads, paints, pending, change } = fixture();
  await waitFor(() => expect(reads).toEqual([sui]));
  change();
  await waitFor(() => expect(reads).toEqual([sui, eth]));
  await act(async () => pending[1](held(eth, 3)));
  await act(async () => pending[0](held(sui, 12)));
  expect(screen.getByTestId("paper-position-age").textContent).toContain("held 3 bars");
  expect(paints.some(paint => paint.age?.includes("12 bars"))).toBe(false);
  expect(reads).toEqual([sui, eth]);
});
