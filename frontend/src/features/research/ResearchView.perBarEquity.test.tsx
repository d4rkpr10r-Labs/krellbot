import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { createHttpClient, type TimedEquityMonth, type TimedEquityRow } from "./client";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { TimedEquity } from "./TimedEquity";

/**
 * Per-bar equity in a research result (ADR 0808 over ADR 0814): the
 * strategy against buy and hold, its drawdown and its UTC months, read on
 * request from `GET /api/v1/jobs/{id}/equity`.
 *
 * Transport: the view runs on in-memory fakes of the other research reads,
 * and the real HTTP client reads per-bar equity through a stubbed fetch, so
 * each body and 404 code is exactly what the route serves. The two series
 * were worked out by `krellbot.application.timed_equity` itself over the
 * hourly marks shown (2024-01-31 21:00 UTC on): synthetic backtest
 * figures, never market performance.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

type Fixture = { rows: TimedEquityRow[]; months: TimedEquityMonth[] };

const ZOOM: Fixture = {
  rows: [
    [1706734800000, "10000.00", "10000", "0"],
    [1706738400000, "10250.5", "9900", "0"],
    [1706742000000, "10100", "9950", "1.468221062387200624359787327"],
    [1706745600000, "8200", "10200", "20.00390224867079654650992635"],
    [1706749200000, "9000", "10100", "12.19940490707770352665723623"],
  ],
  months: [
    { month: "2024-01", partial: true, gap: false, return_pct: "1.00" },
    { month: "2024-02", partial: true, gap: false, return_pct: "-10.89108910891089108910891089" },
  ],
};

// Missing bars after 2024-02-01 00:00, then a time that repeats on 2024-04-01.
const GAPS: Fixture = {
  rows: [
    [1706738400000, "10000.00", "10000", "0"],
    [1706742000000, "9900", "10050", "1.00"],
    [1706745600000, "9800", "10100", "2.00"],
    [1711929600000, "9700", "10150", "3.00"],
    [1711929600000, "9750.5", "10150", "2.49500"],
  ],
  months: [
    { month: "2024-01", partial: true, gap: false, return_pct: "-1.00" },
    { month: "2024-02", partial: true, gap: true, return_pct: null },
    { month: "2024-04", partial: true, gap: true, return_pct: null },
  ],
};

function body(jobId: string, fixture: Fixture): Record<string, unknown> {
  return {
    schema_version: "1",
    job_id: jobId,
    basis: "backtest",
    run_id: "a1".repeat(32),
    receipt_canonical_sha256: "b2".repeat(32),
    series_sha256: "c3".repeat(32),
    ...fixture,
  };
}

function reply(status: number, payload: unknown): Response {
  return new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
}

function traceOf(fixture: Fixture): Array<Record<string, unknown>> {
  return fixture.rows.map(([bar_ts], index) => ({
    bar_ts,
    input: { close: 100 + index },
    target: { reason: "flat" },
    conditions: [],
  }));
}

/** Fakes for the other reads; per-bar equity goes through the real client and `fetch`. */
function storedClient(trace: Array<Record<string, unknown>>): ResearchClient {
  return {
    submitRun: vi.fn(),
    getJob: vi.fn(),
    cancelJob: vi.fn(),
    getResultDownload: vi.fn(),
    getResult: vi.fn(async () => ({ legacy_receipt: { equity_curve: [0, 2.5, -10] }, trace })),
    getTimedEquity: createHttpClient().getTimedEquity,
  };
}

function stubFetch(answer: (url: string, init?: RequestInit) => Promise<Response>) {
  const fetchMock = vi.fn(answer);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function equityCalls(fetchMock: ReturnType<typeof stubFetch>): string[] {
  return fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.endsWith("/equity"));
}

async function openJob(fixture: Fixture, jobId = "job-a") {
  const client = storedClient(traceOf(fixture));
  const view = render(<ResearchView client={client} openedJob={{ id: jobId }} />);
  const section = await screen.findByTestId("research-timed-equity");
  return { client, view, section };
}

async function load(section: HTMLElement): Promise<void> {
  fireEvent.click(within(section).getByRole("button", { name: "Show per-bar equity" }));
  await within(section).findByTestId("research-timed-equity-strategy");
}

const points = (testId: string): number =>
  screen.getByTestId(testId).getAttribute("points")!.trim().split(" ").length;

const LINES = ["research-timed-equity-strategy", "research-timed-equity-benchmark", "research-timed-equity-drawdown"];

