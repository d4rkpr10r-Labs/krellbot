/**
 * The workstation never names a live venue the engine's own list does not
 * hold (M32.2). `qualifiedLiveVenues()` reads the engine's venue capability
 * matrix: before the read and when it fails it names none; after it, exactly
 * the venues the engine marks `live.qualified`, Kraken first. The adapter
 * accepts only the documented shape, and a late answer never replaces a newer
 * read.
 *
 * Fake fetch only: no network, no keys, no orders.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  QUALIFIED_LIVE_VENUES,
  adaptVenueCapabilityMatrix,
  forgetVenueCapabilityMatrix,
  loadVenueCapabilityMatrix,
  qualifiedLiveVenues,
  subscribeVenueCapabilityMatrix,
  venueCapabilityMatrixRead,
  type VenueCapability,
} from "./qualifiedLiveVenues";

afterEach(() => {
  forgetVenueCapabilityMatrix();
  vi.restoreAllMocks();
});

function record(venue: string, qualified: boolean): VenueCapability {
  return {
    venue,
    region: "global endpoint only",
    paper: true,
    live: { qualified, paper_only: !qualified },
    public_data: { scheduled: true, host: `api.${venue}.example` },
    research: { batch: qualified, load_candles: true },
    keys: { web_onboarding: qualified },
    preflight: { supported: qualified, web_live_arm: qualified },
    stop: {
      capability: "unsupported",
      mechanism: qualified ? "attached_stop_loss" : "orders_disabled",
      qualification: "unqualified",
      limit_buffer_bps: null,
      expiry_seconds: null,
    },
  };
}

function body(...records: unknown[]) {
  return { schema_version: "1", venues: records };
}

function answering(payload: unknown, status = 200): typeof fetch {
  return vi.fn(async () => new Response(JSON.stringify(payload), { status })) as unknown as typeof fetch;
}

type Fields = Record<string, unknown>;

// Every field the record documents, by its path in the record.
const DOCUMENTED_FIELDS = [
  "venue",
  "region",
  "paper",
  "live",
  "live.qualified",
  "live.paper_only",
  "public_data",
  "public_data.scheduled",
  "public_data.host",
  "research",
  "research.batch",
  "research.load_candles",
  "keys",
  "keys.web_onboarding",
  "preflight",
  "preflight.supported",
  "preflight.web_live_arm",
  "stop",
  "stop.capability",
  "stop.mechanism",
  "stop.qualification",
  "stop.limit_buffer_bps",
  "stop.expiry_seconds",
] as const;

/** Kraken's record with the field at `path` changed by `edit`. */
function krakenWith(path: string, edit: (holder: Fields, key: string) => void): Fields {
  const copy = JSON.parse(JSON.stringify(record("kraken", true))) as Fields;
  const keys = path.split(".");
  const last = keys.pop() as string;
  let holder = copy;
  for (const key of keys) {
    holder = holder[key] as Fields;
  }
  edit(holder, last);
  return copy;
}

function krakenWithout(path: string): Fields {
  return krakenWith(path, (holder, key) => {
    delete holder[key];
  });
}

function krakenSetting(path: string, value: unknown): Fields {
  return krakenWith(path, (holder, key) => {
    holder[key] = value;
  });
}

