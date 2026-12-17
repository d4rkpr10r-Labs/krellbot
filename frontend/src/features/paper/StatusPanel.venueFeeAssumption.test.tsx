/**
 * The paper venue picker says which taker fee Krellbot assumes on the venue
 * it shows (M32.5).
 *
 * The figure and its note come from the engine's venue capability matrix
 * (`fee_assumption`, read once per session by `markets/qualifiedLiveVenues`):
 * the rate the paper engine applies to every simulated buy and sell, and a
 * backtest's fee when it sets none of its own. The picker calls it
 * Krellbot's assumption, never what the exchange charges, and never a
 * result. It follows the venue picked, and a late read of the matrix.
 *
 * In paper runs `PaperVenue` rounds each fee down to the market's price step
 * (`venues/paper.py`), so a small trade can pay less than the rate: the line
 * says so, except at 0%, where nothing rounds.
 *
 * Where there is no figure to show, it shows none: a venue the engine lists
 * no fee for reads "not listed", and a matrix read that failed, or held a fee
 * in a shape this build does not trust, reads "could not be read". Before the
 * matrix is read, and when the engine's answer carries no fee fields, the
 * picker says nothing about fees.
 *
 * Fake fetch and a fake paper client only: no network, no keys, no orders.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  adaptVenueCapabilityMatrix,
  forgetVenueCapabilityMatrix,
  loadVenueCapabilityMatrix,
  venueCapabilityMatrixRead,
} from "../../markets/qualifiedLiveVenues";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperStatus } from "./client";
import type { RehearsalClient, RehearsalStatus } from "./rehearsalClient";

beforeEach(() => {
  // Nothing in these tests may reach a network.
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      throw new TypeError("no network in this test");
    }),
  );
});

afterEach(() => {
  cleanup();
  forgetVenueCapabilityMatrix();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const NOTE = "fee-token discount not applied";
const NOT_LISTED = { taker_bps: null, note: null };

const ROUNDING = "In paper runs each fee is rounded down to the market's price step, so a small trade can pay less.";

const KRAKEN_FEE =
  "Krellbot assumes a 0.40% taker fee (40 bps) on every Kraken buy and sell in paper runs, " +
  "and in backtests that set no fee. " +
  "In paper runs each fee is rounded down to the market's price step, so a small trade can pay less. " +
  "Fee-token discount not applied. The fee Kraken charges you may differ.";
const COINBASE_FEE =
  "Krellbot assumes a 1.20% taker fee (120 bps) on every Coinbase buy and sell in paper runs, " +
  "and in backtests that set no fee. " +
  "In paper runs each fee is rounded down to the market's price step, so a small trade can pay less. " +
  "Fee-token discount not applied. The fee Coinbase charges you may differ.";
// A 0% rate has nothing to round down, so its line says nothing of rounding.
const OURBIT_FEE =
  "Krellbot assumes a 0.00% taker fee (0 bps) on every Ourbit buy and sell in paper runs, " +
  "and in backtests that set no fee. Fee-token discount not applied. The fee Ourbit charges you may differ.";

/** One record as the engine serves it, with `fee` as its fee group (left out when undefined). */
function record(venue: string, fee?: unknown): Record<string, unknown> {
  return {
    venue,
    region: "global endpoint only",
    paper: true,
    live: { qualified: false, paper_only: true },
    public_data: { scheduled: true, host: `api.${venue}.example` },
    research: { batch: false, load_candles: true },
    keys: { web_onboarding: false },
    preflight: { supported: false, web_live_arm: false },
    stop: {
      capability: "unsupported",
      mechanism: "orders_disabled",
      qualification: "unqualified",
      limit_buffer_bps: null,
      expiry_seconds: null,
    },
    ...(fee === undefined ? {} : { fee_assumption: fee }),
  };
}

function listed(takerBps: number, note: string | null = NOTE) {
  return { taker_bps: takerBps, note };
}

function body(...records: unknown[]) {
  return { schema_version: "1", venues: records };
}

function answering(payload: unknown, status = 200): typeof fetch {
  return vi.fn(async () => new Response(JSON.stringify(payload), { status })) as unknown as typeof fetch;
}

