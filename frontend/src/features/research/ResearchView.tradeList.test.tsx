import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createHttpClient,
  readResearchAnalytics,
  type ResearchAnalytics,
} from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

/**
 * The backtest trade list and risk metrics (F30): an Advanced disclosure in
 * the Research result, labelled backtest, read on request from
 * `GET /api/v1/jobs/{id}/analytics`.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in
 * for the loopback research API, and the client tests stub fetch.
 *
 * Fixtures: `analytics` is the side-car body the hand-worked backend fixture
 * in tests/test_backtest_trade_excursions.py produces
 * (`ResearchService.run_with_cost_reruns` over its BARS, 11033.022 starting
 * cash, 10 bps fee, 20 bps slippage), copied verbatim; `dustAnalytics` is the
 * same fixture at 0.0000001 starting cash, where every entry buys nothing.
 * The wire body also carries `schema_version`, `bar_count`, `job_id`,
 * `run_id` and `receipt_canonical_sha256`, which the client does not keep.
 * The bars are stamped from the epoch (bar i opens at i hours). A test that
 * changes a field says which and why. All of it is synthetic backtest data,
 * never market performance.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

const receipt = {
  engine_version: "0.9.7",
  pack_sha256: "abc",
  data_manifest_sha256: "feedface",
  venue: "kraken",
  pair: "SUIUSD",
  tf: "1h",
  from: "1970-01-01",
  to: "1970-01-01",
  fee_bps: 10,
  slippage_bps: 20,
  slippage_mult: 1.0,
  metrics: { total_return_pct: -19.0, trade_count: 3 },
  equity_curve: [0, -19.0],
};

const stored: StoredResult = { legacy_receipt: receipt, trace: [] };

const analytics: ResearchAnalytics = {
  basis: "backtest",
  tf: "1h",
  trades: [
    {
      entry_ts_ms: 10800000,
      exit_ts_ms: 18000000,
      bars_held: 2,
      qty: "100.00000000",
      entry_price: "110.2200",
      exit_price: "111.7760",
      entry_fee: "11.022000000000",
      exit_fee: "11.177600000000",
      fees: "22.199600000000",
      exit_kind: "signal",
      planned_stop: "99.0",
      stop_fill: null,
      net_pnl: "133.400400000000",
      return_pct: "1.209101187326554773479106631",
      mae_price: "104",
      mae_pct: "-5.643258936672110324804935580",
      mfe_price: "120",
      mfe_pct: "8.873162765378334240609689700",
    },
    {
      entry_ts_ms: 28800000,
      exit_ts_ms: 36000000,
      bars_held: 2,
      qty: "85.63847023",
      entry_price: "130.2600",
      exit_price: "116.76600",
      entry_fee: "11.1552671321598",
      exit_fee: "9.99966161487618",
      fees: "21.15492874703598",
      exit_kind: "stop",
      planned_stop: "117.0",
      stop_fill: "116.76600",
      net_pnl: "-1176.76044603065598",
      return_pct: "-10.53838377191670604844257539",
      mae_price: "117.0",
      mae_pct: "-10.17964071856287425149700599",
      mfe_price: "140",
      mfe_pct: "7.477352986335022263165975700",
    },
    {
      entry_ts_ms: 46800000,
      exit_ts_ms: 46800000,
      bars_held: 0,
      qty: "79.67810196",
      entry_price: "125.2500",
      exit_price: "112.27500",
      entry_fee: "9.979682270490",
      exit_fee: "8.9458588975590",
      fees: "18.9255411680490",
      exit_kind: "stop",
      planned_stop: "112.5",
      stop_fill: "112.27500",
      net_pnl: "-1052.7489140990490",
      return_pct: "-10.53838377191670604844257539",
      mae_price: "112.5",
      mae_pct: "-10.17964071856287425149700599",
      mfe_price: "125",
      mfe_pct: "-0.1996007984031936127744511000",
    },
  ],
  open_trade: {
    entry_ts_ms: 57600000,
    bars_held: 2,
    qty: "74.25137271",
    entry_price: "120.2400",
    entry_fee: "8.9279850546504",
    planned_stop: "108.0",
    mae_price: "116",
    mae_pct: "-3.526280771789753825681969390",
    mfe_price: "126",
    mfe_pct: "4.790419161676646706586826300",
  },
  missed_entries: [],
  risk: {
    return_count: 17,
    bars_per_year: "8766",
    volatility_pct: "459.3368165863840804841231356",
    sharpe: "-16.99853707694424653263923911",
    sortino: "-18.36479249985303749497923454",
    longest_drawdown: { bars: 8, start_ts_ms: 32400000, end_ts_ms: 61200000, recovered: false },
    trade_count: 3,
    wins: 1,
    losses: 2,
    win_rate_pct: "33.33333333333333333333333333",
    profit_factor: "0.05983397171844088418401574214",
    expectancy: "-698.70298670990166",
  },
};

const dustAnalytics: ResearchAnalytics = {
  basis: "backtest",
  tf: "1h",
  trades: [],
  open_trade: null,
  missed_entries: [
    { ts_ms: 10800000, price: "110.2200" },
    { ts_ms: 28800000, price: "130.2600" },
    { ts_ms: 46800000, price: "125.2500" },
    { ts_ms: 57600000, price: "120.2400" },
  ],
  risk: {
    return_count: 17,
    bars_per_year: "8766",
    volatility_pct: "0.00000000000000000000000000",
    sharpe: null,
    sortino: null,
    longest_drawdown: { bars: 0, start_ts_ms: null, end_ts_ms: null, recovered: null },
    trade_count: 0,
    wins: 0,
    losses: 0,
    win_rate_pct: null,
    profit_factor: null,
    expectancy: null,
  },
};

/** The wire body: the analytics plus the side-car fields the client drops. */
function wireBody(body: ResearchAnalytics): Record<string, unknown> {
  return {
    schema_version: "1",
    bar_count: 18,
    ...body,
    job_id: "job-1",
    run_id: "3f".repeat(32),
    receipt_canonical_sha256: "a1".repeat(32),
  };
}

function makeClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-trades", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "job-trades", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getAnalytics: vi.fn().mockResolvedValue(analytics),
    ...overrides,
  };
}

function fillForm(): void {
  fireEvent.change(screen.getByLabelText(/dataset path/i), {
    target: { value: "fixtures/synthetic.csv" },
  });
  fireEvent.change(screen.getByLabelText(/fee basis points/i), {
    target: { value: "10" },
  });
  fireEvent.change(screen.getByLabelText(/^from$/i), { target: { value: "0" } });
  fireEvent.change(screen.getByLabelText(/^to$/i), { target: { value: "1000" } });
}

async function runAndShowPanel(client: ResearchClient): Promise<HTMLElement> {
  render(<ResearchView client={client} />);
  fillForm();
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  await screen.findByTestId("research-result");
  return screen.getByTestId("research-analytics");
}

function openDisclosure(): void {
  fireEvent.click(screen.getByTestId("research-analytics-disclosure-toggle"));
}

async function showTradesAndRisk(): Promise<void> {
  openDisclosure();
  fireEvent.click(screen.getByRole("button", { name: "Show trades and risk" }));
  await screen.findByTestId("research-analytics-volatility");
}

function text(testId: string): string | null {
  return screen.getByTestId(testId).textContent;
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

describe("Research trades and risk disclosure", () => {
  it("sits collapsed under an Advanced badge in the result, labelled backtest, and reads nothing until asked", async () => {
    const client = makeClient();
    const panel = await runAndShowPanel(client);
    const result = screen.getByTestId("research-result");
    expect(result.contains(panel)).toBe(true);

    const toggle = within(panel).getByTestId("research-analytics-disclosure-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.textContent).toContain("Trades and risk");
    expect(toggle.textContent).toContain("Advanced");
    expect(toggle.textContent).toMatch(/backtest/i);
    expect(toggle.textContent).toMatch(/not live market performance/i);
    expect(within(panel).getByTestId("research-analytics-disclosure-body").hidden).toBe(true);
    // The result's honesty label still comes first.
    const honesty = within(result).getByTestId("research-result-honesty");
    expect(honesty.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(client.getAnalytics).not.toHaveBeenCalled();

    openDisclosure();
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(text("research-analytics-basis")).toBe(
      "Backtest: simulated fills on historical bars, not live market performance.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Show trades and risk" }));
    await screen.findByTestId("research-analytics-trades");
    expect(client.getAnalytics).toHaveBeenCalledTimes(1);
    expect(client.getAnalytics).toHaveBeenCalledWith("job-trades");
    expect(screen.queryByTestId("research-analytics-load")).toBeNull();
  });

  it("shows each risk metric rounded on screen with the exact value in its title", async () => {
    await runAndShowPanel(makeClient());
    await showTradesAndRisk();

    expect(text("research-analytics-volatility")).toBe("459.34%");
    expect(screen.getByTestId("research-analytics-volatility").title).toBe(
      "459.3368165863840804841231356",
    );
    expect(text("research-analytics-sharpe")).toBe("-17.00");
    expect(screen.getByTestId("research-analytics-sharpe").title).toBe("-16.99853707694424653263923911");
    expect(text("research-analytics-sortino")).toBe("-18.36");
    expect(text("research-analytics-longest-drawdown")).toBe("8 bars, still under water at the end");
    expect(screen.getByTestId("research-analytics-longest-drawdown").title).toBe(
      "1970-01-01T09:00:00.000Z to 1970-01-01T17:00:00.000Z",
    );
    expect(text("research-analytics-round-trips")).toBe("3");
    expect(text("research-analytics-win-rate")).toBe("33.33%");
    expect(text("research-analytics-profit-factor")).toBe("0.06");
    expect(text("research-analytics-expectancy")).toBe("-698.70");
    expect(screen.getByTestId("research-analytics-expectancy").title).toBe("-698.70298670990166");

    const panel = screen.getByTestId("research-analytics");
    // Each figure names what it reads and how, as docs/metrics.md defines it.
    expect(panel.textContent).toContain("sample standard deviation of per-bar returns, 8766 bars a year");
    expect(panel.textContent).toContain("risk-free rate 0");
    expect(panel.textContent).toContain("downside deviation across all bars");
    expect(panel.textContent).not.toMatch(/losing bars only/i);
    expect(panel.textContent).toContain("gross profit / gross loss of round trips, after fees");
    expect(panel.textContent).toContain("mean net profit per round trip after fees");
    expect(panel.textContent).not.toContain("$");
  });

  it("reads undefined figures as unavailable and a flat curve as a real zero, never an invented number", async () => {
    // The dust-cash run: no round trips, flat equity.
    await runAndShowPanel(makeClient({ getAnalytics: vi.fn().mockResolvedValue(dustAnalytics) }));
    await showTradesAndRisk();
    expect(text("research-analytics-volatility")).toBe("0.00%");
    expect(text("research-analytics-sharpe")).toBe("unavailable");
    expect(text("research-analytics-sortino")).toBe("unavailable");
    expect(text("research-analytics-longest-drawdown")).toBe("None");
    expect(text("research-analytics-round-trips")).toBe("0");
    expect(text("research-analytics-win-rate")).toBe("unavailable");
    expect(text("research-analytics-profit-factor")).toBe("unavailable");
    expect(text("research-analytics-expectancy")).toBe("unavailable");
    expect(text("research-analytics-no-trades")).toBe("No round trips in this window.");
    expect(screen.queryByTestId("research-analytics-trades")).toBeNull();
    expect(screen.queryByTestId("research-analytics-open-trade")).toBeNull();
    expect(text("research-analytics-missed")).toBe(
      "Missed entries: 4 (the budget bought less than the smallest quantity)",
    );
  });

  it("lists every round trip with how it left, the planned stop beside the stop fill, fees and excursions", async () => {
    await runAndShowPanel(makeClient());
    await showTradesAndRisk();

    const table = screen.getByTestId("research-analytics-trades");
    expect(within(table).getAllByRole("row")).toHaveLength(4); // header + three round trips
    const signal = screen.getByTestId("research-analytics-trade-0");

    const entryTime = within(signal).getByTestId("research-analytics-trade-0-entry").querySelector("time");
    expect(entryTime?.getAttribute("dateTime")).toBe("1970-01-01T03:00:00.000Z");
    const exitTime = within(signal).getByTestId("research-analytics-trade-0-exit").querySelector("time");
    expect(exitTime?.getAttribute("dateTime")).toBe("1970-01-01T05:00:00.000Z");
    expect(text("research-analytics-trade-0-bars")).toBe("2");
    expect(text("research-analytics-trade-0-entry-price")).toBe("110.2200");
    expect(text("research-analytics-trade-0-exit-price")).toBe("111.7760");
    expect(text("research-analytics-trade-0-exit-kind")).toBe("Signal");
    expect(text("research-analytics-trade-0-planned-stop")).toBe("99.0");
    expect(text("research-analytics-trade-0-stop-fill")).toBe("not stopped");
    expect(text("research-analytics-trade-0-fees")).toBe("22.20");
    expect(text("research-analytics-trade-0-net")).toBe("133.40");
    expect(text("research-analytics-trade-0-return")).toBe("1.21%");
    expect(text("research-analytics-trade-0-mae")).toBe("-5.64%");
    expect(text("research-analytics-trade-0-mfe")).toBe("8.87%");

    expect(text("research-analytics-trade-1-exit-kind")).toBe("Stop");
    expect(text("research-analytics-trade-1-planned-stop")).toBe("117.0");
    expect(text("research-analytics-trade-1-stop-fill")).toBe("116.76600");
    expect(text("research-analytics-trade-1-net")).toBe("-1,176.76");
    expect(screen.getByTestId("research-analytics-trade-1-net").title).toBe("-1176.76044603065598");
    expect(text("research-analytics-trade-1-mae")).toBe("-10.18%");

    // Stopped on its own entry candle: held through no close, never above its fill.
    expect(text("research-analytics-trade-2-bars")).toBe("0");
    expect(text("research-analytics-trade-2-exit-kind")).toBe("Stop");
    expect(text("research-analytics-trade-2-planned-stop")).toBe("112.5");
    expect(text("research-analytics-trade-2-stop-fill")).toBe("112.27500");
    expect(text("research-analytics-trade-2-mfe")).toBe("-0.20%");
    expect(table.textContent).not.toContain("$");
  });

  it("names the position still open at the last bar apart from the round trips, exact values kept", async () => {
    await runAndShowPanel(makeClient());
    await showTradesAndRisk();

    const open = screen.getByTestId("research-analytics-open-trade");
    expect(open.textContent).toContain("Still open at the last bar");
    expect(open.textContent).toContain("2 bars");
    expect(open.querySelector("time")?.getAttribute("dateTime")).toBe("1970-01-01T16:00:00.000Z");
    expect(text("research-analytics-open-entry-price")).toBe("120.2400");
    expect(text("research-analytics-open-planned-stop")).toBe("108.0");
    // Shown exactly as sent, so no title repeats it.
    expect(screen.getByTestId("research-analytics-open-planned-stop").title).toBe("");
    expect(text("research-analytics-missed")).toBe("Missed entries: none");
  });

  it("keeps an open position's exact planned stop in its title when the screen rounds it", async () => {
    // Changed field: an ATR stop carries the float ATR's digits
    // (close - Decimal(str(atr)) * mult), more than the 8 places shown.
    const atrStop = "108.12345678901234567";
    const body: ResearchAnalytics = {
      ...analytics,
      open_trade: { ...analytics.open_trade!, planned_stop: atrStop },
    };
    await runAndShowPanel(makeClient({ getAnalytics: vi.fn().mockResolvedValue(body) }));
    await showTradesAndRisk();
    expect(text("research-analytics-open-planned-stop")).toBe("108.12345679");
    expect(screen.getByTestId("research-analytics-open-planned-stop").title).toBe(atrStop);
  });

  it("says when the fills did not reconcile, never a guessed list", async () => {
    // Changed fields: the shape the engine sends when the legs do not
    // reconcile with the ledger (trades, open position, missed entries and
    // the trade statistics all null).
    const unreconciled: ResearchAnalytics = {
      ...analytics,
      trades: null,
      open_trade: null,
      missed_entries: null,
      risk: { ...analytics.risk, trade_count: null, wins: null, losses: null, win_rate_pct: null, profit_factor: null, expectancy: null },
    };
    await runAndShowPanel(makeClient({ getAnalytics: vi.fn().mockResolvedValue(unreconciled) }));
    await showTradesAndRisk();
    expect(text("research-analytics-trades-unavailable")).toBe(
      "Round trips unavailable: this run's fills did not reconcile with its ledger.",
    );
    expect(text("research-analytics-win-rate")).toBe("unavailable");
    expect(text("research-analytics-round-trips")).toBe("unavailable");
    expect(screen.queryByTestId("research-analytics-trades")).toBeNull();
    expect(screen.queryByTestId("research-analytics-missed")).toBeNull();
  });

  it("holds the control busy while loading and says unavailable for a job without analytics", async () => {
    const pending = deferred<ResearchAnalytics | null>();
    await runAndShowPanel(makeClient({ getAnalytics: vi.fn().mockReturnValue(pending.promise) }));
    openDisclosure();
    fireEvent.click(screen.getByRole("button", { name: "Show trades and risk" }));
    const control = await screen.findByTestId("research-analytics-load");
    await waitFor(() => {
      expect((control as HTMLButtonElement).disabled).toBe(true);
    });
    expect(control.getAttribute("aria-busy")).toBe("true");
    expect(control.textContent).toBe("Loading trades and risk…");

    pending.resolve(null);
    expect(await screen.findByTestId("research-analytics-unavailable")).toBeDefined();
    expect(text("research-analytics-unavailable")).toBe("Trades and risk unavailable for this job.");
    expect(screen.queryByTestId("research-analytics-volatility")).toBeNull();
    expect(screen.queryByTestId("research-analytics-load")).toBeNull();
  });

  it("shows a read failure with a retry that reads again", async () => {
    const getAnalytics = vi
      .fn()
      .mockRejectedValueOnce(new Error("request failed: 500"))
      .mockResolvedValueOnce(analytics);
    await runAndShowPanel(makeClient({ getAnalytics }));
    openDisclosure();
    fireEvent.click(screen.getByRole("button", { name: "Show trades and risk" }));
    const error = await screen.findByTestId("research-analytics-error");
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toContain("request failed: 500");
    // The failure keeps the disclosure open so the alert is seen.
    expect(screen.getByTestId("research-analytics-disclosure-toggle").getAttribute("aria-expanded")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "Show trades and risk" }));
    await screen.findByTestId("research-analytics-trades");
    expect(getAnalytics).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("research-analytics-error")).toBeNull();
  });

  it("without an analytics reader the panel says unavailable and offers no control", async () => {
    await runAndShowPanel(makeClient({ getAnalytics: undefined }));
    openDisclosure();
    expect(text("research-analytics-unavailable")).toBe("Trades and risk unavailable for this job.");
    expect(screen.queryByRole("button", { name: "Show trades and risk" })).toBeNull();
  });
});

