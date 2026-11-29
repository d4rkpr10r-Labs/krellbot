import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PaperPnlPositionChart } from "./PaperPnlPositionChart";
import type { PaperChart, PaperClient, PaperStatusSelect } from "./client";

afterEach(cleanup);

/**
 * Each strategy's status draws its own charts: the chart reads the market
 * it is given and never draws a body for another market. Every client is
 * an in-memory fake for ``GET /api/v1/paper/chart``; numbers are fixture
 * data, not market performance.
 */

const BTC: PaperStatusSelect = { venue: "binance", pair: "BTCUSDT" };
const SOL: PaperStatusSelect = { venue: "kraken", pair: "SOLUSD" };

function chartFor(market: PaperStatusSelect, qty: string): PaperChart {
  return {
    schema_version: "1",
    armed: true,
    venue: market.venue,
    pair: market.pair,
    mode: "paper",
    pack_id: `pack-${market.pair}`,
    starting_cash: "1000",
    pnl: [
      { ts_ms: 1000, value: "-1" },
      { ts_ms: 2000, value: "3" },
    ],
    position: [
      { ts_ms: 1000, qty: "0" },
      { ts_ms: 2000, qty },
    ],
    marks: [],
  };
}

function clientServing(): Pick<PaperClient, "getChart"> & {
  getChart: ReturnType<typeof vi.fn>;
} {
  return {
    getChart: vi.fn((select?: PaperStatusSelect) =>
      Promise.resolve(
        select?.pair === SOL.pair ? chartFor(SOL, "3.06676") : chartFor(BTC, "0.0054"),
      ),
    ),
  };
}

function positionTop(): string {
  const svg = screen.getByTestId("paper-position-chart-svg");
  return svg.querySelector(".kbot-paper-chart__tick")?.textContent ?? "";
}

describe("PaperPnlPositionChart for one strategy's market", () => {
  it("reads the chart for the market it is given", async () => {
    const client = clientServing();
    render(<PaperPnlPositionChart client={client} armed={true} market={SOL} />);

    await screen.findByTestId("paper-position-chart-svg");
    expect(client.getChart).toHaveBeenCalledTimes(1);
    expect(client.getChart).toHaveBeenCalledWith(SOL);
    expect(positionTop()).toBe("3.07");
  });

  it("reads again and draws the new strategy when the market changes", async () => {
    const client = clientServing();
    const view = render(
      <PaperPnlPositionChart client={client} armed={true} market={BTC} />,
    );
    await screen.findByTestId("paper-position-chart-svg");
    expect(positionTop()).toBe("0.0054");

    view.rerender(
      <PaperPnlPositionChart client={client} armed={true} market={{ ...SOL }} />,
    );
    await waitFor(() => expect(positionTop()).toBe("3.07"));
    expect(client.getChart).toHaveBeenLastCalledWith(SOL);
    expect(client.getChart).toHaveBeenCalledTimes(2);
  });

  it("does not read again when the same market arrives as a new object", async () => {
    const client = clientServing();
    const view = render(
      <PaperPnlPositionChart client={client} armed={true} market={SOL} />,
    );
    await screen.findByTestId("paper-position-chart-svg");

    view.rerender(
      <PaperPnlPositionChart client={client} armed={true} market={{ ...SOL }} />,
    );
    await screen.findByTestId("paper-position-chart-svg");
    expect(client.getChart).toHaveBeenCalledTimes(1);
  });

  it("refuses to draw a chart that names another market", async () => {
    const client = {
      getChart: vi.fn().mockResolvedValue(chartFor(BTC, "0.0054")),
    };
    render(<PaperPnlPositionChart client={client} armed={true} market={SOL} />);

    const alert = await screen.findByTestId("paper-chart-unavailable");
    expect(alert.textContent).toBe(
      "Paper chart unavailable: This chart is for another strategy.",
    );
    expect(screen.queryByTestId("paper-pnl-chart-svg")).toBeNull();
    expect(screen.queryByTestId("paper-position-chart-svg")).toBeNull();
    // The refused body's market is never named either.
    expect(
      screen.getByTestId("paper-pnl-position-chart").getAttribute("aria-label"),
    ).toBe("Paper P&L and position charts");
  });

  it("names the drawn strategy's pair and venue in the accessible names", async () => {
    const client = clientServing();
    render(<PaperPnlPositionChart client={client} armed={true} market={SOL} />);

    expect(
      screen.getByTestId("paper-pnl-position-chart").getAttribute("aria-label"),
    ).toBe("Paper P&L and position charts");
    await screen.findByTestId("paper-position-chart-svg");

    expect(
      screen.getByTestId("paper-pnl-position-chart").getAttribute("aria-label"),
    ).toBe("Paper P&L and position charts for SOLUSD on kraken");
    expect(screen.getByRole("img", { name: "SOLUSD P&L, 2 points" })).toBeTruthy();
    expect(
      screen.getByRole("img", { name: "SOLUSD Position, 2 points" }),
    ).toBeTruthy();
    // The visible titles stay short.
    expect(
      screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent),
    ).toEqual(["P&L", "Position"]);
  });

  it("takes the names from the chart it drew, not from the market it asked for", async () => {
    const client = {
      getChart: vi.fn().mockResolvedValue(chartFor(SOL, "3.06676")),
    };
    render(<PaperPnlPositionChart client={client} armed={true} />);

    await screen.findByTestId("paper-position-chart-svg");
    expect(
      screen.getByTestId("paper-pnl-position-chart").getAttribute("aria-label"),
    ).toBe("Paper P&L and position charts for SOLUSD on kraken");
    expect(screen.getByRole("img", { name: "SOLUSD P&L, 2 points" })).toBeTruthy();
  });
});
