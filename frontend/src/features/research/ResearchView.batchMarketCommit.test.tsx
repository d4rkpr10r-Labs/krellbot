import { Profiler } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import type { PackMarket } from "./client";

afterEach(cleanup);

const markets = [
  { venue: "kraken", pair: "SUIUSD" },
  { venue: "coinbase", pair: "ETH-USD" },
  { venue: "binance", pair: "BTCUSDT" },
];

function field(id: string) {
  return document.getElementById("kbot-research-" + id) as HTMLInputElement | HTMLSelectElement;
}

function change(id: string, value: string) {
  fireEvent.change(field(id), { target: { value } });
}

function current() {
  return [field("batch-venue").value, field("batch-pair").value];
}

async function setup() {
  const read = vi.fn().mockResolvedValue(markets);
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResult: vi.fn(),
    getResultDownload: vi.fn(), getPackMarkets: read, submitBatch: vi.fn(), getBatch: vi.fn(),
  };
  const commits: string[][] = [];
  const view = (revisionId: string) => (
    <Profiler id="batch" onRender={() => {
      const control = document.querySelector<HTMLSelectElement>("select[data-testid='research-market']");
      if (control) commits.push([control.value, ...current()]);
    }}>
      <ResearchView client={client} revisionId={revisionId} />
    </Profiler>
  );
  const { rerender } = render(view("first"));
  await screen.findByTestId("research-market");
  return { commits, read, switchTo: (revision: string) => rerender(view(revision)) };
}

it("commits the chosen market with its batch defaults, including a venue requiring manual choice", async () => {
  const { commits } = await setup();
  commits.length = 0;
  change("market", "1");
  expect(commits).toEqual([["1", "coinbase", "ETH-USD"]]);
  change("market", "2");
  expect(commits.slice(1)).toEqual([["2", "", "BTCUSDT"]]);
  change("dataset", "dataset.csv");
  change("from", "1");
  change("to", "2");
  fireEvent.click(screen.getByTestId("research-batch-add"));
  expect(screen.getByRole("alert").textContent).toBe("Pick the window's venue: kraken or coinbase.");
});

it("keeps manual fields and captured windows while the next revision has no market", async () => {
  const { read, commits, switchTo } = await setup();
  change("batch-venue", "coinbase");
  change("batch-pair", "BTC-USD");
  change("batch-timeframe", "1h");
  change("dataset", "one.csv");
  change("from", "1");
  change("to", "2");
  fireEvent.click(screen.getByTestId("research-batch-add"));
  expect(current()).toEqual(["coinbase", "BTC-USD"]);
  let finish!: (value: PackMarket[]) => void;
  const pending = new Promise<PackMarket[]>(resolve => { finish = resolve; });
  read.mockReturnValueOnce(pending);
  switchTo("next");
  expect(screen.queryByTestId("research-market")).toBeNull();
  expect(current()).toEqual(["coinbase", "BTC-USD"]);
  commits.length = 0;
  await act(async () => { finish([markets[1], markets[0]]); });
  expect(commits).toEqual([["0", "coinbase", "ETH-USD"]]);
  expect(screen.getByTestId("research-batch-draft-0").textContent).toContain("coinbase BTC-USD 1h");
});
