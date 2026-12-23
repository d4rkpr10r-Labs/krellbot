import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView } from "./ResearchView";
import { createHttpClient } from "./client";
import { ForwardPaperLedgerPanel } from "../paper/ForwardPaperLedgerPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const model = {
  id: "next_open",
  version: 1,
  resolution: "bar",
  timeframe: "1h",
  size: "unknown",
  assumptions: "Simulate the next opening price.",
};

it("shows a bound model with the research result", async () => {
  const fetch = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({ legacy_receipt: { fee_bps: 40 }, trace: [], fill_models: [{ model }] }),
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <ResearchView
      client={{
        submitRun: vi.fn().mockResolvedValue({ id: "fixture", state: "running" }),
        getJob: vi.fn().mockResolvedValue({ id: "fixture", state: "succeeded" }),
        getResult: createHttpClient().getResult,
        cancelJob: vi.fn(),
        getResultDownload: vi.fn(),
      }}
    />,
  );
  for (const [label, value] of [
    [/dataset path/i, "local.csv"],
    [/fee basis points/i, "40"],
    [/^from$/i, "0"],
    [/^to$/i, "1000"],
  ] as const) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(screen.getByRole("button", { name: "Run" }));
  const label = await screen.findByTestId("spot-fill-model");
  expect(fetch.mock.calls[0][1].headers["X-Krellbot-Fill-Models"]).toBe("1");
  expect(label.textContent).toContain("Next open");
  expect(label.textContent).toContain("1h");
  expect(label.textContent).toContain("Executable size unknown");
  expect(label.textContent).toContain(model.assumptions);
});

it("shows the recorded paper model beside the tick and preserves missing evidence", async () => {
  const events = [
    { fill_model: { ...model, id: "bar_close", assumptions: "Last available closing price." } },
    {},
  ].map((detail) => ({
    ts: 1730000000,
    kind: "tick",
    venue: "coinbase",
    pair: "ETH-USD",
    pack: "demo",
    detail,
  }));
  render(<ForwardPaperLedgerPanel client={{ listForwardLedger: vi.fn().mockResolvedValue({ events }) }} />);
  const [known, old] = await screen.findAllByTestId("spot-fill-model");
  expect(known.textContent).toContain("Bar close");
  expect(known.textContent).toContain("Executable size unknown");
  expect(old.textContent).toContain("unknown");
});

it("keeps mixed timeframes visible on grouped receipts", async () => {
  const { ScoredModels } = await import("./FillModel");
  const fetch = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({
      state: "succeeded",
      batch: {
        basis: "backtest",
        labels: ["simulated"],
        members: ["1h", "1h", "4h"].map((timeframe, index) => ({
          index,
          timeframe,
          venue: "coinbase",
          pair: "ETH-USD",
          dataset_id: null,
          code: null,
          message: null,
          from_ms: 0,
          to_ms: 1000,
          status: "ok",
          receipt: {},
          run: null,
          coverage: null,
        })),
      },
      fill_models: [{ model }, { model }, { model: { ...model, timeframe: "4h" } }],
    }),
  });
  vi.stubGlobal("fetch", fetch);
  const batch = await createHttpClient().getBatch!("fixture");
  expect(fetch.mock.calls[0][1].headers["X-Krellbot-Fill-Models"]).toBe("1");
  render(<ScoredModels values={batch?.fill_models} />);
  const labels = screen.getAllByTestId("spot-fill-model");
  expect(labels).toHaveLength(2);
  expect(labels[0].textContent).toContain("1h");
  expect(labels[1].textContent).toContain("4h");
});
