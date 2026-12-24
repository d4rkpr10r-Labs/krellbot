/**
 * Paper status draws the charts of the strategy it shows, not the first
 * armed one's. Every client is an in-memory fake; numbers are fixture
 * data, not market performance.
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  PaperChart,
  PaperClient,
  PaperCommandResult,
  PaperStatus,
  PaperStatusSelect,
} from "./client";
import { StatusPanel } from "./StatusPanel";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

const BTC = { venue: "binance", pair: "BTCUSDT", pack: "j10-btc-sma-cross", held: "0.0054" };
const SOL = { venue: "kraken", pair: "SOLUSD", pack: "mode-dca", held: "3.06676" };
type Market = typeof BTC;

function statusOf(m: Market): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: m.venue,
    pair: m.pair,
    entries_paused: false,
    mode: "paper",
    pack_id: m.pack,
    armed_count: 2,
  };
}

function chartOf(m: Market): PaperChart {
  return {
    schema_version: "1",
    armed: true,
    venue: m.venue,
    pair: m.pair,
    mode: "paper",
    pack_id: m.pack,
    starting_cash: "1000",
    pnl: [
      { ts_ms: 1000, value: "0" },
      { ts_ms: 2000, value: m === SOL ? "-12.5" : "7.1" },
    ],
    position: [
      { ts_ms: 1000, qty: "0" },
      { ts_ms: 2000, qty: m.held },
    ],
    marks: [],
  };
}

function pick(select?: PaperStatusSelect): Market {
  return select?.pair === SOL.pair ? SOL : BTC;
}

const OK: PaperCommandResult = {
  schema_version: "1",
  code: "ok",
  ok: true,
  message: "ok",
  effect: "changed",
  revision_before: "a",
  revision_after: "b",
};

function twoStrategyClient(): PaperClient & { getChart: ReturnType<typeof vi.fn> } {
  return {
    getStatus: vi.fn((select?: PaperStatusSelect) => Promise.resolve(statusOf(pick(select)))),
    getPosition: vi.fn((select?: PaperStatusSelect) => {
      const m = pick(select);
      return Promise.resolve({
        schema_version: "1",
        armed: true,
        venue: m.venue,
        pair: m.pair,
        mode: "paper",
        free_cash: "900",
        holdings: [{ symbol: m.pair.slice(0, 3), qty: m.held }],
        as_of_run: null,
      });
    }),
    getChart: vi.fn((select?: PaperStatusSelect) => Promise.resolve(chartOf(pick(select)))),
    pauseEntries: vi.fn().mockResolvedValue(OK),
    resumeEntries: vi.fn().mockResolvedValue(OK),
    disarm: vi.fn().mockResolvedValue(OK),
  };
}

function positionTop(): string {
  const svg = screen.getByTestId("paper-position-chart-svg");
  return svg.querySelector(".kbot-paper-chart__tick")?.textContent ?? "";
}

describe("Paper status charts follow the strategy shown", () => {
  it("draws SOL's charts when SOL's status is open", async () => {
    const client = twoStrategyClient();
    render(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} />);

    await screen.findByTestId("paper-position-chart-svg");
    expect(client.getChart).toHaveBeenCalledWith({ venue: SOL.venue, pair: SOL.pair });
    expect(client.getChart).not.toHaveBeenCalledWith({ venue: BTC.venue, pair: BTC.pair });
    expect(positionTop()).toBe("3.07");
  });

  it("names the market the status shows when nothing is selected", async () => {
    const client = twoStrategyClient();
    render(<StatusPanel client={client} />);

    await screen.findByTestId("paper-position-chart-svg");
    expect(client.getChart).toHaveBeenCalledWith({ venue: BTC.venue, pair: BTC.pair });
    expect(positionTop()).toBe("0.0054");
  });

  it("redraws for the newly picked strategy", async () => {
    const client = twoStrategyClient();
    const view = render(
      <StatusPanel client={client} select={{ venue: BTC.venue, pair: BTC.pair }} />,
    );
    await screen.findByTestId("paper-position-chart-svg");
    expect(positionTop()).toBe("0.0054");

    view.rerender(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} />);

    await waitFor(() => expect(positionTop()).toBe("3.07"));
    expect(client.getChart).toHaveBeenLastCalledWith({ venue: SOL.venue, pair: SOL.pair });
  });

  it("shows the reading line, not the old strategy's chart, while the new one loads", async () => {
    const client = twoStrategyClient();
    let release: (chart: PaperChart) => void = () => undefined;
    const view = render(
      <StatusPanel client={client} select={{ venue: BTC.venue, pair: BTC.pair }} />,
    );
    // The first read can be slow on a loaded runner; the 1 s default flaked.
    await screen.findByTestId("paper-position-chart-svg", undefined, { timeout: 8000 });
    expect(positionTop()).toBe("0.0054");

    client.getChart.mockImplementation(
      () => new Promise<PaperChart>((resolve) => { release = resolve; }),
    );
    view.rerender(<StatusPanel client={client} select={{ venue: SOL.venue, pair: SOL.pair }} />);
    await waitFor(() =>
      expect(screen.getByTestId("paper-status-pack").textContent).toBe(
        `${SOL.pack} on ${SOL.venue} ${SOL.pair}`,
      ),
    );

    expect(screen.getByTestId("paper-chart-loading").textContent).toBe("Reading paper chart…");
    expect(screen.queryByTestId("paper-position-chart-svg")).toBeNull();

    // The new chart sends its read from an effect that can run after the
    // commit that names SOL. Release that read, not one not yet sent: an
    // early release() is a no-op and the chart then never loads.
    await waitFor(() =>
      expect(client.getChart).toHaveBeenLastCalledWith({ venue: SOL.venue, pair: SOL.pair }),
    );
    release(chartOf(SOL));
    await waitFor(() => expect(positionTop()).toBe("3.07"));
  }, 15_000);
});