describe("the workstation never names a live venue the engine does not hold", () => {
  it("names none before the matrix is read and none when the read fails", async () => {
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    expect(qualifiedLiveVenues()).toEqual([]);

    expect(await loadVenueCapabilityMatrix(answering({ detail: "session required" }, 403))).toEqual({
      state: "failed",
    });
    expect(qualifiedLiveVenues()).toEqual([]);
  });

  it("names the venues the engine marks qualified, Kraken first", async () => {
    await loadVenueCapabilityMatrix(
      answering(body(record("binance", false), record("coinbase", true), record("kraken", true))),
    );

    expect(qualifiedLiveVenues()).toEqual(["kraken", "coinbase"]);
    expect(qualifiedLiveVenues()).toEqual([...QUALIFIED_LIVE_VENUES]);
  });

  it("drops a venue this build lists once the engine no longer holds it", () => {
    const read = { state: "read", matrix: { schema_version: "1", venues: [record("kraken", true), record("coinbase", false)] } } as const;
    expect(qualifiedLiveVenues(read)).toEqual(["kraken"]);
    const none = { state: "read", matrix: { schema_version: "1", venues: [record("kraken", false)] } } as const;
    expect(qualifiedLiveVenues(none)).toEqual([]);
  });

  it("accepts the documented shape and ignores fields it does not know", () => {
    const extra = { ...record("kraken", true), fee: { taker_bps: 40 } };
    expect(adaptVenueCapabilityMatrix({ ...body(extra), served_at: 1 })).toEqual({
      schema_version: "1",
      venues: [record("kraken", true)],
    });
  });

  it.each([
    ["another schema version", { schema_version: "2", venues: [record("kraken", true)] }],
    ["no venue list", { schema_version: "1" }],
    ["a venue twice", body(record("kraken", true), record("kraken", true))],
    ["a record without live", body({ ...record("kraken", true), live: undefined })],
    ["a live flag that is not a boolean", body({ ...record("kraken", true), live: { qualified: "yes", paper_only: false } })],
    ["a record without a venue id", body({ ...record("kraken", true), venue: "" })],
    ["public data without its flag", body({ ...record("kraken", true), public_data: { host: null } })],
    ["a stop without its mechanism", body({ ...record("kraken", true), stop: { capability: "unsupported" } })],
    ["not an object", ["kraken"]],
  ])("refuses %s, so the read fails closed", async (_name, payload) => {
    expect(adaptVenueCapabilityMatrix(payload)).toBeNull();
    expect(await loadVenueCapabilityMatrix(answering(payload))).toEqual({ state: "failed" });
    expect(qualifiedLiveVenues()).toEqual([]);
  });

  it.each(DOCUMENTED_FIELDS)("refuses a record without %s, never reading it as a default", async (path) => {
    // One sound record beside it: one bad record fails the whole read.
    const payload = body(record("coinbase", true), krakenWithout(path));

    expect(adaptVenueCapabilityMatrix(payload)).toBeNull();
    expect(await loadVenueCapabilityMatrix(answering(payload))).toEqual({ state: "failed" });
    expect(qualifiedLiveVenues()).toEqual([]);
  });

  it.each([
    ["venue", 7],
    ["region", null],
    ["region", 0],
    ["paper", "true"],
    ["paper", 1],
    ["live", [true, false]],
    ["live.qualified", null],
    ["live.paper_only", "no"],
    ["public_data", null],
    ["public_data.scheduled", "yes"],
    ["public_data.host", 443],
    ["research.batch", 0],
    ["research.load_candles", null],
    ["keys.web_onboarding", "false"],
    ["preflight.supported", 1],
    ["preflight.web_live_arm", null],
    ["stop", "orders_disabled"],
    ["stop.capability", null],
    ["stop.mechanism", 3],
    ["stop.qualification", false],
    ["stop.limit_buffer_bps", -1],
    ["stop.limit_buffer_bps", 1.5],
    ["stop.limit_buffer_bps", "25"],
    ["stop.expiry_seconds", -60],
    ["stop.expiry_seconds", "60"],
  ])("refuses a record whose %s is %j, so the read fails closed", async (path, value) => {
    const payload = body(record("coinbase", true), krakenSetting(path, value));

    expect(adaptVenueCapabilityMatrix(payload)).toBeNull();
    expect(await loadVenueCapabilityMatrix(answering(payload))).toEqual({ state: "failed" });
    expect(qualifiedLiveVenues()).toEqual([]);
  });

  it.each([401, 403, 404, 500, 503])(
    "fails closed when the engine answers %i, even with a matrix in the body",
    async (status) => {
      const payload = body(record("kraken", true), record("coinbase", true));

      expect(await loadVenueCapabilityMatrix(answering(payload, status))).toEqual({ state: "failed" });
      expect(qualifiedLiveVenues()).toEqual([]);
    },
  );

  it("fails closed when the request fails or the answer is not JSON", async () => {
    const offline = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    }) as unknown as typeof fetch;
    expect(await loadVenueCapabilityMatrix(offline)).toEqual({ state: "failed" });

    const notJson = vi.fn(async () => new Response("<html>Workstation</html>", { status: 200 })) as unknown as typeof fetch;
    expect(await loadVenueCapabilityMatrix(notJson)).toEqual({ state: "failed" });
    expect(qualifiedLiveVenues()).toEqual([]);
  });

  it("asks the engine's session-gated route, with the session cookie", async () => {
    const fetchImpl = answering(body(record("kraken", true)));
    await loadVenueCapabilityMatrix(fetchImpl);

    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledWith("/api/v1/venues/capabilities", {
      method: "GET",
      credentials: "include",
    });
  });

  it("keeps the newest read when an older answer arrives late, and after a forget", async () => {
    let answerOld: (response: Response) => void = () => undefined;
    const slow = vi.fn(
      () => new Promise<Response>((resolve) => {
        answerOld = resolve;
      }),
    ) as unknown as typeof fetch;

    const old = loadVenueCapabilityMatrix(slow);
    await loadVenueCapabilityMatrix(answering(body(record("kraken", true), record("coinbase", false))));
    answerOld(new Response(JSON.stringify(body(record("kraken", true), record("coinbase", true)))));
    await old;
    expect(qualifiedLiveVenues()).toEqual(["kraken"]);

    const late = loadVenueCapabilityMatrix(slow);
    forgetVenueCapabilityMatrix();
    answerOld(new Response(JSON.stringify(body(record("kraken", true)))));
    await late;
    expect(venueCapabilityMatrixRead()).toEqual({ state: "unread" });
    expect(qualifiedLiveVenues()).toEqual([]);
  });

  it("tells subscribers when the read changes", async () => {
    const listener = vi.fn();
    const unsubscribe = subscribeVenueCapabilityMatrix(listener);

    await loadVenueCapabilityMatrix(answering(body(record("kraken", true))));
    expect(listener).toHaveBeenCalledTimes(1);
    forgetVenueCapabilityMatrix();
    expect(listener).toHaveBeenCalledTimes(2);

    unsubscribe();
    await loadVenueCapabilityMatrix(answering(body(record("kraken", true))));
    expect(listener).toHaveBeenCalledTimes(2);
  });
});