describe("Per-bar equity in a research result", () => {
  it("reads nothing until asked, shows the wait, and asks once however often it is pressed", async () => {
    let answer!: (response: Response) => void;
    const fetchMock = stubFetch(() => new Promise((done) => { answer = done; }));
    const { section } = await openJob(ZOOM);
    // The result opens normally without the series: the receipt curve and price chart are there.
    expect(screen.getByTestId("research-equity-curve-svg")).toBeTruthy();
    expect(screen.getByTestId("research-price-with-trades-svg")).toBeTruthy();
    expect(equityCalls(fetchMock)).toEqual([]);

    const button = within(section).getByRole("button", { name: "Show per-bar equity" });
    fireEvent.click(button);
    expect(equityCalls(fetchMock)).toEqual(["/api/v1/jobs/job-a/equity"]);
    expect(button.textContent).toBe("Reading per-bar equity…");
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(within(section).getByRole("status").textContent).toMatch(/A long run can take several seconds/);
    fireEvent.click(button);
    expect(equityCalls(fetchMock)).toHaveLength(1);

    await act(async () => answer(reply(200, body("job-a", ZOOM))));
    await within(section).findByTestId("research-timed-equity-strategy");
    expect(within(section).queryByRole("button", { name: /per-bar equity/ })).toBeNull();
    expect(within(section).getByRole("status").textContent).toBe("Per-bar equity of 5 bars.");
    expect(within(section).getByText(/not market performance/)).toBeTruthy();
  });

  it("zooms strategy, buy and hold and drawdown to the same bars and keeps the high from before the window", async () => {
    stubFetch(async () => reply(200, body("job-a", ZOOM)));
    const { section } = await openJob(ZOOM);
    await load(section);
    for (const line of LINES) expect(points(line)).toBe(5);

    fireEvent.change(screen.getByRole("slider", { name: "Start bar" }), { target: { value: "3" } });
    for (const line of LINES) expect(points(line)).toBe(2);
    expect(within(section).getByTestId("research-timed-equity-window").textContent).toMatch(
      /^Bars 3–4 · 2024-02-01 00:00 to 2024-02-01 01:00 UTC\./,
    );

    // The inspector reads the served digits; bar 3's high is bar 1's, outside the window.
    const inspect = within(section).getByRole("slider", { name: "Inspect bar" });
    expect([inspect.getAttribute("min"), inspect.getAttribute("max")]).toEqual(["3", "4"]);
    fireEvent.change(inspect, { target: { value: "3" } });
    expect(screen.getByTestId("research-timed-equity-readout-strategy").textContent).toBe("8200");
    expect(screen.getByTestId("research-timed-equity-readout-held").textContent).toBe("10200");
    expect(screen.getByTestId("research-timed-equity-readout-drawdown").textContent).toBe(
      "20.00390224867079654650992635%",
    );
    expect(within(section).getByText("2024-02-01T00:00:00.000Z")).toBeTruthy();
    expect(inspect.getAttribute("aria-valuetext")).toBe(
      "Bar 3, 2024-02-01 00:00 UTC: strategy 8200, buy and hold 10200, drawdown 20.00390224867079654650992635%",
    );
    expect(screen.getByTestId("research-timed-equity-losses").getAttribute("aria-label")).toBe(
      "Drawdown, 2 bars from 2024-02-01 00:00 to 2024-02-01 01:00 UTC: deepest 20.00390224867079654650992635% at 2024-02-01 00:00 UTC",
    );
  });

  it("prints every month's sign and value beside its tint, and every digit in the table", async () => {
    stubFetch(async () => reply(200, body("job-a", ZOOM)));
    const { section } = await openJob(ZOOM);
    await load(section);
    const heatmap = within(section).getByTestId("research-timed-equity-heatmap");
    const jan = heatmap.querySelector('[data-month="2024-01"]')!;
    const feb = heatmap.querySelector('[data-month="2024-02"]')!;
    expect(jan.textContent).toBe("Jan+1.00%Part of the month");
    expect(feb.textContent).toBe("Feb-10.89%Part of the month");
    expect(feb.getAttribute("title")).toBe("-10.89108910891089108910891089%");
    // Zooming leaves the whole-run months as they are.
    fireEvent.change(screen.getByRole("slider", { name: "Start bar" }), { target: { value: "4" } });
    expect(heatmap.querySelector('[data-month="2024-01"]')!.textContent).toBe("Jan+1.00%Part of the month");
    const table = within(section).getByTestId("research-timed-equity-month-table");
    expect(within(table).getByTestId("research-timed-equity-month-2024-02").textContent).toBe(
      "2024-02-10.89108910891089108910891089yesno",
    );
  });

  it("shows months with missing bars as no return, months without bars as such, and draws a repeated bar time", async () => {
    stubFetch(async () => reply(200, body("job-a", GAPS)));
    const { section } = await openJob(GAPS);
    await load(section);
    expect(points("research-timed-equity-strategy")).toBe(5);
    const heatmap = within(section).getByTestId("research-timed-equity-heatmap");
    const year = within(heatmap).getByRole("list", { name: "2024" });
    expect(within(year).getAllByRole("listitem").map((tile) => tile.textContent)).toEqual([
      "Jan-1.00%Part of the month",
      "FebNo returnPart of the month · Missing or uneven bars",
      "MarNo bars",
      "AprNo returnPart of the month · Missing or uneven bars",
    ]);
    // No return is never tinted as if it were a figure.
    expect((heatmap.querySelector('[data-month="2024-02"]') as HTMLElement).style.backgroundColor).toBe("");
    const rows = within(within(section).getByTestId("research-timed-equity-month-table")).getAllByRole("row");
    expect(rows.slice(1).map((row) => row.textContent)).toEqual([
      "2024-01-1.00yesno",
      "2024-02no returnyesyes",
      "2024-03no bars——",
      "2024-04no returnyesyes",
    ]);
  });

  it.each([
    ["equity_unavailable", /^This run kept no per-bar equity\..*run this backtest again/],
    ["equity_unreadable", /^This run's per-bar equity is damaged or belongs to another run.*run this backtest again/],
    ["not_found", /^Krellbot no longer has this job/],
  ])("says what happened and what to do when the route answers %s", async (code, words) => {
    stubFetch(async () => reply(404, { code, message: "fixed words" }));
    const { section } = await openJob(ZOOM);
    fireEvent.click(within(section).getByRole("button", { name: "Show per-bar equity" }));
    const status = within(section).getByRole("status");
    await vi.waitFor(() => expect(status.textContent).toMatch(words));
    expect(within(section).queryByRole("button", { name: /per-bar equity/ })).toBeNull();
    expect(within(section).queryByTestId("research-timed-equity-strategy")).toBeNull();
    // The rest of the result stays.
    expect(screen.getByTestId("research-equity-curve-svg")).toBeTruthy();
  });

  it("offers the read again after a failed one", async () => {
    const fetchMock = stubFetch(async () => reply(500, { code: "internal" }));
    const { section } = await openJob(ZOOM);
    fireEvent.click(within(section).getByRole("button", { name: "Show per-bar equity" }));
    expect((await within(section).findByRole("alert")).textContent).toBe(
      "Reading per-bar equity failed (request failed: 500). Use Show per-bar equity to try again.",
    );
    fetchMock.mockImplementation(async () => reply(200, body("job-a", ZOOM)));
    await load(section);
    expect(equityCalls(fetchMock)).toHaveLength(2);
  });

  it.each([
    ["another job", body("job-b", ZOOM)],
    ["other bars", body("job-a", { ...ZOOM, rows: ZOOM.rows.map(([ts, ...rest]): TimedEquityRow => [ts + 1, ...rest]) })],
    ["fewer bars", body("job-a", { ...ZOOM, rows: ZOOM.rows.slice(1) })],
  ])("never draws a series of %s", async (_case, payload) => {
    stubFetch(async () => reply(200, payload));
    const { section } = await openJob(ZOOM);
    fireEvent.click(within(section).getByRole("button", { name: "Show per-bar equity" }));
    const status = within(section).getByRole("status");
    await vi.waitFor(() => expect(status.textContent).toMatch(/(does not match|belongs to another run)/));
    expect(within(section).queryByTestId("research-timed-equity-strategy")).toBeNull();
  });

  it("drops a read still in flight when another job opens, and never draws its late answer", async () => {
    let late!: (response: Response) => void;
    let signal: AbortSignal | undefined;
    const fetchMock = stubFetch((_url, init) => {
      signal = init?.signal ?? undefined;
      return new Promise((done) => { late = done; });
    });
    const { client, view, section } = await openJob(ZOOM);
    fireEvent.click(within(section).getByRole("button", { name: "Show per-bar equity" }));
    expect(signal?.aborted).toBe(false);

    view.rerender(<ResearchView client={client} openedJob={{ id: "job-b" }} />);
    const next = await screen.findByTestId("research-timed-equity");
    expect(signal?.aborted).toBe(true);
    await act(async () => late(reply(200, body("job-a", ZOOM))));
    expect(within(next).getByRole("button", { name: "Show per-bar equity" }).getAttribute("aria-busy")).toBe("false");
    expect(within(next).queryByTestId("research-timed-equity-strategy")).toBeNull();
    expect(equityCalls(fetchMock)).toEqual(["/api/v1/jobs/job-a/equity"]);
  });

  it("offers the read again when the reader it was waiting on is replaced", async () => {
    let signal: AbortSignal | undefined;
    const first = vi.fn((_jobId: string, given?: AbortSignal) => {
      signal = given;
      return new Promise<never>(() => {});
    });
    const second = vi.fn();
    const trace = traceOf(ZOOM);
    const view = render(<TimedEquity jobId="job-a" trace={trace} read={first} range={null} canZoom={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Show per-bar equity" }));
    expect(screen.getByRole("button", { name: "Reading per-bar equity…" })).toBeTruthy();

    view.rerender(<TimedEquity jobId="job-a" trace={trace} read={second} range={null} canZoom={false} />);
    expect(signal?.aborted).toBe(true);
    const button = screen.getByRole("button", { name: "Show per-bar equity" });
    expect(button.getAttribute("aria-busy")).toBe("false");
    expect(screen.getByRole("status").textContent).toBe("");
    expect(second).not.toHaveBeenCalled();
  });

  it.each([
    [330, ["2024-01-31 21:00", "2024-02-01 01:00"]],
    [260, ["2024-01-3121:00", "2024-02-0101:00"]],
    [200, ["2024-01-3121:00", "2024-02-0101:00"]],
  ])("draws its charts %i px wide when shown that wide, so axis text is not scaled down", async (width, times) => {
    stubFetch(async () => reply(200, body("job-a", ZOOM)));
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const shown = this.classList.contains("kbot-timed-equity__charts") ? width : 0;
      return { x: 0, y: 0, top: 0, left: 0, right: shown, bottom: 0, width: shown, height: 0, toJSON: () => ({}) };
    });
    onTestFinished(() => {
      vi.restoreAllMocks();
    });
    const { section } = await openJob(ZOOM);
    await load(section);
    for (const chart of ["research-timed-equity-values", "research-timed-equity-losses"]) {
      const svg = screen.getByTestId(chart);
      expect(svg.getAttribute("viewBox")).toBe(`0 0 ${width} 220`);
      const axis = [...svg.querySelectorAll(".kbot-research__equity-curve-axis")];
      expect(axis.map((label) => label.textContent)).toEqual(times);
      // Ticks sit left of the plot, which starts after the widest label.
      const plot = svg.querySelector(".kbot-research__equity-curve-plot")!;
      const left = Number(plot.getAttribute("x"));
      for (const tick of svg.querySelectorAll(".kbot-research__equity-curve-tick")) {
        expect(Number(tick.getAttribute("x"))).toBeLessThan(left);
        expect(tick.textContent!.length * 7.5).toBeLessThanOrEqual(Number(tick.getAttribute("x")));
      }
      expect(left + Number(plot.getAttribute("width"))).toBeLessThanOrEqual(width);
    }
    // On two lines the date and the time are separate lines of the same label.
    const [first, lastTime] = screen.getByTestId("research-timed-equity-values").querySelectorAll(".kbot-research__equity-curve-axis");
    expect(first.querySelectorAll("tspan")).toHaveLength(width < 330 ? 2 : 0);
    // Where even two-line labels would meet, the last one sits a row pair lower.
    const drop = Number(lastTime.getAttribute("y")) - Number(first.getAttribute("y"));
    expect(drop).toBe(width === 200 ? 28 : 0);
  });

  it("lets the month table scroll sideways by keyboard and fades the side with more past it", async () => {
    stubFetch(async () => reply(200, body("job-a", ZOOM)));
    const { section } = await openJob(ZOOM);
    await load(section);
    const scroller = within(section).getByRole("region", { name: "Monthly returns table, scrolls sideways" });
    expect(scroller.tabIndex).toBe(0);
    expect(scroller.contains(within(section).getByTestId("research-timed-equity-month-table"))).toBe(true);
    Object.defineProperty(scroller, "scrollWidth", { configurable: true, value: 500 });
    Object.defineProperty(scroller, "clientWidth", { configurable: true, value: 300 });
    const at = (left: number): string | null => {
      scroller.scrollLeft = left;
      fireEvent.scroll(scroller);
      return scroller.getAttribute("data-fade");
    };
    expect([at(0), at(100), at(200)]).toEqual(["end", "both", "start"]);
    Object.defineProperty(scroller, "scrollWidth", { configurable: true, value: 300 });
    expect(at(0)).toBeNull();
  });
});
