import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import {
  createHttpClient,
  readResearchCoverage,
  researchCoverageLine,
  type ResearchCoverage,
} from "./client";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

/**
 * The coverage manifest beside every research run (F26): the result
 * provenance strip shows one coverage line for the scored window, read on
 * request from `GET /api/v1/jobs/{id}/coverage`.
 *
 * Transport note: the view tests use in-memory vi.fn() clients standing in
 * for the loopback research API, and the client tests stub fetch. Every
 * candle stamp and count below is a synthetic backtest fixture, never
 * market data.
 */

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

// 2026-03-02T00:00:00Z and the hour after it: synthetic bar-open stamps.
const T0 = 1_772_409_600_000;
const HOUR_MS = 3_600_000;

const receipt = {
  engine_version: "0.9.7",
  pack_sha256: "abc",
  data_manifest_sha256: "feedface",
  venue: "kraken",
  pair: "SUIUSD",
  tf: "1h",
  from: "2026-03-02",
  to: "2026-03-02",
  fee_bps: 10,
  slippage_bps: 20,
  slippage_mult: 1.0,
  metrics: { total_return_pct: 1.5, trade_count: 1 },
  equity_curve: [0, 1.5],
};

const stored: StoredResult = { legacy_receipt: receipt, trace: [] };

const complete: ResearchCoverage = {
  label: "complete",
  source_kind: "user CSV — venue not verified",
  tf: "1h",
  first_bar_ms: T0,
  last_bar_ms: T0 + 23 * HOUR_MS,
  bar_count: 24,
  expected_bars: 24,
  missing_count: 0,
  missing_first: [],
  off_grid_count: 0,
  duplicate_count: 0,
  dropped_rows: 0,
};

const incomplete: ResearchCoverage = {
  label: "incomplete",
  source_kind: "content-addressed cache kraken/SUIUSD/1h",
  tf: "1h",
  first_bar_ms: T0,
  last_bar_ms: T0 + 9 * HOUR_MS,
  bar_count: 10,
  expected_bars: 10,
  missing_count: 2,
  missing_first: [T0 + 4 * HOUR_MS, T0 + 7 * HOUR_MS],
  off_grid_count: 0,
  duplicate_count: 2,
  dropped_rows: 1,
};

// Zero counts are left out: the line names only what is wrong.
const COMPLETE_LINE = "Complete: 24 of 24 expected bars · user CSV — venue not verified";

