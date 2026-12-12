/**
 * Paper market availability reads the engine's venue capability matrix
 * (`GET /api/v1/venues/capabilities`, M32.2).
 *
 * Once the workstation has read the matrix, whether a venue is a paper venue
 * and whether the scheduled tick fetches its public candles come from the
 * engine, not from a list in the frontend. Before the read, and when it
 * fails, this build's own lists answer; tests/test_venue_capability_matrix.py
 * pins those lists to the engine's registries.
 *
 * Fake fetch only: no network.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  forgetVenueCapabilityMatrix,
  loadVenueCapabilityMatrix,
  venueCapabilityMatrixRead,
  type VenueCapability,
  type VenueMatrixRead,
} from "../../markets/qualifiedLiveVenues";
import { paperMarketAvailability, paperPairOptions } from "./marketAvailability";

const SCHEDULED = /scheduled public prices/i;
const REPLAY = /offline candle replay/i;
const UNVERIFIED = /not been verified/i;

afterEach(() => {
  forgetVenueCapabilityMatrix();
  vi.restoreAllMocks();
});

function row(venue: string, scheduled: boolean, paper = true): VenueCapability {
  return {
    venue,
    region: "global endpoint only",
    paper,
    live: { qualified: false, paper_only: paper },
    public_data: { scheduled, host: scheduled ? `api.${venue}.example` : null },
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
  };
}

function read(...rows: VenueCapability[]): VenueMatrixRead {
  return { state: "read", matrix: { schema_version: "1", venues: rows } };
}

function answering(body: unknown, status = 200): typeof fetch {
  return vi.fn(async () =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }),
  ) as unknown as typeof fetch;
}

describe("paper market availability reads the engine's venue capability matrix", () => {
  it("shows MEXC's scheduled public prices when the engine schedules MEXC", () => {
    const engine = read(row("mexc", true));

    for (const timeframe of ["1h", "4h", "1d"]) {
      expect(paperMarketAvailability("mexc", "BTCUSDT", timeframe, engine)).toMatch(SCHEDULED);
    }
    expect(paperMarketAvailability("mexc", "BTCUSDT", "5m", engine)).toMatch(UNVERIFIED);
    expect(paperMarketAvailability("mexc", "BTCUSDT", "1h", engine)).not.toMatch(REPLAY);
    expect(paperPairOptions("mexc", engine)).toEqual(["BTCUSDT"]);
  });

  it("follows the engine for each venue, whatever this build's own list says", () => {
    // The engine stops scheduling MEXC: its verified pair takes the offline replay path.
    expect(paperMarketAvailability("mexc", "BTCUSDT", "1h", read(row("mexc", false)))).toMatch(REPLAY);
    // The engine schedules Pionex: its verified pair has scheduled prices.
    expect(paperMarketAvailability("pionex", "BTC-USDT", "4h", read(row("pionex", true)))).toMatch(SCHEDULED);
  });

  it("offers nothing on a venue the engine does not list as a paper venue", () => {
    const withoutKraken = read(row("coinbase", true));
    expect(paperPairOptions("kraken", withoutKraken)).toEqual([]);
    expect(paperMarketAvailability("kraken", "XXBTZUSD", "1h", withoutKraken)).toMatch(UNVERIFIED);

    const researchOnly = read(row("kraken", true, false));
    expect(paperPairOptions("kraken", researchOnly)).toEqual([]);
    expect(paperMarketAvailability("kraken", "XXBTZUSD", "1h", researchOnly)).toMatch(UNVERIFIED);
  });

  it("names only pairs verified for paper runs, and keeps their timeframes", () => {
    const engine = read(row("kraken", true), row("okx", true), row("pionex", false));

    expect(paperPairOptions("kraken", engine)).toEqual(["XXBTZUSD", "SUIUSD", "ETHUSD"]);
    expect(paperMarketAvailability("kraken", "ETHUSD", "1h", engine)).toMatch(SCHEDULED);
    expect(paperMarketAvailability("kraken", "ETHUSD", "4h", engine)).toMatch(UNVERIFIED);
    expect(paperMarketAvailability("okx", "DOGE-USDT", "1h", engine)).toMatch(UNVERIFIED);
    expect(paperMarketAvailability("pionex", "BTCUSDT", "1h", engine)).toMatch(UNVERIFIED);
    // A venue named only by the engine has no verified pair in this build.
    const newVenue = read(row("examplex", true));
    expect(paperPairOptions("examplex", newVenue)).toEqual([]);
    expect(paperMarketAvailability("examplex", "BTCUSDT", "1h", newVenue)).toMatch(UNVERIFIED);
  });

  it("answers from this build's lists before the matrix is read and when the read fails", () => {
    for (const state of [{ state: "unread" }, { state: "failed" }] as const) {
      expect(paperMarketAvailability("mexc", "BTCUSDT", "1h", state)).toMatch(SCHEDULED);
      expect(paperMarketAvailability("kraken", "XXBTZUSD", "1h", state)).toMatch(SCHEDULED);
      expect(paperMarketAvailability("pionex", "BTC-USDT", "1h", state)).toMatch(REPLAY);
      expect(paperMarketAvailability("examplex", "BTCUSDT", "1h", state)).toMatch(UNVERIFIED);
      expect(paperPairOptions("mexc", state)).toEqual(["BTCUSDT"]);
    }
  });

  it("follows the matrix the workstation loaded, and this build's lists once it is forgotten", async () => {
    const fetchImpl = answering({ schema_version: "1", venues: [row("mexc", false)] });

    expect(await loadVenueCapabilityMatrix(fetchImpl)).toMatchObject({ state: "read" });
    expect(fetchImpl).toHaveBeenCalledWith(
      "/api/v1/venues/capabilities",
      expect.objectContaining({ method: "GET", credentials: "include" }),
    );
    expect(paperMarketAvailability("mexc", "BTCUSDT", "1h")).toMatch(REPLAY);
    expect(paperPairOptions("kraken")).toEqual([]);

    forgetVenueCapabilityMatrix();
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    expect(paperMarketAvailability("mexc", "BTCUSDT", "1h")).toMatch(SCHEDULED);
  });

  it("keeps this build's answers when the read is refused, throws or is malformed", async () => {
    const failures: (typeof fetch)[] = [
      answering({ detail: "session required" }, 403),
      vi.fn(async () => {
        throw new TypeError("network down");
      }) as unknown as typeof fetch,
      answering({ schema_version: "1", venues: [{ venue: "mexc" }] }),
      answering({ schema_version: "2", venues: [row("mexc", false)] }),
    ];
    for (const fetchImpl of failures) {
      expect(await loadVenueCapabilityMatrix(fetchImpl)).toEqual({ state: "failed" });
      expect(paperMarketAvailability("mexc", "BTCUSDT", "1h")).toMatch(SCHEDULED);
      expect(paperMarketAvailability("pionex", "BTC-USDT", "1h")).toMatch(REPLAY);
    }
  });
});
