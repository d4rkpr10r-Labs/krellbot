import { Profiler } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { FleetArmedDeployment, PaperStatus } from "../paper/client";
import { WatchRunFacts, type WatchClient } from "./GuidedWatch";

afterEach(cleanup);

const market = { venue: "kraken", pair: "SUIUSD" };
const row: FleetArmedDeployment = {
  ...market, mode: "paper", entries_paused: false, pack_id: "starter-dual-ma-crossover",
  last_tick_ts_ms: null, last_tick_result: "no tick yet", last_refusal_code: null,
  detail_href: "/?view=workstation&venue=kraken&pair=SUIUSD",
};
const on: PaperStatus = { schema_version: "1", armed: true, ...market, mode: "paper", entries_paused: false };

function facts(client: WatchClient, observe = () => {}) {
  return <Profiler id="watch" onRender={observe}>
    <WatchRunFacts client={client} market={market} row={row} label={null} lossLimit={null}
      loadTimeframe={async () => "1h"} onGone={vi.fn()}/>
  </Profiler>;
}

const pause = () => screen.getByRole("button", { name:"Pause new buys" }) as HTMLButtonElement;

it("never commits On with a disabled pause while an immediately available status confirms On", async () => {
  const onPaints: boolean[] = [];
  const pauseEntries = vi.fn();
  render(facts({getStatus: vi.fn().mockResolvedValue(on), pauseEntries}, () => {
    if (screen.queryByTestId("run-guided-watch-entries")?.textContent?.includes("On")) {
      onPaints.push(pause().disabled);
    }
  }));
  await waitFor(() => expect(pause().disabled).toBe(false));
  expect(onPaints.length).toBeGreaterThan(0);
  expect(onPaints).not.toContain(true);
  expect(pauseEntries).not.toHaveBeenCalled();
});

it.each([
  { pair:"BTCUSD" },
  { entries_paused:true },
  { mode:undefined },
  { entries_paused:undefined },
])("keeps a fleet row from authorizing a pause after a fresh read of %j", async over => {
  const pauseEntries = vi.fn();
  let finish!: (value: PaperStatus) => void;
  const pending = new Promise<PaperStatus>(resolve => {finish=resolve;});
  render(facts({getStatus: () => pending, pauseEntries}));
  await waitFor(() => expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("On"));
  expect(pause().disabled).toBe(true);
  fireEvent.click(pause());
  await act(async () => {finish({...on,...over});});
  const next = screen.queryByRole("button", { name:"Pause new buys" }) as HTMLButtonElement | null;
  if (next) {
    expect(next.disabled).toBe(true);
    fireEvent.click(next);
  }
  expect(pauseEntries).not.toHaveBeenCalled();
});

it("does not keep an earlier authorization after a failed status refresh", async () => {
  const pauseEntries = vi.fn();
  const first = render(facts({getStatus: vi.fn().mockResolvedValue(on), pauseEntries}));
  await waitFor(() => expect(pause().disabled).toBe(false));
  await act(async () => first.rerender(facts({getStatus: vi.fn().mockRejectedValue(new Error("offline")), pauseEntries})));
  expect(pause().disabled).toBe(true);
  fireEvent.click(pause());
  expect(pauseEntries).not.toHaveBeenCalled();
});

it("retires the previous read immediately when a new client takes over, including the first paint", async () => {
  const pauseEntries = vi.fn();
  const first = render(facts({getStatus: vi.fn().mockResolvedValue(on), pauseEntries}));
  await waitFor(() => expect(pause().disabled).toBe(false));
  const pending: boolean[] = [];
  await act(async () => {
    first.rerender(facts({getStatus: () => new Promise<PaperStatus>(() => {}), pauseEntries}, () => {
      pending.push(pause().disabled);
    }));
  });
  expect(pending.length).toBeGreaterThan(0);
  expect(pending).not.toContain(false);
  fireEvent.click(pause());
  expect(pauseEntries).not.toHaveBeenCalled();
});