async function engineAnswers(payload: unknown, status = 200): Promise<void> {
  await act(async () => {
    await loadVenueCapabilityMatrix(answering(payload, status));
  });
}

function rehearsalStatus(): RehearsalStatus {
  return {
    schema_version: "1",
    label: "SYNTHETIC PAPER REHEARSAL — simulated fixture, not market data",
    status: "idle",
    cursor: 0,
    total_bars: 20,
    balances: { USD: "1000" },
    position: "0",
    resting_stop: null,
    recent_fills: [],
  };
}

function makeClient(): PaperClient {
  const rehearsal: RehearsalClient = {
    getStatus: vi.fn().mockResolvedValue(rehearsalStatus()),
    start: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
    exit: vi.fn(),
    stop: vi.fn(),
  };
  const unarmed: PaperStatus = { schema_version: "1", armed: false };
  return {
    getStatus: vi.fn().mockResolvedValue(unarmed),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue([
      {
        schema_version: "1",
        strategy_id: "strat-fee",
        revision_id: "rev-fee",
        parent_revision_id: null,
        state: "validated",
        runnable: true,
        created_at: "2026-12-01T00:00:00Z",
        id: "trend-follow",
        label: "Trend follow",
        pair: "XXBTZUSD",
        timeframe: "1h",
      },
    ]),
    arm: vi.fn(),
    createRehearsalClient: () => rehearsal,
  };
}

async function renderPicker(): Promise<HTMLSelectElement> {
  render(<StatusPanel client={makeClient()} />);
  const picker = (await screen.findByTestId("paper-arm-venue")) as HTMLSelectElement;
  expect(picker.value).toBe("kraken");
  return picker;
}