function makeClient(overrides: Partial<ResearchClient> = {}): ResearchClient {
  return {
    submitRun: vi.fn().mockResolvedValue({ id: "job-cov", state: "running" }),
    cancelJob: vi.fn().mockResolvedValue(undefined),
    getResult: vi.fn().mockResolvedValue(stored),
    getJob: vi.fn().mockResolvedValue({ id: "job-cov", state: "succeeded" }),
    getResultDownload: vi.fn().mockResolvedValue(new Response("{}")),
    getCoverage: vi.fn().mockResolvedValue(complete),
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

async function runAndShowStrip(client: ResearchClient): Promise<HTMLElement> {
  render(<ResearchView client={client} />);
  fillForm();
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  await screen.findByTestId("research-result");
  return screen.getByTestId("research-result-context");
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function showCoverage(): void {
  fireEvent.click(screen.getByRole("button", { name: "Show data coverage" }));
}

function coverageText(): string | null {
  return screen.getByTestId("research-result-context-coverage").textContent;
}

describe("Research result provenance: data coverage line", () => {
  it("shows one coverage line in the strip, read on request for the result's job", async () => {
    const client = makeClient();
    const strip = await runAndShowStrip(client);

    // An ordinary result costs no extra request until the reader asks.
    expect(coverageText()).toBe("not loaded");
    expect(client.getCoverage).not.toHaveBeenCalled();

    showCoverage();
    await waitFor(() => {
      expect(within(strip).getByTestId("research-result-context-coverage").textContent).toBe(COMPLETE_LINE);
    });
    expect(strip.textContent).toContain("Data coverage");
    expect(client.getCoverage).toHaveBeenCalledTimes(1);
    expect(client.getCoverage).toHaveBeenCalledWith("job-cov");
    expect(screen.queryByTestId("research-result-context-coverage-load")).toBeNull();
    // Exactly one coverage line.
    expect(within(strip).getAllByTestId("research-result-context-coverage")).toHaveLength(1);

    // The existing provenance items stay as they were.
    expect(within(strip).getByTestId("research-result-context-job").textContent).toBe("job-cov");
    expect(within(strip).getByTestId("research-result-context-fee").textContent).toBe("10");
    expect(within(strip).getByTestId("research-result-context-sha").textContent).toBe("feedface");
    expect(within(strip).getByTestId("research-result-context-window")).toBeDefined();
  });

  it("names the missing bars, the first one in plain time, and lists exact stamps in the title", async () => {
    await runAndShowStrip(makeClient({ getCoverage: vi.fn().mockResolvedValue(incomplete) }));

    showCoverage();
    const firstMissing = plainTime(T0 + 4 * HOUR_MS);
    const secondMissing = plainTime(T0 + 7 * HOUR_MS);
    await waitFor(() => {
      expect(coverageText()).toBe(
        `Incomplete: 8 of 10 expected bars · 2 missing, first ${firstMissing.text} · 2 duplicate timestamps · 1 row did not parse · content-addressed cache kraken/SUIUSD/1h`,
      );
    });
    const value = screen.getByTestId("research-result-context-coverage");
    expect(value.getAttribute("title")).toBe(`First missing bars (UTC): ${firstMissing.iso}, ${secondMissing.iso}`);

    // Every listed missing bar is reachable without hover, in plain time
    // with its exact stamp on the <time> element.
    const list = screen.getByTestId("research-result-context-coverage-missing");
    expect(list.tagName).toBe("DETAILS");
    expect(within(list).getByText("Missing bars (2)")).toBeDefined();
    const times = list.querySelectorAll("time");
    expect(Array.from(times, (t) => t.textContent)).toEqual([firstMissing.text, secondMissing.text]);
    expect(Array.from(times, (t) => t.getAttribute("datetime"))).toEqual([firstMissing.iso, secondMissing.iso]);
  });

  it("says how many of the missing bars it lists when there are more", async () => {
    const many: ResearchCoverage = {
      ...incomplete,
      expected_bars: 40,
      missing_count: 25,
      missing_first: Array.from({ length: 20 }, (_, k) => T0 + (k + 1) * HOUR_MS),
    };
    await runAndShowStrip(makeClient({ getCoverage: vi.fn().mockResolvedValue(many) }));

    showCoverage();
    const list = await screen.findByTestId("research-result-context-coverage-missing");
    expect(within(list).getByText("First 20 of 25 missing bars")).toBeDefined();
    expect(list.querySelectorAll("li")).toHaveLength(20);
    expect(screen.getByTestId("research-result-context-coverage").getAttribute("title")).toContain("and 5 more");
  });

  it("lists no missing bars for complete coverage", async () => {
    await runAndShowStrip(makeClient());
    showCoverage();
    await waitFor(() => {
      expect(coverageText()).toBe(COMPLETE_LINE);
    });
    expect(screen.queryByTestId("research-result-context-coverage-missing")).toBeNull();
    expect(screen.getByTestId("research-result-context-coverage").getAttribute("title")).toBeNull();
  });

  it("says loading and holds the control busy while the read is in flight", async () => {
    const pending = deferred<ResearchCoverage | null>();
    await runAndShowStrip(makeClient({ getCoverage: vi.fn().mockReturnValue(pending.promise) }));

    showCoverage();
    await waitFor(() => {
      expect(coverageText()).toBe("loading");
    });
    const control = screen.getByTestId("research-result-context-coverage-load") as HTMLButtonElement;
    expect(control.disabled).toBe(true);
    expect(control.getAttribute("aria-busy")).toBe("true");
    expect(control.textContent).toBe("Loading data coverage…");

    pending.resolve(complete);
    await waitFor(() => {
      expect(coverageText()).toBe(COMPLETE_LINE);
    });
  });

  it("says unavailable for a job without coverage and never invents one", async () => {
    await runAndShowStrip(makeClient({ getCoverage: vi.fn().mockResolvedValue(null) }));

    showCoverage();
    await waitFor(() => {
      expect(coverageText()).toBe("unavailable");
    });
  });

  it("reports a failed read and offers a retry without hiding the result", async () => {
    const getCoverage = vi
      .fn()
      .mockRejectedValueOnce(new Error("request failed: 503"))
      .mockResolvedValueOnce(complete);
    await runAndShowStrip(makeClient({ getCoverage }));

    showCoverage();
    const alert = await screen.findByTestId("research-result-context-coverage-error");
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toContain("request failed: 503");
    expect(coverageText()).toBe("read failed");
    expect(screen.getByTestId("research-result")).toBeDefined();

    showCoverage();
    await waitFor(() => {
      expect(coverageText()).toBe(COMPLETE_LINE);
    });
    expect(screen.queryByTestId("research-result-context-coverage-error")).toBeNull();
    expect(getCoverage).toHaveBeenCalledTimes(2);
  });

  it("says unavailable and offers no control when the client cannot read coverage", async () => {
    const client = makeClient();
    delete client.getCoverage;
    await runAndShowStrip(client);

    expect(coverageText()).toBe("unavailable");
    expect(screen.queryByTestId("research-result-context-coverage-load")).toBeNull();
  });

  it("reads the coverage of a job reopened from Jobs", async () => {
    const client = makeClient();
    render(<ResearchView client={client} openedJob={{ id: "saved-job" }} />);
    await screen.findByTestId("research-result-context");

    showCoverage();
    await waitFor(() => {
      expect(coverageText()).toBe(COMPLETE_LINE);
    });
    expect(client.getCoverage).toHaveBeenCalledWith("saved-job");
  });

  it("drops a replaced result's coverage and never lands a late answer on the next result", async () => {
    const first = deferred<ResearchCoverage | null>();
    let submits = 0;
    const client = makeClient({
      submitRun: vi.fn().mockImplementation(async () => {
        submits += 1;
        return { id: `job-${submits}`, state: "running" };
      }),
      getJob: vi.fn().mockImplementation(async (id: string) => ({ id, state: "succeeded" })),
      getCoverage: vi
        .fn()
        .mockImplementation((id: string) => (id === "job-1" ? first.promise : Promise.resolve(incomplete))),
    });
    render(<ResearchView client={client} />);
    fillForm();
    fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
    await screen.findByTestId("research-result");
    showCoverage();
    await waitFor(() => {
      expect(coverageText()).toBe("loading");
    });

    fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
    await waitFor(() => {
      expect(screen.getByTestId("research-result-context-job").textContent).toBe("job-2");
    });
    expect(coverageText()).toBe("not loaded");

    // The first job's late answer never lands on the second job's result.
    first.resolve(complete);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(coverageText()).toBe("not loaded");

    showCoverage();
    await waitFor(() => {
      expect(coverageText()).toContain("Incomplete: 8 of 10 expected bars");
    });
    expect(client.getCoverage).toHaveBeenLastCalledWith("job-2");
  });

  it("leaves the run identity control and its read alone", async () => {
    const getRun = vi.fn().mockResolvedValue({ run_id: "3f".repeat(32), variants_tried: 1 });
    const client = makeClient({ getRun });
    await runAndShowStrip(client);

    showCoverage();
    await waitFor(() => {
      expect(coverageText()).toBe(COMPLETE_LINE);
    });
    expect(getRun).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Show run identity" })).toBeDefined();
  });
});

describe("research coverage line copy", () => {
  it("counts in plain words and leaves out zero counts and dropped rows a fetch never had", () => {
    expect(researchCoverageLine(complete)).toBe(COMPLETE_LINE);
    expect(
      researchCoverageLine({
        ...complete,
        source_kind: "fetched candles — venue not verified",
        duplicate_count: 1,
        dropped_rows: null,
      }),
    ).toBe("Complete: 24 of 24 expected bars · 1 duplicate timestamp · fetched candles — venue not verified");
    expect(researchCoverageLine({ ...complete, dropped_rows: 3 })).toBe(
      "Complete: 24 of 24 expected bars · 3 rows did not parse · user CSV — venue not verified",
    );
  });

  it("shows scored bars off the timeframe grid", () => {
    // :00, 1:00, 1:01 and 2:00: every slot filled, one bar scored off the grid.
    expect(
      researchCoverageLine({
        ...complete,
        label: "incomplete",
        bar_count: 4,
        expected_bars: 3,
        off_grid_count: 1,
      }),
    ).toBe("Incomplete: 3 of 3 expected bars · 1 bar off the 1h grid · user CSV — venue not verified");
    expect(researchCoverageLine({ ...complete, label: "incomplete", tf: "4h", off_grid_count: 2 })).toContain(
      "2 bars off the 4h grid",
    );
  });
});

describe("research http client coverage read", () => {
  const body = {
    schema_version: "1",
    job_id: "job/1",
    coverage: {
      schema_version: "1",
      label: "incomplete",
      source_kind: "user CSV — venue not verified",
      venue: "kraken",
      pair: "SUIUSD",
      tf: "1h",
      timestamp_semantic: "bar_open",
      data_manifest_sha256: "a".repeat(64),
      window_sha256: "b".repeat(64),
      first_bar_ms: T0,
      last_bar_ms: T0 + 9 * HOUR_MS,
      bar_count: 10,
      expected_bars: 10,
      missing_count: 2,
      missing_first: [T0 + 4 * HOUR_MS, T0 + 7 * HOUR_MS],
      off_grid_count: 0,
      duplicate_count: 2,
      dropped_rows: 1,
    },
  };

  it("reads /api/v1/jobs/{id}/coverage with the session and returns the coverage", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => body,
    } as Response);
    vi.stubGlobal("fetch", fetchMock);

    const coverage = await createHttpClient().getCoverage!("job/1");

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/jobs/job%2F1/coverage");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect(coverage).toEqual({ ...incomplete, source_kind: "user CSV — venue not verified" });
  });

  it("returns null for a 404", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        json: async () => ({ code: "coverage_unavailable" }),
      } as Response),
    );
    expect(await createHttpClient().getCoverage!("job-1")).toBeNull();
  });

  it("refuses a malformed body instead of guessing", () => {
    const coverage = body.coverage;
    expect(readResearchCoverage(body)).not.toBeNull();
    expect(readResearchCoverage({ ...body, coverage: { ...coverage, dropped_rows: null } })?.dropped_rows).toBeNull();
    expect(readResearchCoverage(null)).toBeNull();
    expect(readResearchCoverage({})).toBeNull();
    expect(readResearchCoverage({ coverage: [] })).toBeNull();
    for (const bad of [
      { label: "mostly" },
      { source_kind: "" },
      { bar_count: -1 },
      { expected_bars: 1.5 },
      { missing_count: "2" },
      { missing_count: 0 },
      { missing_first: [T0, "x"] },
      { missing_first: Array.from({ length: 21 }, (_, k) => T0 + k * HOUR_MS) },
      { missing_count: 5, missing_first: [] },
      { missing_count: 1 },
      { duplicate_count: null },
      { dropped_rows: -3 },
      { first_bar_ms: null },
      { off_grid_count: -1 },
      { off_grid_count: undefined },
      { tf: "" },
      { tf: 1 },
      // Bars off the grid never read as complete.
      { label: "complete", missing_count: 0, missing_first: [], off_grid_count: 1 },
    ]) {
      expect(readResearchCoverage({ ...body, coverage: { ...coverage, ...bad } })).toBeNull();
    }
  });
});
