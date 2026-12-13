import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import * as prices from "./PriceWithTradesChart";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("selecting a different trace row preserves the price chart until the result changes", async () => {
  const markerRead = vi.spyOn(prices, "readTradeMarkers");
  let revision = 1;
  const client: ResearchClient = {
    submitRun: async () => ({ id: "simulated", state: "queued" }),
    cancelJob: async () => undefined,
    getJob: async () => ({ id: "simulated", state: "succeeded" }),
    getResultDownload: async () => new Response("{}"),
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({ length: 1000 }, (_, index) => ({
        bar_ts: revision * 10000 + index,
        input: { close: 10 + index },
        conditions: [],
      })),
    }),
  };
  render(<ResearchView client={client} />);
  for (const [label, value] of [[/dataset path/i, "fixture.csv"], [/fee basis points/i, "10"], [/^from$/i, "0"], [/^to$/i, "100000"]] as const) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  const trace = await screen.findByTestId("research-trace-scroll");
  const before = markerRead.mock.calls.length;
  expect(before).toBeGreaterThan(0);
  for (const index of [0, 2]) {
    fireEvent.click(within(trace).getByRole("button", { name: String(10000 + index) }));
    expect(screen.getByTestId("research-bar-detail").textContent).toContain("close: " + (10 + index));
    expect(markerRead).toHaveBeenCalledTimes(before);
  }
  revision++;
  fireEvent.click(screen.getByRole("button", { name: /load result/i }));
  await screen.findByRole("button", { name: "20000" });
  expect(markerRead.mock.calls.length).toBeGreaterThan(before);
});