/** Let the panel's own first reads land, so nothing but the matrix read renders the form again. */
async function panelSettled(): Promise<void> {
  await screen.findByTestId("paper-status-empty");
  for (let turn = 0; turn < 3; turn += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

function pick(picker: HTMLSelectElement, venue: string): void {
  fireEvent.change(picker, { target: { value: venue } });
  expect(picker.value).toBe(venue);
}

function feeLine(): HTMLElement {
  return screen.getByTestId("paper-arm-venue-fee");
}

describe("the paper venue picker says which fee Krellbot assumes", () => {
  it("states the picked venue's figure as Krellbot's assumption, and follows the pick", async () => {
    await engineAnswers(body(record("kraken", listed(40)), record("coinbase", listed(120)), record("ourbit", listed(0))));
    const picker = await renderPicker();

    expect(feeLine().textContent).toBe(KRAKEN_FEE);
    // The picker names the line as its description.
    expect(picker.getAttribute("aria-describedby")).toBe(feeLine().id);

    pick(picker, "coinbase");
    expect(feeLine().textContent).toBe(COINBASE_FEE);
    expect(feeLine().textContent).not.toMatch(/40 bps|Kraken/);

    // A listed zero is a figure, never read as "not listed".
    pick(picker, "ourbit");
    expect(feeLine().textContent).toBe(OURBIT_FEE);

    pick(picker, "kraken");
    expect(feeLine().textContent).toBe(KRAKEN_FEE);
  });

  it("shows the note the engine sends, and none when it sends none", async () => {
    await engineAnswers(body(record("kraken", listed(40, "example caveat")), record("coinbase", listed(120, null))));
    const picker = await renderPicker();

    expect(feeLine().textContent).toBe(
      "Krellbot assumes a 0.40% taker fee (40 bps) on every Kraken buy and sell in paper runs, " +
        `and in backtests that set no fee. ${ROUNDING} Example caveat. The fee Kraken charges you may differ.`,
    );
    pick(picker, "coinbase");
    expect(feeLine().textContent).toBe(
      "Krellbot assumes a 1.20% taker fee (120 bps) on every Coinbase buy and sell in paper runs, " +
        `and in backtests that set no fee. ${ROUNDING} The fee Coinbase charges you may differ.`,
    );
  });

  it("says each paper fee is rounded down to the market's price step, except at 0%, where nothing rounds", async () => {
    await engineAnswers(body(record("kraken", listed(40)), record("mexc", listed(5, null)), record("ourbit", listed(0))));
    const picker = await renderPicker();

    // After the backtests clause, before the note.
    expect(feeLine().textContent).toContain(`and in backtests that set no fee. ${ROUNDING} Fee-token discount not applied.`);

    // With no note, before the closing sentence.
    pick(picker, "mexc");
    expect(feeLine().textContent).toContain(`and in backtests that set no fee. ${ROUNDING} The fee MEXC charges you may differ.`);

    pick(picker, "ourbit");
    expect(feeLine().textContent).not.toMatch(/round/i);
  });

  it("offers no figure for a venue the engine lists no fee for, or does not list at all", async () => {
    await engineAnswers(body(record("kraken", NOT_LISTED), record("mexc", listed(5))));
    const picker = await renderPicker();

    expect(feeLine().textContent).toBe("The fee Krellbot assumes for Kraken is not listed.");
    expect(feeLine().textContent).not.toMatch(/\d|%/);

    pick(picker, "coinbase");
    expect(feeLine().textContent).toBe("The fee Krellbot assumes for Coinbase is not listed.");
  });

  it("says nothing before the matrix is read, then follows the read as it lands, changes and is dropped", async () => {
    const picker = await renderPicker();
    await panelSettled();

    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    expect(screen.queryByTestId("paper-arm-venue-fee")).toBeNull();
    expect(picker.hasAttribute("aria-describedby")).toBe(false);

    // Each change to the workstation's read shows at once, though nothing else renders the form again.
    await engineAnswers(body(record("kraken", listed(40))));
    expect(feeLine().textContent).toBe(KRAKEN_FEE);
    expect(picker.getAttribute("aria-describedby")).toBe(feeLine().id);

    await engineAnswers(body(record("kraken", listed(26))));
    expect(feeLine().textContent).toContain("a 0.26% taker fee (26 bps) on every Kraken buy and sell");

    act(() => {
      forgetVenueCapabilityMatrix();
    });
    expect(screen.queryByTestId("paper-arm-venue-fee")).toBeNull();
    expect(picker.hasAttribute("aria-describedby")).toBe(false);
  });

  it("says the figure could not be read when the engine refuses the read", async () => {
    await engineAnswers(body(record("kraken", listed(40))), 403);
    const picker = await renderPicker();

    expect(venueCapabilityMatrixRead()).toEqual({ state: "failed" });
    expect(feeLine().textContent).toBe("The fee Krellbot assumes for Kraken could not be read.");
    pick(picker, "mexc");
    expect(feeLine().textContent).toBe("The fee Krellbot assumes for MEXC could not be read.");
  });

  it.each([
    ["a fraction of a basis point", listed(40.5)],
    ["basis points as text", { taker_bps: "40", note: NOTE }],
    ["a negative figure", listed(-1)],
    ["a figure past exact integers", listed(2 ** 53)],
    ["a note that is not text", { taker_bps: 40, note: 7 }],
    ["no figure field", { note: NOTE }],
    ["no note field", { taker_bps: 40 }],
    ["a fee group that is null", null],
    ["a fee group that is text", "40 bps"],
  ])("never shows a figure the engine sent as %s: the whole read fails closed", async (_name, fee) => {
    const payload = body(record("coinbase", listed(120)), record("kraken", fee));

    expect(adaptVenueCapabilityMatrix(payload)).toBeNull();
    await engineAnswers(payload);
    await renderPicker();

    expect(venueCapabilityMatrixRead()).toEqual({ state: "failed" });
    expect(feeLine().textContent).toBe("The fee Krellbot assumes for Kraken could not be read.");
  });

  it("says nothing about fees when the engine's answer carries no fee fields", async () => {
    const payload = body(record("kraken"), record("coinbase", listed(120)));
    const adapted = adaptVenueCapabilityMatrix(payload);

    expect(adapted).not.toBeNull();
    expect(adapted?.venues[0]).not.toHaveProperty("fee_assumption");
    expect(adapted?.venues[1].fee_assumption).toEqual(listed(120));

    await engineAnswers(payload);
    const picker = await renderPicker();
    expect(screen.queryByTestId("paper-arm-venue-fee")).toBeNull();
    expect(picker.hasAttribute("aria-describedby")).toBe(false);

    pick(picker, "coinbase");
    expect(feeLine().textContent).toBe(COINBASE_FEE);
  });
});
