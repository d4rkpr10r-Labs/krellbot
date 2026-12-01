/**
 * A pack's evidence record on the Packs row (M29.12).
 *
 * The record comes from GET /api/v1/packs/{pack_id}/evidence (M29.11). The
 * wire bodies below copy the shape that route serves; every number in them
 * is a backtest or paper fixture, never market performance.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime, plainTimeFromSeconds } from "../../components/format/timeFormat";
import {
  fetchPackEvidence,
  PackEvidenceUnreadableError,
  PackLibraryHttpError,
  readPackEvidence,
  type PackEvidenceRecord,
} from "./client";
import { PackEvidencePanel } from "./PackEvidencePanel";
import { PackLibrary, type PackLibraryClient, type PackRow } from "./PackLibrary";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const PACK_ID = "sma-cross";
const PACK_SHA = "8d4f0f61b3bedda41722440ce92d89fd8cbadbad32fb340dc8e038215f439883";
const IN_RUN = "e96254efc2a7b20c440e081a47d20d4cccb0e3f6b9b8e14dcfad30d00f2fddd4";
const OUT_RUN = "457075d1cb90bae3be44c6b4abe1d2f00cb84664db8c19689a5ab4820f8c4632";
const HOUR_MS = 3_600_000;
// 2026-03-02T00:00:00Z: the backend fixture CSV's first bar.
const T0_MS = 1_772_409_600_000;
const DEV_TO_MS = T0_MS + 11 * HOUR_MS;
const HOLDOUT_FROM_MS = T0_MS + 16 * HOUR_MS;
const HOLDOUT_TO_MS = T0_MS + 23 * HOUR_MS;
const PAPER_FIRST_S = T0_MS / 1000 + 3600;
const PAPER_LAST_S = T0_MS / 1000 + 3 * 3600;

const NOT_INSTALLED = "not verifiable: pack bytes not installed";
const ID_AMBIGUOUS = "not verifiable: another installed pack file names this pack id with other bytes";
const NAME_CASE =
  "not verifiable: another installed pack file's name differs from this one only by letter case";
const NO_OOS_REASON =
  "No recorded confirmation run of these pack bytes has scored a locked holdout, " +
  "so there are no out-of-sample metrics.";
const LIVE_REASON = "This release trades paper only, so there are no live results.";
const REVEAL_WORDS = "Reveal 2 of 2 of this locked holdout, counting reveals by any pack bytes.";

type Wire = Record<string, unknown>;

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

function stubFetch(body: unknown, status = 200) {
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => jsonResponse(body, status));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function coverage(firstMs: number, lastMs: number, bars: number): Wire {
  return {
    schema_version: "1",
    label: "complete",
    source_kind: "user CSV — venue not verified",
    venue: "kraken",
    pair: "SUIUSD",
    tf: "1h",
    timestamp_semantic: "bar_open",
    data_manifest_sha256: "54340f4ca18524d92f6f44c7795cae4bf3009d7e809e3a27f34f4bb0fd7a83ce",
    window_sha256: "84011307a3e2e8711c0fdd2cc7b392357707fb3221bddd8ef34a9f248bb72dac",
    first_bar_ms: firstMs,
    last_bar_ms: lastMs,
    bar_count: bars,
    expected_bars: bars,
    missing_count: 0,
    missing_first: [],
    off_grid_count: 0,
    duplicate_count: 0,
    dropped_rows: 0,
  };
}

const HISTORICAL_COSTS: Wire = {
  fee_model: "taker, per side",
  fee_bps: 10,
  slippage_bps: 20,
  slippage_mult: 1.0,
};

function block(totalReturn: number, drawdown: number, exposure: number, sharpe: string): Wire {
  return {
    metrics: {
      total_return_pct: totalReturn,
      cagr_pct: null,
      max_drawdown_pct: drawdown,
      return_to_dd: null,
      per_year: { "2026": totalReturn },
      trade_count: 1,
      exposure_pct: exposure,
      buy_and_hold: { total_return_pct: 3.8205620775942943, trade_count: 0 },
    },
    risk: {
      return_count: 7,
      bars_per_year: "8766",
      volatility_pct: "142.1990878084244311924887433",
      sharpe,
      sortino: "-2.736114908168133089619537323",
      longest_drawdown: { bars: 2, start_ts_ms: T0_MS, end_ts_ms: T0_MS + HOUR_MS, recovered: false },
      trade_count: 1,
      wins: 0,
      losses: 1,
      win_rate_pct: "0",
      profit_factor: "0",
      expectancy: "-26.9059171782483492",
    },
  };
}

function inSampleRun(): Wire {
  return {
    kind: "historical",
    basis: "simulated",
    run_id: IN_RUN,
    pack_sha256: PACK_SHA,
    receipt_canonical_sha256: "0d104c439ea4e09ceaccf9c59e09ed7ad1275a0a4afab81a420886b9b0e6ea2f",
    engine_version: "0.9.7",
    data_manifest_sha256: "54340f4ca18524d92f6f44c7795cae4bf3009d7e809e3a27f34f4bb0fd7a83ce",
    market: { venue: "kraken", pair: "SUIUSD", tf: "1h" },
    window: {
      from_ms: T0_MS,
      to_ms: DEV_TO_MS,
      holdout_from_ms: HOLDOUT_FROM_MS,
      holdout_to_ms: HOLDOUT_TO_MS,
      scored_from_ms: T0_MS,
      scored_to_ms: DEV_TO_MS,
    },
    costs: { ...HISTORICAL_COSTS },
    coverage: coverage(T0_MS, DEV_TO_MS, 12),
    sample: "in_sample",
    in_sample: block(-65.02360417121267, 70.29311603728203, 50.0, "-32.94499280551755526438522093"),
    out_of_sample: null,
  };
}

function outOfSampleRun(): Wire {
  return {
    kind: "historical",
    basis: "simulated",
    run_id: OUT_RUN,
    pack_sha256: PACK_SHA,
    receipt_canonical_sha256: "3bf286e0111ffe489fe6a2c6313002f2a19bda3044d9ff8fb18d7fe27dc80c0f",
    engine_version: "0.9.7",
    data_manifest_sha256: "54340f4ca18524d92f6f44c7795cae4bf3009d7e809e3a27f34f4bb0fd7a83ce",
    market: { venue: "kraken", pair: "SUIUSD", tf: "1h" },
    window: {
      from_ms: HOLDOUT_FROM_MS,
      to_ms: HOLDOUT_TO_MS,
      holdout_from_ms: null,
      holdout_to_ms: null,
      scored_from_ms: HOLDOUT_FROM_MS,
      scored_to_ms: HOLDOUT_TO_MS,
    },
    costs: { ...HISTORICAL_COSTS },
    coverage: coverage(HOLDOUT_FROM_MS, HOLDOUT_TO_MS, 8),
    sample: "out_of_sample",
    in_sample: null,
    out_of_sample: {
      ...block(-0.2690591717824835, 2.8644353697641263, 25.0, "-1.763390708202026672283025081"),
      holdout_reveal: {
        tf: "1h",
        holdout_from_ms: HOLDOUT_FROM_MS,
        holdout_to_ms: HOLDOUT_TO_MS,
        reveal_number: 2,
        holdout_reveals_total: 2,
        words: REVEAL_WORDS,
      },
    },
  };
}

const METHODOLOGY: Wire = {
  historical:
    "Each run replays these pack bytes over a recorded dataset window with the fees and slippage it names.",
  forward_paper: "Paper fills join this pack only through its paper journal ticks. Paper fills are simulated.",
  live: "Live results stay apart from historical and paper results. This record holds none.",
};

const KNOWN_FAILURE_MODES = [
  "Simulated fills assume each bar's prices could be traded. Real fills can be worse.",
  "The more variants tried on the same data, the more likely the best result is luck. See the trial count.",
];

function historical(overrides: Wire = {}): Wire {
  const runs = (overrides.runs as Wire[] | undefined) ?? [inSampleRun(), outOfSampleRun()];
  const oos = runs.some((run) => run.sample === "out_of_sample");
  return {
    kind: "historical",
    basis: "simulated",
    label: "Simulated backtests of these pack bytes. Not market performance.",
    runs,
    combined: { kind: "historical", run_count: runs.length },
    out_of_sample: oos ? "available" : "unavailable",
    out_of_sample_reason: oos ? null : NO_OOS_REASON,
    refused: [],
    trials: { runs_recorded: 3, distinct_pack_sha256: 1 },
    ...overrides,
  };
}

function forwardPaper(joined: boolean): Wire {
  return {
    kind: "forward_paper",
    basis: "paper",
    label: "Simulated paper fills on this machine. Not live trading and not market performance.",
    binding: {
      by: "pack_id",
      pack_bytes_verified: false,
      note:
        "Paper journal ticks name the pack id, not the pack bytes, " +
        "so these paper results are not checked against pack_sha256.",
    },
    summary: joined
      ? {
          runs: [
            {
              kind: "forward_paper",
              venue: "kraken",
              pair: "SUIUSD",
              tick_count: 2,
              first_tick_ts: PAPER_FIRST_S,
              last_tick_ts: PAPER_LAST_S,
              joined_fill_count: 2,
              entry_fill_count: 1,
              stop_fill_count: 1,
              costs: { fee_model: "taker, per side", fee_bps: 40, slippage_bps: 5 },
            },
          ],
          combined: { kind: "forward_paper", run_count: 1, tick_count: 2 },
        }
      : "unavailable",
    reason: joined ? null : "No paper run of this pack is in the journal.",
  };
}

const LIVE: Wire = { kind: "live", results: [], reason: LIVE_REASON };

function boundRecord(overrides: Wire = {}): Wire {
  return {
    schema_version: "1",
    pack_id: PACK_ID,
    pack_sha256: PACK_SHA,
    verification: "bound",
    published: {
      pack_sha256: PACK_SHA,
      pack_sha256_status: "matches",
      code: null,
      evidence_sha256: "d".repeat(64),
      evidence_sha256_status: "published, not checked",
    },
    results: { historical: historical(), forward_paper: forwardPaper(true), live: LIVE },
    methodology: METHODOLOGY,
    known_failure_modes: KNOWN_FAILURE_MODES,
    fee_and_slippage: {
      historical: [HISTORICAL_COSTS],
      forward_paper: [{ fee_model: "taker, per side", fee_bps: 40, slippage_bps: 5 }],
    },
    validation: {
      status: "out_of_sample_recorded",
      message:
        "Simulated backtests, including a recorded confirmation run that scored only a locked holdout. " +
        "Every reveal of a holdout, by any pack bytes, is counted: the more often it has been revealed, " +
        "the less out-of-sample it is.",
    },
    evidence_sha256: "69c385cdc2734f8288570991ca01b2e997b1bdef898a0549603ea822797a3a15",
    ...overrides,
  };
}

function emptyRecord(): Wire {
  return boundRecord({
    published: null,
    results: {
      historical: historical({ runs: [], trials: { runs_recorded: 0, distinct_pack_sha256: 0 } }),
      forward_paper: forwardPaper(false),
      live: LIVE,
    },
    fee_and_slippage: { historical: [], forward_paper: [] },
    validation: {
      status: "no_results",
      message: "No research run of these pack bytes is recorded, so nothing is validated.",
    },
  });
}

function unverifiableRecord(reason: string, published: Wire | null = null): Wire {
  return {
    schema_version: "1",
    pack_id: "free-dual-ma",
    pack_sha256: null,
    verification: reason,
    published,
    results: null,
    methodology: METHODOLOGY,
    known_failure_modes: KNOWN_FAILURE_MODES,
    fee_and_slippage: { historical: [], forward_paper: [] },
    validation: { status: "not_verifiable", message: reason },
    evidence_sha256: "842a357c0ebdd2cf118d2e563e1631e9fe3fc9cf7b876cae69de4fbb74de6be8",
  };
}

/** Render the panel over the real evidence read, with ``body`` as the route's answer. */
async function showEvidence(body: unknown, status = 200, packId = PACK_ID) {
  const fetchMock = stubFetch(body, status);
  render(<PackEvidencePanel packId={packId} loadEvidence={fetchPackEvidence} />);
  const panel = screen.getByTestId(`pack-evidence-panel-${packId}`);
  fireEvent.click(within(panel).getByRole("button", { name: "Show evidence" }));
  await waitFor(() => {
    expect(within(panel).queryByTestId("pack-evidence-loading")).toBeNull();
  });
  return { panel, fetchMock };
}

