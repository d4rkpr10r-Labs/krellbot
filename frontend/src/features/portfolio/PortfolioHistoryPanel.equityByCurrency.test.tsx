import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PortfolioHistoryPanel } from "./PortfolioHistoryPanel";
import { createPortfolioHttpClient, type PortfolioHistory } from "./client";

/**
 * Portfolio equity is kept per currency (M39.35). The history API serves
 * ``equity_by_quote``, one total per quote currency, and drops the single
 * ``equity`` line when there are several. The panel draws one line per
 * currency and names it, so USD and USDT are never added together.
 *
 * Fixture numbers only; nothing here is market performance.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const USD = [
  { ts_ms: 1000, value: "2000" },
  { ts_ms: 1000, value: "1999.6" },
  { ts_ms: 2000, value: "1423.9570373" },
];
const USDT = [
  { ts_ms: 1500, value: "1000" },
  { ts_ms: 1500, value: "999.9" },
];

function history(overrides: Partial<PortfolioHistory>): PortfolioHistory {
  return { schema_version: "1", equity: [], deployments: [], ...overrides };
}

function renderHistory(body: PortfolioHistory) {
  return render(
    <PortfolioHistoryPanel client={{ getHistory: vi.fn().mockResolvedValue(body) }} />,
  );
}

function pointCount(chart: HTMLElement): number {
  const line = within(chart).getByTestId("portfolio-equity-chart-line");
  return (line.getAttribute("points") ?? "").split(" ").filter(Boolean).length;
}

describe("Portfolio equity by currency", () => {
  it("draws one named line per currency and never one that adds them", async () => {
    renderHistory(history({ equity_by_quote: { USD, USDT } }));

    const charts = await screen.findAllByTestId("portfolio-equity-currency");
    expect(charts.map((chart) => chart.getAttribute("data-quote"))).toEqual(["USD", "USDT"]);
    expect(charts.map((chart) => within(chart).getByTestId("portfolio-equity-currency-name").textContent)).toEqual([
      "USD",
      "USDT",
    ]);
    expect(charts.map(pointCount)).toEqual([3, 2]);
    expect(screen.getAllByTestId("portfolio-equity-chart-line")).toHaveLength(2);
    // The latest total, rounded to the cent for the screen only.
    expect(within(charts[0]).getByTestId("portfolio-equity-latest").textContent).toBe("last 1,423.96");
    expect(within(charts[0]).getByTestId("portfolio-equity-chart-svg").getAttribute("aria-label")).toBe(
      "Portfolio equity in USD, 3 points",
    );
    expect(screen.getByTestId("portfolio-equity-chart").textContent).toContain(
      "Each currency keeps its own total.",
    );
  });

  it("names the one currency when only one exists", async () => {
    renderHistory(history({ equity: USD, equity_by_quote: { USD } }));

    const chart = await screen.findByTestId("portfolio-equity-currency");
    expect(within(chart).getByTestId("portfolio-equity-currency-name").textContent).toBe("USD");
    expect(pointCount(chart)).toBe(3);
    expect(screen.getByTestId("portfolio-equity-chart").textContent).not.toContain("own total");
  });

  it("says a currency has no fills yet while another draws, and draws nothing invented", async () => {
    renderHistory(history({ equity_by_quote: { USD, USDT: [] } }));

    const charts = await screen.findAllByTestId("portfolio-equity-currency");
    expect(charts).toHaveLength(2);
    expect(within(charts[1]).queryByTestId("portfolio-equity-chart-svg")).toBeNull();
    expect(within(charts[1]).getByTestId("portfolio-equity-currency-empty").textContent).toBe("No fills yet.");
  });

  it("stays unavailable when no currency has a fill", async () => {
    renderHistory(history({ equity_by_quote: { USDT: [] } }));

    expect((await screen.findByTestId("portfolio-equity-unavailable")).textContent).toMatch(/unavailable/i);
    expect(screen.queryByTestId("portfolio-equity-chart-svg")).toBeNull();
  });
});

describe("createPortfolioHttpClient equity_by_quote", () => {
  function serve(body: unknown) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => body }));
  }

  it("reads one series per currency from a body with no single equity line", async () => {
    serve({ schema_version: "1", equity_by_quote: { USD, USDT }, deployments: [] });

    const read = await createPortfolioHttpClient().getHistory();
    expect(read.equity).toEqual([]);
    expect(read.equity_by_quote).toEqual({ USD, USDT });
  });

  it("refuses a malformed currency series", async () => {
    serve({ schema_version: "1", equity_by_quote: { USD: [{ ts_ms: 1, value: 2000 }] }, deployments: [] });
    await expect(createPortfolioHttpClient().getHistory()).rejects.toThrow(/equity point malformed/);

    serve({ schema_version: "1", equity_by_quote: { USD: "2000" }, deployments: [] });
    await expect(createPortfolioHttpClient().getHistory()).rejects.toThrow(/equity series malformed/);
  });

  it("reads the times a new run's starting cash joined a total, and ignores what is not a time", async () => {
    serve({
      schema_version: "1",
      equity_by_quote: { USD, USDT },
      equity_new_runs_by_quote: { USD: [1500, "soon", null], USDT: "x" },
      deployments: [],
    });

    const read = await createPortfolioHttpClient().getHistory();
    expect(read.equity_new_runs_by_quote).toEqual({ USD: [1500] });
  });
});

function deployment(venue: string, pair: string, pack_id: string) {
  return {
    venue,
    pair,
    pack_id,
    mode: "paper",
    status: "active",
    starting_cash: "1000",
    fills_total: 1,
    first_ts_ms: 1000,
    last_ts_ms: 2000,
    last_pnl: "-1",
    pnl: [],
  };
}

describe("Portfolio equity says what is not a gain", () => {
  it("labels each line's points in words a phone can read", async () => {
    renderHistory(history({ equity: USD, equity_by_quote: { USD } }));

    const chart = await screen.findByTestId("portfolio-equity-currency");
    // HTML, not SVG text, so it does not shrink with the chart on a phone.
    expect(within(chart).getByTestId("portfolio-equity-axis").tagName).toBe("P");
    expect(within(chart).getByTestId("portfolio-equity-axis").textContent).toBe(
      "Starting cash, then each fill or new run.",
    );
    expect(within(chart).getByTestId("portfolio-equity-chart-svg").textContent).not.toContain("each fill");
  });

  it("says a step up is a new run's starting cash, on the line it happened to", async () => {
    renderHistory(history({ equity_by_quote: { USD, USDT }, equity_new_runs_by_quote: { USD: [1500] } }));

    const [usd, usdt] = await screen.findAllByTestId("portfolio-equity-currency");
    expect(within(usd).getByTestId("portfolio-equity-new-run").textContent).toBe(
      "A step up is a new run's starting cash, not a gain.",
    );
    expect(within(usdt).queryByTestId("portfolio-equity-new-run")).toBeNull();
  });

  it("says runs on one venue share its wallet only when two runs do", async () => {
    const shared = [deployment("kraken", "SOLUSD", "sol-dca"), deployment("kraken", "ETHUSD", "eth-cross")];
    renderHistory(history({ equity: USD, equity_by_quote: { USD }, deployments: shared }));

    expect((await screen.findByTestId("portfolio-equity-shared-wallet")).textContent).toBe(
      "Runs on one venue share its paper wallet and count one starting cash.",
    );
  });

  it("says nothing about shared wallets or new runs when there are none", async () => {
    const apart = [deployment("kraken", "SOLUSD", "sol-dca"), deployment("coinbase", "ETH-USD", "eth-breakout")];
    renderHistory(history({ equity: USD, equity_by_quote: { USD }, deployments: apart }));

    await screen.findByTestId("portfolio-equity-currency");
    expect(screen.queryByTestId("portfolio-equity-shared-wallet")).toBeNull();
    expect(screen.queryByTestId("portfolio-equity-new-run")).toBeNull();
  });
});