describe("Research analytics client", () => {
  it("reads the analytics route for the job and keeps every decimal as exact text", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(wireBody(analytics)), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const client = createHttpClient();
    const body = await client.getAnalytics?.("job/1");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/jobs/job%2F1/analytics");
    expect(body).toEqual(analytics);
    expect(body?.risk.sharpe).toBe("-16.99853707694424653263923911");
  });

  it("reads a missing side-car (404) as null", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(JSON.stringify({ code: "analytics_unavailable" }), { status: 404 })),
    );
    expect(await createHttpClient().getAnalytics?.("job-1")).toBeNull();
  });

  it("refuses a malformed body rather than show an invented number", () => {
    expect(readResearchAnalytics(wireBody(analytics))).toEqual(analytics);
    expect(readResearchAnalytics(wireBody(dustAnalytics))).toEqual(dustAnalytics);
    expect(readResearchAnalytics(null)).toBeNull();
    expect(readResearchAnalytics([])).toBeNull();
    // A float where exact decimal text belongs.
    expect(readResearchAnalytics({ ...analytics, risk: { ...analytics.risk, sharpe: 5.5 } })).toBeNull();
    // Exponent notation is not plain decimal text.
    expect(readResearchAnalytics({ ...analytics, risk: { ...analytics.risk, expectancy: "1E+2" } })).toBeNull();
    // An exit kind the engine never produces.
    const badTrade = { ...analytics.trades![0], exit_kind: "liquidation" };
    expect(readResearchAnalytics({ ...analytics, trades: [badTrade] })).toBeNull();
    // A missing risk block.
    const noRisk: Record<string, unknown> = { ...analytics };
    delete noRisk.risk;
    expect(readResearchAnalytics(noRisk)).toBeNull();
    // A non-integer bar count.
    const halfBars = { ...analytics.trades![0], bars_held: 1.5 };
    expect(readResearchAnalytics({ ...analytics, trades: [halfBars] })).toBeNull();
  });
});
