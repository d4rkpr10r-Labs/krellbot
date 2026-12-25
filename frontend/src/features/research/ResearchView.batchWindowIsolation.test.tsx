import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { ResearchView, type ResearchClient } from "./ResearchView";
import type { ResearchBatch, ResearchRunLabel } from "./client";

vi.mock("../../components/format/timeFormat", { spy: true });
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

const start = new Date(2026, 5, 12, 12).getTime();
const market = { venue: "kraken", pair: "SUIUSD" };

function batch(trades: () => number): ResearchBatch {
  return {
    state: "succeeded", basis: "backtest", labels: ["simulated"],
    members: [{
      ...market, index: 0, dataset_id: null, timeframe: "1h", from_ms: start, to_ms: start + 1000,
      status: "ok", code: null, message: null, coverage: null, run_id: "a".repeat(64),
      receipt: { get metrics() { return { trade_count: trades() }; } },
    }],
  };
}

function edit(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

async function setup(overrides: Partial<ResearchClient> = {}) {
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getResultDownload: vi.fn(), getResult: vi.fn(),
    getPackMarkets: vi.fn().mockResolvedValue([market]),
    submitBatch: vi.fn().mockResolvedValue({ id: "batch", state: "running" }),
    getJob: vi.fn().mockResolvedValue({ id: "batch", state: "succeeded" }),
    getBatch: vi.fn().mockResolvedValue(batch(() => 4)),
    ...overrides,
  };
  await act(async () => { render(<ResearchView client={client} revisionId="fixed" />); });
  edit("Timeframe", "1h");
  edit("Fee basis points", "10");
  return client;
}

function add(dataset: string, from = start) {
  edit("Dataset path", dataset);
  edit("From", String(from));
  edit("To", String(from + 1000));
  fireEvent.click(screen.getByTestId("research-batch-add"));
}

async function run() {
  await act(async () => { fireEvent.click(screen.getByTestId("research-batch-run")); });
}

it("formats only added windows, keeps removal correct for identical dates and submits the current setup", async () => {
  const client = await setup();
  add("one.csv");
  add("two.csv", start + 2000);
  fireEvent.change(document.getElementById("kbot-research-batch-venue")!, { target: { value: "coinbase" } });
  add("three.csv", start + 2000);
  const draft = screen.getByTestId("research-batch-draft");
  expect(plainTime).toHaveBeenCalledTimes(6);
  fireEvent.click(draft.querySelectorAll("button")[1]);
  expect(screen.getByTestId("research-batch-draft-1").textContent).toContain("three.csv");
  expect(draft.querySelectorAll("button")[1].getAttribute("aria-label")).toBe("Remove window 2");
  fireEvent.click(draft.querySelectorAll("button")[0]);
  edit("Fee basis points", "20");
  edit("Slippage basis points", "3");
  edit("Holdout from", String(start + 5000));
  edit("Holdout to", String(start + 6000));
  await run();
  expect(client.submitBatch).toHaveBeenCalledWith({
    revisionId: "fixed", feeBps: 20, slippageBps: 3, holdoutFromMs: start + 5000, holdoutToMs: start + 6000,
    members: [{
      venue: "coinbase", pair: market.pair, datasetPath: "three.csv", timeframe: "1h",
      fromMs: start + 2000, toMs: start + 3000,
    }],
  });
});

it("leaves a result alone during edits but displays late labels, a fresh result, another run and a removed batch", async () => {
  const trades = vi.fn(() => 4);
  let finish!: (value: ResearchRunLabel) => void;
  const pending = new Promise<ResearchRunLabel>(resolve => { finish = resolve; });
  const getBatch = vi.fn().mockResolvedValueOnce(batch(trades)).mockResolvedValueOnce(batch(() => 9))
    .mockResolvedValueOnce(batch(() => 2)).mockResolvedValueOnce(null);
  await setup({
    submitBatch: vi.fn().mockResolvedValueOnce({ id: "batch", state: "running" })
      .mockResolvedValueOnce({ id: "batch", state: "running" })
      .mockResolvedValue({ id: "other", state: "running" }),
    getJob: vi.fn(async (id: string) => ({ id, state: "succeeded" })),
    getBatch,
    getRunLabel: vi.fn().mockReturnValueOnce(pending).mockResolvedValue(null),
  });
  add("one.csv");
  await run();
  const label = () => screen.getByTestId("research-batch-member-0-label").textContent;
  const count = () => screen.getByTestId("research-batch-member-0-trade-count").textContent;
  expect(label()).toBe("label loading");
  expect(count()).toBe("4");
  expect(trades).toHaveBeenCalled();
  trades.mockClear();
  edit("Dataset path", "next.csv");
  edit("Timeframe", "4h");
  expect(trades).not.toHaveBeenCalled();
  await act(async () => { finish({ label: "batch", members: ["development"] }); });
  expect(label()).toBe("development");
  await run();
  expect(label()).toBe("label unavailable");
  expect(count()).toBe("9");
  await run();
  expect(getBatch).toHaveBeenLastCalledWith("other");
  expect(count()).toBe("2");
  await run();
  expect(screen.queryByTestId("research-batch-result")).toBeNull();
  expect(screen.getByTestId("research-batch-unavailable").textContent).toBe("This batch has no recorded members.");
});

it("refreshes draft and result labels on a local year change without changing the UTC stamp", async () => {
  const now = vi.spyOn(Date, "now").mockReturnValue(new Date(2026, 11, 31, 23, 59).getTime());
  await setup();
  add("one.csv");
  await run();
  const times = () => ["research-batch-draft-0", "research-batch-member-0-window"].map(
    id => screen.getByTestId(id).querySelector("time")!,
  );
  for (const time of times()) expect(time.textContent).not.toContain("2026");
  now.mockReturnValue(new Date(2027, 0, 1, 0, 1).getTime());
  edit("Pair", "ETHUSD");
  for (const time of times()) {
    expect(time.textContent).toContain("2026");
    expect(time.dateTime).toBe(new Date(start).toISOString());
  }
});