/** No placeholder text anywhere: never NaN, undefined, null or an empty value cell. */
function expectNoPlaceholders(panel: HTMLElement): void {
  const text = panel.textContent ?? "";
  expect(text).not.toMatch(/NaN|undefined|null|Infinity/);
  for (const value of panel.querySelectorAll("dd")) {
    expect((value.textContent ?? "").trim()).not.toBe("");
  }
}

describe("PackEvidencePanel: a bound record", () => {
  it("reads nothing until asked, then reads this pack's evidence route once", async () => {
    const fetchMock = stubFetch(boundRecord());
    render(<PackEvidencePanel packId={PACK_ID} loadEvidence={fetchPackEvidence} />);
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
    await screen.findByTestId("pack-evidence-historical");
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/v1/packs/${PACK_ID}/evidence`);
  });

  it("labels each result by kind: historical, forward paper and live", async () => {
    const { panel } = await showEvidence(boundRecord());

    expect(within(panel).getByTestId("pack-evidence-historical").querySelector("h3")?.textContent).toBe(
      "Historical",
    );
    expect(within(panel).getByTestId("pack-evidence-forward-paper").querySelector("h3")?.textContent).toBe(
      "Forward paper",
    );
    expect(within(panel).getByTestId("pack-evidence-live").querySelector("h3")?.textContent).toBe("Live");
    const runs = within(panel).getAllByTestId("pack-evidence-run");
    expect(runs).toHaveLength(2);
    for (const run of runs) {
      expect(within(run).getByTestId("pack-evidence-run-kind").textContent).toMatch(
        /^Historical · Simulated · (In-sample|Out-of-sample)$/,
      );
    }
    const [paperRun] = within(panel).getAllByTestId("pack-evidence-paper-run");
    expect(within(paperRun).getByTestId("pack-evidence-run-kind").textContent).toBe(
      "Forward paper · Simulated fills",
    );
  });

  it("files in-sample and out-of-sample runs apart, as the record says", async () => {
    const { panel } = await showEvidence(boundRecord());

    const inSample = within(panel).getByTestId("pack-evidence-in-sample");
    const outOfSample = within(panel).getByTestId("pack-evidence-out-of-sample");
    expect(inSample.querySelector("h4")?.textContent).toBe("In-sample (1)");
    expect(outOfSample.querySelector("h4")?.textContent).toBe("Out-of-sample (1)");

    const [inRun] = within(inSample).getAllByTestId("pack-evidence-run");
    expect(inRun.getAttribute("data-sample")).toBe("in_sample");
    expect(within(inRun).getByTestId("pack-evidence-run-return").textContent).toBe("-65.02%");
    expect(within(inRun).queryByTestId("pack-evidence-run-holdout")).toBeNull();

    const [outRun] = within(outOfSample).getAllByTestId("pack-evidence-run");
    expect(outRun.getAttribute("data-sample")).toBe("out_of_sample");
    expect(within(outRun).getByTestId("pack-evidence-run-return").textContent).toBe("-0.27%");
    expect(within(outRun).getByTestId("pack-evidence-run-holdout").textContent).toContain(REVEAL_WORDS);
    // The exact metric stays reachable; only the screen rounds.
    expect(within(outRun).getByTestId("pack-evidence-run-return").getAttribute("title")).toBe(
      "-0.2690591717824835",
    );
  });

  it("labels every historical number simulated and never as market performance", async () => {
    const { panel } = await showEvidence(boundRecord());

    const historicalSection = within(panel).getByTestId("pack-evidence-historical");
    expect(within(historicalSection).getByTestId("pack-evidence-kind-label").textContent).toBe(
      "Simulated backtests of these pack bytes. Not market performance.",
    );
    for (const run of within(historicalSection).getAllByTestId("pack-evidence-run")) {
      const terms = [...run.querySelectorAll("[data-metric] dt")].map((term) => term.textContent);
      expect(terms).toEqual([
        "Simulated return",
        "Simulated max drawdown",
        "Simulated trades",
        "Simulated exposure",
        "Simulated Sharpe",
        "Simulated win rate",
      ]);
    }
    expect(panel.textContent).not.toMatch(/market return|profit of|you would have/i);
  });

  it("shows each run's coverage and fee and slippage assumptions", async () => {
    const { panel } = await showEvidence(boundRecord());

    const [inRun, outRun] = within(panel).getAllByTestId("pack-evidence-run");
    expect(within(inRun).getByTestId("pack-evidence-run-coverage").textContent).toBe(
      "Complete: 12 of 12 expected bars · user CSV — venue not verified",
    );
    expect(within(outRun).getByTestId("pack-evidence-run-coverage").textContent).toBe(
      "Complete: 8 of 8 expected bars · user CSV — venue not verified",
    );
    expect(within(inRun).getByTestId("pack-evidence-run-costs").textContent).toBe(
      "Fee 10 bps, taker, per side · Slippage 20 bps, multiplier 1",
    );
    expect(within(inRun).getByTestId("pack-evidence-run-market").textContent).toBe("kraken · SUIUSD · 1h");

    const [paperRun] = within(panel).getAllByTestId("pack-evidence-paper-run");
    expect(within(paperRun).getByTestId("pack-evidence-run-costs").textContent).toBe(
      "Fee 40 bps, taker, per side · Slippage 5 bps",
    );
  });

  it("shows the trial count from the record", async () => {
    const { panel } = await showEvidence(boundRecord());
    expect(within(panel).getByTestId("pack-evidence-trials").textContent).toBe(
      "Trials: 3 runs recorded, 1 pack variant tried",
    );
  });

  it("counts trials in plain words for one run and for many variants", async () => {
    const record = boundRecord();
    (record.results as Wire).historical = historical({ trials: { runs_recorded: 1, distinct_pack_sha256: 4 } });
    const { panel } = await showEvidence(record);
    expect(within(panel).getByTestId("pack-evidence-trials").textContent).toBe(
      "Trials: 1 run recorded, 4 pack variants tried",
    );
  });

  it("shows scored windows and paper ticks in local time, keeping the exact stamp", async () => {
    const { panel } = await showEvidence(boundRecord());

    const [inRun] = within(panel).getAllByTestId("pack-evidence-run");
    const times = within(inRun).getByTestId("pack-evidence-run-window").querySelectorAll("time");
    expect([...times].map((time) => time.textContent)).toEqual([plainTime(T0_MS).text, plainTime(DEV_TO_MS).text]);
    expect(times[0].getAttribute("dateTime")).toBe("2026-03-02T00:00:00.000Z");

    const [paperRun] = within(panel).getAllByTestId("pack-evidence-paper-run");
    const ticks = within(paperRun).getByTestId("pack-evidence-paper-ticks");
    expect(ticks.textContent).toBe(
      `2 paper ticks, ${plainTimeFromSeconds(PAPER_FIRST_S).text} to ${plainTimeFromSeconds(PAPER_LAST_S).text}`,
    );
    expect(within(paperRun).getByTestId("pack-evidence-paper-fills").textContent).toBe(
      "2 fills joined: 1 entry, 1 stop",
    );
  });

  it("shows the validation status in plain words", async () => {
    const { panel } = await showEvidence(boundRecord());
    const validation = within(panel).getByTestId("pack-evidence-validation");
    expect(within(validation).getByTestId("pack-evidence-validation-status").textContent).toBe(
      "Out-of-sample run recorded",
    );
    expect(validation.textContent).toContain("Every reveal of a holdout, by any pack bytes, is counted");
  });

  it("reads in-sample only, with the record's reason, when no confirmation run is recorded", async () => {
    const record = boundRecord({
      validation: {
        status: "in_sample_only",
        message:
          "Simulated in-sample backtests only. No recorded confirmation run of these pack bytes has scored a locked holdout.",
      },
    });
    (record.results as Wire).historical = historical({ runs: [inSampleRun()] });
    const { panel } = await showEvidence(record);

    expect(within(panel).getByTestId("pack-evidence-validation-status").textContent).toBe("In-sample only");
    const outOfSample = within(panel).getByTestId("pack-evidence-out-of-sample");
    expect(outOfSample.querySelector("h4")?.textContent).toBe("Out-of-sample (0)");
    expect(within(outOfSample).getByTestId("pack-evidence-out-of-sample-reason").textContent).toBe(NO_OOS_REASON);
    expect(within(outOfSample).queryAllByTestId("pack-evidence-run")).toHaveLength(0);
  });

  it("shows the published evidence digest as published, not checked", async () => {
    const { panel } = await showEvidence(boundRecord());

    const published = within(panel).getByTestId("pack-evidence-published");
    expect(within(published).getByTestId("pack-evidence-published-evidence-status").textContent).toBe(
      "published, not checked",
    );
    expect(within(published).getByTestId("pack-evidence-published-pack-status").textContent).toBe(
      "Matches the installed pack bytes",
    );
    // The publisher's digest is never called checked, verified or matching.
    const evidenceRow = within(published).getByTestId("pack-evidence-published-evidence");
    expect(evidenceRow.textContent).not.toMatch(/verified|matches|checked against/i);
  });

  it("says when the catalogue's pack bytes do not match the installed bytes", async () => {
    const { panel } = await showEvidence(
      boundRecord({
        published: {
          pack_sha256: "c".repeat(64),
          pack_sha256_status: "refused",
          code: "pack_sha256_mismatch",
          evidence_sha256: null,
          evidence_sha256_status: null,
        },
      }),
    );
    const published = within(panel).getByTestId("pack-evidence-published");
    expect(within(published).getByTestId("pack-evidence-published-pack-status").textContent).toBe(
      "Does not match the installed pack bytes",
    );
    expect(within(published).queryByTestId("pack-evidence-published-evidence")).toBeNull();
  });

  it("keeps live empty with the record's reason while the release is paper only", async () => {
    const { panel } = await showEvidence(boundRecord());
    const live = within(panel).getByTestId("pack-evidence-live");
    expect(within(live).getByTestId("pack-evidence-live-reason").textContent).toBe(LIVE_REASON);
    expect(within(live).queryAllByTestId("pack-evidence-run")).toHaveLength(0);
    expect(live.textContent).not.toMatch(/\d/);
  });

  it("lists refused runs with a plain reason, never as results", async () => {
    const record = boundRecord();
    (record.results as Wire).historical = historical({
      runs: [inSampleRun()],
      refused: [
        { run_id: "a".repeat(64), code: "pack_sha256_mismatch" },
        { run_id: null, code: "some_future_code" },
      ],
    });
    const { panel } = await showEvidence(record);

    const refused = within(panel).getAllByTestId("pack-evidence-refused-run");
    expect(refused.map((row) => row.textContent)).toEqual([
      "aaaaaaaaaaaa… This evidence names other pack bytes than the pack on this machine.",
      "Run id not recorded. This run was refused, so it is not shown as a result.",
    ]);
    expect(panel.textContent).not.toContain("some_future_code");
    expect(within(panel).getAllByTestId("pack-evidence-run")).toHaveLength(1);
  });

  it("never shows NaN, a placeholder number or an empty value for missing figures", async () => {
    const run = inSampleRun();
    run.coverage = null;
    run.costs = { fee_model: null, fee_bps: null, slippage_bps: null, slippage_mult: null };
    run.window = { scored_from_ms: null, scored_to_ms: null };
    run.in_sample = {
      metrics: { total_return_pct: null, trade_count: "x", exposure_pct: 12.5 },
      risk: { sharpe: "NaN", win_rate_pct: null },
    };
    const record = boundRecord();
    (record.results as Wire).historical = historical({
      runs: [run],
      trials: { runs_recorded: null, distinct_pack_sha256: null },
    });
    const { panel } = await showEvidence(record);

    const [shown] = within(panel).getAllByTestId("pack-evidence-run");
    expect(within(shown).getByTestId("pack-evidence-run-return").textContent).toBe("unavailable");
    expect(within(shown).getByTestId("pack-evidence-run-trades").textContent).toBe("unavailable");
    expect(within(shown).getByTestId("pack-evidence-run-sharpe").textContent).toBe("unavailable");
    expect(within(shown).getByTestId("pack-evidence-run-exposure").textContent).toBe("12.50%");
    expect(within(shown).getByTestId("pack-evidence-run-coverage").textContent).toBe("unavailable");
    expect(within(shown).getByTestId("pack-evidence-run-costs").textContent).toBe(
      "Fee unavailable · Slippage unavailable",
    );
    expect(within(shown).getByTestId("pack-evidence-run-window").textContent).toBe("unavailable");
    expect(within(panel).getByTestId("pack-evidence-trials").textContent).toBe("Trials: unavailable");
    expectNoPlaceholders(panel);
  });
});

describe("PackEvidencePanel: empty and unverifiable records", () => {
  it('reads exactly "No evidence published" when the record holds no result', async () => {
    const { panel } = await showEvidence(emptyRecord());

    expect(within(panel).getByTestId("pack-evidence-empty").textContent).toBe("No evidence published");
    expect(within(panel).queryByTestId("pack-evidence-historical")).toBeNull();
    expect(within(panel).queryByTestId("pack-evidence-trials")).toBeNull();
    // Never a placeholder number for missing results.
    expect(panel.textContent).not.toMatch(/\d+(\.\d+)?%|\b0 runs\b/);
    expectNoPlaceholders(panel);
  });

  it("still shows the trial count when runs were recorded but none is a result", async () => {
    const record = emptyRecord();
    (record.results as Wire).historical = historical({
      runs: [],
      trials: { runs_recorded: 2, distinct_pack_sha256: 1 },
    });
    const { panel } = await showEvidence(record);

    expect(within(panel).getByTestId("pack-evidence-empty").textContent).toBe("No evidence published");
    expect(within(panel).getByTestId("pack-evidence-trials").textContent).toBe(
      "Trials: 2 runs recorded, 1 pack variant tried",
    );
  });

  it("reads that pack bytes are not installed for a catalogue pack without bytes", async () => {
    const { panel } = await showEvidence(
      unverifiableRecord(NOT_INSTALLED, {
        pack_sha256: "a".repeat(64),
        pack_sha256_status: NOT_INSTALLED,
        code: null,
        evidence_sha256: "b".repeat(64),
        evidence_sha256_status: "published, not checked",
      }),
      200,
      "free-dual-ma",
    );

    expect(within(panel).getByTestId("pack-evidence-unverifiable").textContent).toBe(
      "Pack bytes not installed; evidence cannot be verified",
    );
    expect(within(panel).queryByTestId("pack-evidence-empty")).toBeNull();
    expect(within(panel).queryByTestId("pack-evidence-historical")).toBeNull();
    const published = within(panel).getByTestId("pack-evidence-published");
    expect(within(published).getByTestId("pack-evidence-published-pack-status").textContent).toBe(
      "Not checked: pack bytes not installed",
    );
    expect(within(published).getByTestId("pack-evidence-published-evidence-status").textContent).toBe(
      "published, not checked",
    );
    expect(panel.textContent).not.toMatch(/\d+(\.\d+)?%/);
    expectNoPlaceholders(panel);
  });

  it.each([
    [ID_AMBIGUOUS, "Evidence cannot be verified: another installed pack file names this pack id with other bytes."],
    [
      NAME_CASE,
      "Evidence cannot be verified: another installed pack file's name differs from this one only by letter case.",
    ],
    [
      "not verifiable: the installed pack file's id does not match its file name",
      "Evidence cannot be verified: the installed pack file's id does not match its file name.",
    ],
  ])("shows the plain reason when %s", async (reason, shown) => {
    const { panel } = await showEvidence(unverifiableRecord(reason), 200, "free-dual-ma");

    expect(within(panel).getByTestId("pack-evidence-unverifiable").textContent).toBe(shown);
    expect(within(panel).queryByTestId("pack-evidence-published")).toBeNull();
    expect(within(panel).queryByTestId("pack-evidence-empty")).toBeNull();
    expectNoPlaceholders(panel);
  });
});

describe("PackEvidencePanel: a failed read", () => {
  it.each([
    [
      400,
      { schema_version: "1", code: "invalid_pack_id", message: "A pack id is letters, digits, dots, dashes and underscores." },
      "Krellbot can't read evidence for this pack id.",
    ],
    [404, { schema_version: "1", code: "pack_not_found", message: "pack not found" }, "This pack isn't on this machine any more. Refresh the pack library."],
    [
      500,
      { schema_version: "1", code: "evidence_unavailable", message: "Krellbot could not read this pack's evidence." },
      "Krellbot could not read this pack's evidence. Try again.",
    ],
    [503, { detail: "Traceback (most recent call last): boom" }, "Evidence is unavailable right now. Try again."],
  ])("a %i reads a plain message, never the body or a status code", async (status, body, shown) => {
    const { panel } = await showEvidence(body, status);

    const error = within(panel).getByTestId("pack-evidence-error");
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toBe(shown);
    const text = panel.textContent ?? "";
    expect(text).not.toMatch(/[{}]|HTTP|\b\d{3}\b|Traceback|invalid_pack_id|pack_not_found|evidence_unavailable/);
    expect(within(panel).queryByTestId("pack-evidence-historical")).toBeNull();
  });

  it("a network failure reads as unavailable, never its exception text", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch http://127.0.0.1:8787/secret-path");
      }),
    );
    render(<PackEvidencePanel packId={PACK_ID} loadEvidence={fetchPackEvidence} />);
    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));

    const error = await screen.findByTestId("pack-evidence-error");
    expect(error.textContent).toBe("Evidence is unavailable right now. Try again.");
    expect(screen.getByTestId(`pack-evidence-panel-${PACK_ID}`).textContent).not.toMatch(/Failed|secret|127\.0/);
  });

  it("a body that is not an evidence record reads as unavailable, never raw JSON", async () => {
    const { panel } = await showEvidence({ surprise: { nested: [1, 2, 3] } });
    expect(within(panel).getByTestId("pack-evidence-error").textContent).toBe(
      "Evidence is unavailable right now. Try again.",
    );
    expect(panel.textContent).not.toMatch(/[{}[\]]|surprise/);
  });

  it("Try again reads the route again and shows the record", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ code: "evidence_unavailable" }, 500))
      .mockResolvedValueOnce(jsonResponse(boundRecord()));
    vi.stubGlobal("fetch", fetchMock);
    render(<PackEvidencePanel packId={PACK_ID} loadEvidence={fetchPackEvidence} />);
    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
    await screen.findByTestId("pack-evidence-error");

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByTestId("pack-evidence-historical");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("pack-evidence-error")).toBeNull();
  });
});

describe("packs client: fetchPackEvidence", () => {
  it("GETs the evidence route with the pack id encoded, credentials and the CSRF header", async () => {
    const fetchMock = stubFetch(boundRecord());
    await fetchPackEvidence("odd id/..");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/packs/odd%20id%2F../evidence");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect((init.headers as Record<string, string>)["X-Krellbot-CSRF"]).toBe("");
  });

  it.each([400, 404, 500])("throws PackLibraryHttpError carrying the %i status", async (status) => {
    stubFetch({ code: "x", message: "y" }, status);
    const error = await fetchPackEvidence(PACK_ID).catch((err: unknown) => err);
    expect(error).toBeInstanceOf(PackLibraryHttpError);
    expect((error as PackLibraryHttpError).status).toBe(status);
  });

  it("types a bound record: kinds apart, samples as filed, published claim as sent", async () => {
    stubFetch(boundRecord());
    const record = await fetchPackEvidence(PACK_ID);
    expect(record.verification).toBe("bound");
    expect(record.pack_sha256).toBe(PACK_SHA);
    expect(record.results?.historical.runs.map((run) => run.sample)).toEqual(["in_sample", "out_of_sample"]);
    expect(record.results?.historical.trials).toEqual({ runs_recorded: 3, distinct_pack_sha256: 1 });
    expect(record.results?.historical.runs[1].out_of_sample?.holdout_reveal?.words).toBe(REVEAL_WORDS);
    expect(record.results?.forward_paper.runs?.[0].costs).toEqual({
      fee_model: "taker, per side",
      fee_bps: 40,
      slippage_bps: 5,
      slippage_mult: null,
    });
    expect(record.results?.live).toEqual({ result_count: 0, reason: LIVE_REASON });
    expect(record.published?.evidence_sha256_status).toBe("published, not checked");
  });
});

function fullRow(): PackRow {
  return {
    bucket: "download_pending",
    pack_id: "alpha-pack",
    version: "2.3.1",
    permissions: ["read:keys", "write:notes"],
    rollback_ref: { pack_id: "alpha-pack", prior_revision_id: "rev-009" },
  };
}

function libraryClient(
  getPackEvidence?: typeof fetchPackEvidence,
): PackLibraryClient & { getPackEvidence?: typeof fetchPackEvidence } {
  return {
    listInstalled: vi.fn(async () => [fullRow()]),
    redeemActivation: vi.fn(async () => ({
      schema_version: "1",
      status: "dead" as const,
      message: "license not accepted",
      catalog_downloaded: false,
    })),
    ...(getPackEvidence ? { getPackEvidence } : {}),
  };
}

describe("PackLibrary: evidence on a Packs row", () => {
  it("opens a row's evidence from an Advanced disclosure and keeps the row's aria-label", async () => {
    stubFetch(unverifiableRecord(NOT_INSTALLED));
    const getPackEvidence = vi.fn(fetchPackEvidence);
    render(<PackLibrary client={libraryClient(getPackEvidence)} />);
    await screen.findByTestId("pack-library-list");

    const row = screen.getByTestId("pack-library-row-alpha-pack");
    expect(row.getAttribute("aria-label")).toBe(
      "Pack alpha-pack, bucket Not downloaded, version 2.3.1, " +
        "permissions read:keys, write:notes, prior revision rev-009",
    );
    expect(row.className).toBe("kbot-pack-library__row");

    const disclosure = within(row).getByTestId("pack-evidence-disclosure-alpha-pack");
    const toggle = within(row).getByTestId("pack-evidence-disclosure-alpha-pack-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(within(toggle).getByText("Advanced").className).toContain("kbot-disclosure__badge--advanced");
    expect(within(toggle).getByText("Evidence for alpha-pack")).toBeDefined();
    expect(within(disclosure).getByTestId("pack-evidence-disclosure-alpha-pack-body").hidden).toBe(true);
    // Collapsed, nothing is read.
    expect(getPackEvidence).not.toHaveBeenCalled();

    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(getPackEvidence).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByRole("button", { name: "Show evidence" }));
    expect(getPackEvidence).toHaveBeenCalledWith("alpha-pack");
    expect((await within(row).findByTestId("pack-evidence-unverifiable")).textContent).toBe(
      "Pack bytes not installed; evidence cannot be verified",
    );

    // The row's own label and children are unchanged with the panel open.
    expect(row.getAttribute("aria-label")).toBe(
      "Pack alpha-pack, bucket Not downloaded, version 2.3.1, " +
        "permissions read:keys, write:notes, prior revision rev-009",
    );
    expect(screen.getByTestId("pack-library-copy-alpha-pack").getAttribute("aria-label")).toBe(
      "Copy pack_id alpha-pack",
    );
  });

  it("a library client without the evidence read shows no evidence disclosure", async () => {
    render(<PackLibrary client={libraryClient()} />);
    await screen.findByTestId("pack-library-list");
    expect(screen.queryByTestId("pack-evidence-disclosure-alpha-pack")).toBeNull();
  });

  it("says results are for this pack, never for these pack bytes, since paper is tied to the pack id", async () => {
    render(<PackLibrary client={libraryClient(vi.fn(fetchPackEvidence))} />);
    await screen.findByTestId("pack-library-list");
    const toggle = screen.getByTestId("pack-evidence-disclosure-alpha-pack-toggle");
    expect(toggle.textContent).toContain("Simulated results recorded for this pack, not market performance");
    const panel = screen.getByTestId("pack-evidence-panel-alpha-pack");
    expect(panel.querySelector(".kbot-pack-evidence__basis")?.textContent).toBe(
      "Results recorded on this machine for this pack. Backtests and paper fills are simulated, never market performance.",
    );
    expect(`${toggle.textContent} ${panel.textContent}`).not.toContain("these pack bytes");
  });

  it("names each open row's evidence region after its pack", async () => {
    const client = libraryClient(vi.fn(fetchPackEvidence));
    client.listInstalled = vi.fn(async () => [
      fullRow(),
      { bucket: "installed" as const, pack_id: "bravo-pack", version: null, permissions: [], rollback_ref: null },
    ]);
    render(<PackLibrary client={client} />);
    await screen.findByTestId("pack-library-list");
    fireEvent.click(screen.getByTestId("pack-evidence-disclosure-alpha-pack-toggle"));
    fireEvent.click(screen.getByTestId("pack-evidence-disclosure-bravo-pack-toggle"));

    expect(screen.getByRole("region", { name: "Evidence for alpha-pack" })).toBeDefined();
    expect(screen.getByRole("region", { name: "Evidence for bravo-pack" })).toBeDefined();
    expect(screen.queryByRole("region", { name: "Evidence" })).toBeNull();
    // The rows' own labels are unchanged.
    expect(screen.getByTestId("pack-library-row-bravo-pack").getAttribute("aria-label")).toBe(
      "Pack bravo-pack, bucket Installed, version unspecified, permissions none, prior revision —",
    );
  });

  it("Refresh drops a row's loaded evidence and offers Show evidence again", async () => {
    stubFetch(boundRecord());
    const getPackEvidence = vi.fn(fetchPackEvidence);
    const client = libraryClient(getPackEvidence);
    render(<PackLibrary client={client} />);
    await screen.findByTestId("pack-library-list");
    const row = screen.getByTestId("pack-library-row-alpha-pack");
    fireEvent.click(within(row).getByTestId("pack-evidence-disclosure-alpha-pack-toggle"));
    fireEvent.click(within(row).getByRole("button", { name: "Show evidence" }));
    await within(row).findByTestId("pack-evidence-historical");

    fireEvent.click(screen.getByTestId("pack-library-refresh"));
    await waitFor(() => {
      expect(client.listInstalled).toHaveBeenCalledTimes(2);
    });
    // The record read before the refresh is gone; the disclosure stays open with Show evidence.
    expect(within(row).queryByTestId("pack-evidence-historical")).toBeNull();
    expect(within(row).queryByTestId("pack-evidence-validation")).toBeNull();
    expect(
      within(row).getByTestId("pack-evidence-disclosure-alpha-pack-toggle").getAttribute("aria-expanded"),
    ).toBe("true");
    fireEvent.click(within(row).getByRole("button", { name: "Show evidence" }));
    await within(row).findByTestId("pack-evidence-historical");
    expect(getPackEvidence).toHaveBeenCalledTimes(2);
  });

  it("keeps a row's evidence toggle where it was clicked when opening it grows the list", async () => {
    render(<PackLibrary client={libraryClient(vi.fn(fetchPackEvidence))} />);
    await screen.findByTestId("pack-library-list");
    const toggle = screen.getByTestId("pack-evidence-disclosure-alpha-pack-toggle");
    const at = (top: number) =>
      ({ top, bottom: top + 44, left: 0, right: 300, width: 300, height: 44, x: 0, y: top, toJSON: () => ({}) }) as DOMRect;
    // Before the click the toggle sits at 500px; once the list's cap lifts it would sit 3446px lower.
    vi.spyOn(toggle, "getBoundingClientRect").mockReturnValueOnce(at(500)).mockReturnValue(at(3946));
    const scrollBy = vi.spyOn(window, "scrollBy").mockImplementation(() => {});

    fireEvent.click(toggle);

    await waitFor(() => {
      expect(scrollBy).toHaveBeenCalledWith(0, 3446);
    });
  });
});

/** A layout box at `top` (viewport px), for elements jsdom cannot lay out. */
function rectAt(top: number, height = 44): DOMRect {
  return {
    top,
    bottom: top + height,
    left: 0,
    right: 300,
    width: 300,
    height,
    x: 0,
    y: top,
    toJSON: () => ({}),
  } as DOMRect;
}

/** Give jsdom's list a 360px visible box at `top` over `content` px of rows, scrolled by its own scrollTop. */
function makeListScroll(list: HTMLElement, top: number, content: number): { scrollTop: () => number } {
  let scrollTop = 0;
  list.style.overflowY = "auto";
  Object.defineProperty(list, "scrollTop", {
    configurable: true,
    get: () => scrollTop,
    set: (value: number) => {
      scrollTop = value;
    },
  });
  Object.defineProperty(list, "scrollHeight", { configurable: true, value: content });
  Object.defineProperty(list, "clientHeight", { configurable: true, value: 360 });
  vi.spyOn(list, "getBoundingClientRect").mockReturnValue(rectAt(top, 360));
  return { scrollTop: () => scrollTop };
}

/** Let one animation frame (or its timer fallback) pass. */
function nextFrame(): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, 100);
  });
}

describe("PackLibrary: a row's evidence toggle stays where it was clicked", () => {
  it("scrolls the capped list, not the page, when the list itself scrolls", async () => {
    render(<PackLibrary client={libraryClient(vi.fn(fetchPackEvidence))} />);
    await screen.findByTestId("pack-library-list");
    const toggle = screen.getByTestId("pack-evidence-disclosure-alpha-pack-toggle");
    fireEvent.click(toggle); // open; jsdom lays nothing out, so nothing moves
    await nextFrame();

    const list = makeListScroll(screen.getByTestId("pack-library-list"), 300, 5000);
    let closed = false;
    // Clicked at 400px. With the cap back, the toggle sits 2600px lower until the list scrolls.
    vi.spyOn(toggle, "getBoundingClientRect").mockImplementation(() =>
      rectAt(closed ? 3000 - list.scrollTop() : 400),
    );
    const scrollBy = vi.spyOn(window, "scrollBy").mockImplementation(() => {});
    const scrollIntoView = vi.fn();
    toggle.scrollIntoView = scrollIntoView;

    fireEvent.click(toggle); // close
    closed = true;
    await waitFor(() => {
      expect(list.scrollTop()).toBe(2600);
    });
    expect(scrollBy).not.toHaveBeenCalled();
    // Inside the list's visible box (300px to 660px), so it is not scrolled into view as well.
    expect(scrollIntoView).not.toHaveBeenCalled();
  });

  it("scrolls the toggle into view, the least distance, only when the re-capped list would hide it", async () => {
    render(<PackLibrary client={libraryClient(vi.fn(fetchPackEvidence))} />);
    await screen.findByTestId("pack-library-list");
    const toggle = screen.getByTestId("pack-evidence-disclosure-alpha-pack-toggle");
    fireEvent.click(toggle);
    await nextFrame();

    const list = makeListScroll(screen.getByTestId("pack-library-list"), 300, 5000);
    let closed = false;
    // Clicked at 700px: below the re-capped list's visible box (300px to 660px).
    vi.spyOn(toggle, "getBoundingClientRect").mockImplementation(() =>
      rectAt(closed ? 3000 - list.scrollTop() : 700),
    );
    vi.spyOn(window, "scrollBy").mockImplementation(() => {});
    const scrollIntoView = vi.fn();
    toggle.scrollIntoView = scrollIntoView;

    fireEvent.click(toggle);
    closed = true;
    await waitFor(() => {
      expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest" });
    });
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
  });

  it("keeps the row in place only for its own toggle, never for other clicks in the evidence", async () => {
    stubFetch(boundRecord());
    render(<PackLibrary client={libraryClient(vi.fn(fetchPackEvidence))} />);
    await screen.findByTestId("pack-library-list");
    const toggle = screen.getByTestId("pack-evidence-disclosure-alpha-pack-toggle");
    fireEvent.click(toggle);
    await nextFrame();

    const rect = vi.spyOn(toggle, "getBoundingClientRect").mockReturnValueOnce(rectAt(500)).mockReturnValue(rectAt(900));
    const scrollBy = vi.spyOn(window, "scrollBy").mockImplementation(() => {});
    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
    await screen.findByTestId("pack-evidence-historical");
    await nextFrame();

    expect(rect).not.toHaveBeenCalled();
    expect(scrollBy).not.toHaveBeenCalled();
  });

  it("does nothing when the row is gone before the next frame", async () => {
    const { unmount } = render(<PackLibrary client={libraryClient(vi.fn(fetchPackEvidence))} />);
    await screen.findByTestId("pack-library-list");
    const toggle = screen.getByTestId("pack-evidence-disclosure-alpha-pack-toggle");
    // A detached element measures as all zeros.
    vi.spyOn(toggle, "getBoundingClientRect").mockReturnValueOnce(rectAt(500)).mockReturnValue(rectAt(0));
    const scrollBy = vi.spyOn(window, "scrollBy").mockImplementation(() => {});

    fireEvent.click(toggle);
    unmount();
    await nextFrame();

    expect(scrollBy).not.toHaveBeenCalled();
  });
});

/** A promise the test settles by hand. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((onResolve, onReject) => {
    resolve = onResolve;
    reject = onReject;
  });
  return { promise, resolve, reject };
}

describe("PackEvidencePanel: keyboard focus", () => {
  it("moves focus from Show evidence to the loading line, then to the record's first heading", async () => {
    const pending = deferred<PackEvidenceRecord>();
    render(<PackEvidencePanel packId={PACK_ID} loadEvidence={() => pending.promise} />);
    const button = screen.getByRole("button", { name: "Show evidence" });
    button.focus();
    fireEvent.click(button);
    expect(document.activeElement).toBe(screen.getByTestId("pack-evidence-loading"));

    await act(async () => {
      pending.resolve(readPackEvidence(boundRecord()));
    });
    const validation = screen.getByTestId("pack-evidence-validation");
    expect(document.activeElement).toBe(within(validation).getByRole("heading", { name: "Validation" }));
  });

  it.each([
    ["an empty record", () => emptyRecord(), "pack-evidence-empty"],
    ["an unverifiable record", () => unverifiableRecord(NOT_INSTALLED), "pack-evidence-unverifiable"],
  ])("lands focus on the first line of %s", async (_name, body, testId) => {
    const pending = deferred<PackEvidenceRecord>();
    render(<PackEvidencePanel packId={PACK_ID} loadEvidence={() => pending.promise} />);
    const button = screen.getByRole("button", { name: "Show evidence" });
    button.focus();
    fireEvent.click(button);
    await act(async () => {
      pending.resolve(readPackEvidence(body()));
    });
    expect(document.activeElement).toBe(screen.getByTestId(testId));
  });

  it("moves focus to Try again when the read fails, while the error is announced as an alert", async () => {
    const failing = deferred<PackEvidenceRecord>();
    const retried = deferred<PackEvidenceRecord>();
    const loadEvidence = vi.fn().mockReturnValueOnce(failing.promise).mockReturnValueOnce(retried.promise);
    render(<PackEvidencePanel packId={PACK_ID} loadEvidence={loadEvidence} />);
    const button = screen.getByRole("button", { name: "Show evidence" });
    button.focus();
    fireEvent.click(button);
    await act(async () => {
      failing.reject(new PackLibraryHttpError(500, "pack evidence failed: 500"));
    });
    const retry = screen.getByRole("button", { name: "Try again" });
    expect(document.activeElement).toBe(retry);
    // The alert announces the error once; focus never lands on a live region.
    expect(screen.getByTestId("pack-evidence-error").getAttribute("role")).toBe("alert");

    fireEvent.click(retry);
    expect(document.activeElement).toBe(screen.getByTestId("pack-evidence-loading"));
    await act(async () => {
      retried.resolve(readPackEvidence(boundRecord()));
    });
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Validation" }));
  });

  it("moves focus without scrolling the page, so a person who scrolled away stays put", async () => {
    const focus = vi.spyOn(HTMLElement.prototype, "focus");
    const failing = deferred<PackEvidenceRecord>();
    const retried = deferred<PackEvidenceRecord>();
    const loadEvidence = vi.fn().mockReturnValueOnce(failing.promise).mockReturnValueOnce(retried.promise);
    render(<PackEvidencePanel packId={PACK_ID} loadEvidence={loadEvidence} />);
    // Focus left the panel for the page (a click on blank page): the panel may take it, never with a scroll.
    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
    await act(async () => {
      failing.reject(new PackLibraryHttpError(500, "pack evidence failed: 500"));
    });
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await act(async () => {
      retried.resolve(readPackEvidence(boundRecord()));
    });

    // Loading line, Try again, loading line, the Validation heading: every move without a scroll.
    expect(focus.mock.calls).toHaveLength(4);
    for (const args of focus.mock.calls) {
      expect(args[0]).toEqual({ preventScroll: true });
    }
  });

  it("never lands focus on a live region, so nothing is announced twice", async () => {
    const pending = deferred<PackEvidenceRecord>();
    render(<PackEvidencePanel packId={PACK_ID} loadEvidence={() => pending.promise} />);
    const button = screen.getByRole("button", { name: "Show evidence" });
    button.focus();
    fireEvent.click(button);

    const loading = screen.getByTestId("pack-evidence-loading");
    expect(document.activeElement).toBe(loading);
    expect(loading.getAttribute("role")).toBeNull();
    expect(loading.getAttribute("aria-live")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("never pulls focus back once the person has moved on", async () => {
    const pending = deferred<PackEvidenceRecord>();
    render(
      <>
        <PackEvidencePanel packId={PACK_ID} loadEvidence={() => pending.promise} />
        <button type="button">Elsewhere</button>
      </>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
    const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
    elsewhere.focus();
    await act(async () => {
      pending.resolve(readPackEvidence(boundRecord()));
    });
    expect(document.activeElement).toBe(elsewhere);
  });
});

describe("PackEvidencePanel: what each record holds", () => {
  it("lists two runs that share a run id and sample but not a receipt, each once, without a duplicate key", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const second = inSampleRun();
    second.receipt_canonical_sha256 = "f".repeat(64);
    second.in_sample = block(-60.0, 65.0, 50.0, "-30.5");
    const record = boundRecord();
    (record.results as Wire).historical = historical({ runs: [inSampleRun(), second] });
    const { panel } = await showEvidence(record);

    const runs = within(within(panel).getByTestId("pack-evidence-in-sample")).getAllByTestId("pack-evidence-run");
    expect(runs.map((run) => within(run).getByTestId("pack-evidence-run-id").textContent)).toEqual([
      "e96254efc2a7… · receipt 0d104c439ea4… · engine 0.9.7",
      "e96254efc2a7… · receipt ffffffffffff… · engine 0.9.7",
    ]);
    expect(runs.map((run) => within(run).getByTestId("pack-evidence-run-return").textContent)).toEqual([
      "-65.02%",
      "-60.00%",
    ]);
    expect(errors.mock.calls.flat().map(String).join(" ")).not.toMatch(/same key/);
  });

  it("lists a record's refused, failed and cancelled runs in plain words, never as 'No evidence published'", async () => {
    const record = emptyRecord();
    (record.results as Wire).historical = historical({
      runs: [],
      refused: [
        { run_id: "a".repeat(64), code: "cancelled" },
        { run_id: "b".repeat(64), code: "job_failed" },
      ],
      trials: { runs_recorded: 2, distinct_pack_sha256: 1 },
    });
    const { panel } = await showEvidence(record);

    expect(within(panel).queryByTestId("pack-evidence-empty")).toBeNull();
    expect(within(panel).getAllByTestId("pack-evidence-refused-run").map((row) => row.textContent)).toEqual([
      "aaaaaaaaaaaa… This run was cancelled before it finished, so it has no result.",
      "bbbbbbbbbbbb… This run failed, so it has no result.",
    ]);
    expect(panel.textContent).not.toContain("This run was refused");
    expect(within(panel).queryAllByTestId("pack-evidence-run")).toHaveLength(0);
  });

  it("labels and files a run by its sample field, never by which block is filled", async () => {
    const run = inSampleRun();
    // The record says out-of-sample while only the in-sample block is filled.
    run.sample = "out_of_sample";
    const record = boundRecord();
    (record.results as Wire).historical = historical({ runs: [run] });
    const { panel } = await showEvidence(record);

    expect(within(within(panel).getByTestId("pack-evidence-in-sample")).queryAllByTestId("pack-evidence-run")).toHaveLength(0);
    const [shown] = within(within(panel).getByTestId("pack-evidence-out-of-sample")).getAllByTestId("pack-evidence-run");
    expect(within(shown).getByTestId("pack-evidence-run-kind").textContent).toBe(
      "Historical · Simulated · Out-of-sample",
    );
    // The in-sample block's figures are never shown under an out-of-sample label.
    expect(within(shown).getByTestId("pack-evidence-run-return").textContent).toBe("unavailable");
  });

  it("never shows money, profit or a return in the forward-paper results", async () => {
    const { panel } = await showEvidence(boundRecord());
    const paper = within(panel).getByTestId("pack-evidence-forward-paper");
    expect(within(paper).getAllByTestId("pack-evidence-paper-run")).toHaveLength(1);
    expect(paper.textContent).not.toMatch(/P&L|\b(PnL|profits?|loss(es)?|returns?|gains?|equity|USD)\b|\$|%/i);
  });

  it("keeps recorded live results apart, with no count", async () => {
    const record = boundRecord();
    (record.results as Wire).live = {
      kind: "live",
      results: [{ kind: "live" }, { kind: "live" }, { kind: "live" }],
      reason: null,
    };
    const { panel } = await showEvidence(record);

    const live = within(panel).getByTestId("pack-evidence-live");
    expect(within(live).getByTestId("pack-evidence-live-reason").textContent).toBe(
      "Live results are kept apart and are not shown here.",
    );
    expect(live.textContent).not.toMatch(/\d/);
  });

  it.each([401, 403])("a %i asks to check the local session, in the app's own words", async (status) => {
    const { panel } = await showEvidence({ detail: "forbidden" }, status);
    expect(within(panel).getByTestId("pack-evidence-error").textContent).toBe(
      "Unable to read this pack's evidence. Check the local session and try again.",
    );
    expect(panel.textContent).not.toMatch(/\b40[13]\b|forbidden/);
  });
});

describe("PackEvidencePanel: refused records and late answers", () => {
  it("refuses a record that files a run of another kind under historical", async () => {
    const run = inSampleRun();
    run.kind = "forward_paper";
    const record = boundRecord();
    (record.results as Wire).historical = historical({ runs: [run] });
    stubFetch(record);
    await expect(fetchPackEvidence(PACK_ID)).rejects.toBeInstanceOf(PackEvidenceUnreadableError);

    const { panel } = await showEvidence(record);
    expect(within(panel).getByTestId("pack-evidence-error").textContent).toBe(
      "Evidence is unavailable right now. Try again.",
    );
    expect(within(panel).queryByTestId("pack-evidence-historical")).toBeNull();
  });

  it.each([
    ["a null receipt digest", null],
    ["no receipt digest", undefined],
  ])("refuses a record listing a run with %s, as the engine never lists one", async (_name, receipt) => {
    const run = inSampleRun();
    if (receipt === undefined) {
      delete run.receipt_canonical_sha256;
    } else {
      run.receipt_canonical_sha256 = receipt;
    }
    const record = boundRecord();
    (record.results as Wire).historical = historical({ runs: [run] });
    stubFetch(record);
    await expect(fetchPackEvidence(PACK_ID)).rejects.toBeInstanceOf(PackEvidenceUnreadableError);

    const { panel } = await showEvidence(record);
    expect(within(panel).getByTestId("pack-evidence-error").textContent).toBe(
      "Evidence is unavailable right now. Try again.",
    );
    expect(within(panel).queryAllByTestId("pack-evidence-run")).toHaveLength(0);
  });

  it("refuses a bound record that carries no results, never reading it as empty", async () => {
    const record = boundRecord({ results: null });
    stubFetch(record);
    await expect(fetchPackEvidence(PACK_ID)).rejects.toBeInstanceOf(PackEvidenceUnreadableError);

    const { panel } = await showEvidence(record);
    expect(within(panel).getByTestId("pack-evidence-error").textContent).toBe(
      "Evidence is unavailable right now. Try again.",
    );
    expect(within(panel).queryByTestId("pack-evidence-empty")).toBeNull();
    expect(within(panel).queryByTestId("pack-evidence-unverifiable")).toBeNull();
  });

  it("drops a late answer to a read that a library refresh and a newer read replaced", async () => {
    const first = deferred<PackEvidenceRecord>();
    const second = deferred<PackEvidenceRecord>();
    const loadEvidence = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    const { rerender } = render(
      <PackEvidencePanel packId={PACK_ID} loadEvidence={loadEvidence} refreshToken={0} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
    rerender(<PackEvidencePanel packId={PACK_ID} loadEvidence={loadEvidence} refreshToken={1} />);
    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));

    // The first read answers late, while the newer one is still on its way: it is dropped.
    await act(async () => {
      first.resolve(readPackEvidence(unverifiableRecord(NOT_INSTALLED)));
    });
    expect(screen.getByTestId("pack-evidence-loading")).toBeDefined();
    expect(screen.queryByTestId("pack-evidence-unverifiable")).toBeNull();

    await act(async () => {
      second.resolve(readPackEvidence(boundRecord()));
    });
    expect(screen.getByTestId("pack-evidence-historical")).toBeDefined();
    expect(screen.queryByTestId("pack-evidence-unverifiable")).toBeNull();
    expect(loadEvidence).toHaveBeenCalledTimes(2);
  });

  it("drops an answer that arrives after a library refresh, leaving Show evidence", async () => {
    const pending = deferred<PackEvidenceRecord>();
    const { rerender } = render(
      <PackEvidencePanel packId={PACK_ID} loadEvidence={() => pending.promise} refreshToken={0} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
    rerender(<PackEvidencePanel packId={PACK_ID} loadEvidence={() => pending.promise} refreshToken={1} />);
    await act(async () => {
      pending.resolve(readPackEvidence(boundRecord()));
    });
    expect(screen.getByRole("button", { name: "Show evidence" })).toBeDefined();
    expect(screen.queryByTestId("pack-evidence-historical")).toBeNull();
  });
});
