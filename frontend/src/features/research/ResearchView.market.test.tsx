import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { readPackMarkets, type PackMarket } from "./client";

// Synthetic JSDOM fixtures only: no backend, no market data.

afterEach(cleanup);

const BINANCE: PackMarket = { venue: "binance", pair: "BTCUSDT" };
const COINBASE: PackMarket = { venue: "coinbase", pair: "ETH-USD" };

function makeClient(markets: PackMarket[] | null): ResearchClient {
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-m" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(null),
    getJob: vi.fn().mockResolvedValue({ id: "job-m", state: "running" }),
    getResultDownload: vi.fn(),
    getPackMarkets: vi.fn().mockResolvedValue(markets),
  };
}

function fillAndRun(): void {
  fireEvent.change(screen.getByLabelText(/dataset path/i), {
    target: { value: "fixtures/synthetic.csv" },
  });
  fireEvent.change(screen.getByLabelText(/fee basis points/i), {
    target: { value: "10" },
  });
  fireEvent.change(screen.getByLabelText(/^from$/i), { target: { value: "0" } });
  fireEvent.change(screen.getByLabelText(/^to$/i), { target: { value: "1000" } });
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
}

describe("ResearchView market", () => {
  it("sends the market of a one-market strategy", async () => {
    const client = makeClient([BINANCE]);
    render(<ResearchView client={client} revisionId="rev-1" />);
    await screen.findByText(/binance BTCUSDT/);
    expect(screen.queryByRole("combobox", { name: /market/i })).toBeNull();
    fillAndRun();
    await waitFor(() => expect(client.submitRun).toHaveBeenCalled());
    expect(client.submitRun).toHaveBeenCalledWith(
      expect.objectContaining({ venue: "binance", pair: "BTCUSDT" }),
    );
  });

  it("offers a select for several markets, defaults to the first and sends the pick", async () => {
    const client = makeClient([BINANCE, COINBASE]);
    render(<ResearchView client={client} revisionId="rev-2" />);
    const select = (await screen.findByRole("combobox", {
      name: /market/i,
    })) as HTMLSelectElement;
    expect(select.value).toBe("0");
    expect(Array.from(select.options).map((o) => o.textContent)).toEqual([
      "binance BTCUSDT",
      "coinbase ETH-USD",
    ]);
    fireEvent.change(select, { target: { value: "1" } });
    fillAndRun();
    await waitFor(() => expect(client.submitRun).toHaveBeenCalled());
    expect(client.submitRun).toHaveBeenCalledWith(
      expect.objectContaining({ venue: "coinbase", pair: "ETH-USD" }),
    );
  });

  it("sends the first market when the person leaves several alone", async () => {
    const client = makeClient([BINANCE, COINBASE]);
    render(<ResearchView client={client} revisionId="rev-3" />);
    await screen.findByRole("combobox", { name: /market/i });
    fillAndRun();
    await waitFor(() => expect(client.submitRun).toHaveBeenCalled());
    expect(client.submitRun).toHaveBeenCalledWith(
      expect.objectContaining({ venue: "binance", pair: "BTCUSDT" }),
    );
  });

  it("sends no venue when the markets cannot be read", async () => {
    const client = makeClient(null);
    render(<ResearchView client={client} revisionId="rev-4" />);
    await waitFor(() => expect(client.getPackMarkets).toHaveBeenCalledWith("rev-4"));
    fillAndRun();
    await waitFor(() => expect(client.submitRun).toHaveBeenCalled());
    const sent = (client.submitRun as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(sent.venue).toBeUndefined();
    expect(sent.pair).toBeUndefined();
  });
});

describe("readPackMarkets", () => {
  it("keeps well-formed markets in order and drops the rest", () => {
    expect(
      readPackMarkets({
        pack: {
          markets: [
            { venue: "binance", pair: "BTCUSDT" },
            { venue: "", pair: "x" },
            { venue: "coinbase", pair: "ETH-USD" },
            null,
          ],
        },
      }),
    ).toEqual([BINANCE, COINBASE]);
  });

  it("reads nothing from a body without markets", () => {
    expect(readPackMarkets(null)).toBeNull();
    expect(readPackMarkets({ pack: {} })).toBeNull();
    expect(readPackMarkets({ pack: { markets: [] } })).toBeNull();
  });
});
