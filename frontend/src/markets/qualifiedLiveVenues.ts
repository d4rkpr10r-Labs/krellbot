/**
 * The engine's venue capability matrix, and the venues that may arm live
 * (M23.4, M32.2).
 *
 * `GET /api/v1/venues/capabilities` serves one record per venue, composed by
 * the engine from its own venue registries
 * (`krellbot.application.venue_capabilities`). This module reads it: the
 * adapter below accepts only the documented shape, and one store holds the
 * workstation's current read, which is `unread` until it is loaded, `read`
 * once the engine answers, and `failed` when the read is refused, fails or
 * is malformed. `marketAvailability` answers from the same store.
 *
 * Which venues may arm live is the engine's list, and the engine enforces it.
 * `qualifiedLiveVenues()` names the venues the engine's matrix marks
 * `live.qualified`. Before the matrix is read, and when the read fails, it
 * names none, so it never shows a venue as qualified that the engine's own
 * list does not hold.
 *
 * `QUALIFIED_LIVE_VENUES` is this build's copy of the engine's list
 * (`distribution_venues.QUALIFIED_LIVE_VENUES`), for the screens that list
 * live venues without a read. tests/test_venue_capability_matrix.py pins it
 * to the engine's list. Binance stays paper-only; do not add it here.
 */

export const QUALIFIED_LIVE_VENUES = ["kraken", "coinbase"] as const;
export type QualifiedLiveVenue = (typeof QUALIFIED_LIVE_VENUES)[number];

export const SECOND_DISTRIBUTION_VENUE = "coinbase" as const;

export const VENUE_CAPABILITIES_PATH = "/api/v1/venues/capabilities";

/** How a protective stop works on the venue's own adapter (`domain/capabilities.py`). */
export type VenueStop = {
  capability: string;
  mechanism: string;
  qualification: string;
  limit_buffer_bps: number | null;
  expiry_seconds: number | null;
};

/**
 * The taker fee the engine assumes on the venue (M32.5,
 * `application/paper._PAPER_TAKER_BPS`): the rate applied to every simulated
 * paper buy and sell, each fee rounded down to the pair's price step, and a
 * backtest's fee when it sets none. Whole basis points, with the engine's
 * note; both null when the engine lists no fee for the venue.
 */
export type VenueFeeAssumption = {
  taker_bps: number | null;
  note: string | null;
};

/** One venue's record. Each field is membership in one engine registry. */
export type VenueCapability = {
  venue: string;
  /** "global endpoint only" for every venue. */
  region: string;
  /** A paper run may use the venue (`secrets.VENUES`). */
  paper: boolean;
  live: {
    /** Qualified for live (`distribution_venues.QUALIFIED_LIVE_VENUES`). */
    qualified: boolean;
    /** Paper breadth, never advertised as live (`distribution_venues.PAPER_ONLY_VENUES`). */
    paper_only: boolean;
  };
  public_data: {
    /** The scheduled tick fetches its public candles (`SCHEDULED_FETCH_VENUES`). */
    scheduled: boolean;
    /** The one public candle host that fetch contacts, else null. */
    host: string | null;
  };
  research: {
    /** Research batch runs accept it (`BATCH_VENUES`). */
    batch: boolean;
    /** Krell's load_candles can fetch it (`LOAD_VENUES`). */
    load_candles: boolean;
  };
  keys: {
    /** The workstation offers key onboarding for it. Never whether a key is stored. */
    web_onboarding: boolean;
  };
  preflight: {
    supported: boolean;
    web_live_arm: boolean;
  };
  stop: VenueStop;
  /** Absent when the engine's answer carries no fee fields. */
  fee_assumption?: VenueFeeAssumption;
};

export type VenueCapabilityMatrix = {
  schema_version: "1";
  venues: readonly VenueCapability[];
};

export type VenueMatrixRead =
  | { state: "unread" }
  | { state: "failed" }
  | { state: "read"; matrix: VenueCapabilityMatrix };

type Fields = Record<string, unknown>;

function isFields(value: unknown): value is Fields {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function booleans<K extends string>(value: unknown, keys: readonly K[]): Record<K, boolean> | null {
  if (!isFields(value)) {
    return null;
  }
  const out = {} as Record<K, boolean>;
  for (const key of keys) {
    const field = value[key];
    if (typeof field !== "boolean") {
      return null;
    }
    out[key] = field;
  }
  return out;
}

function stringOrNull(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function countOrNull(value: unknown): value is number | null {
  return value === null || (typeof value === "number" && Number.isInteger(value) && value >= 0);
}

function adaptStop(value: unknown): VenueStop | null {
  if (!isFields(value)) {
    return null;
  }
  const { capability, mechanism, qualification, limit_buffer_bps, expiry_seconds } = value;
  if (
    typeof capability !== "string" ||
    typeof mechanism !== "string" ||
    typeof qualification !== "string" ||
    !countOrNull(limit_buffer_bps) ||
    !countOrNull(expiry_seconds)
  ) {
    return null;
  }
  return { capability, mechanism, qualification, limit_buffer_bps, expiry_seconds };
}

/** Whole basis points that a number holds exactly: never a fraction, text, or past the safe integers. */
function wholeBpsOrNull(value: unknown): value is number | null {
  return value === null || (typeof value === "number" && Number.isSafeInteger(value) && value >= 0);
}

function adaptFeeAssumption(value: unknown): VenueFeeAssumption | null {
  if (!isFields(value)) {
    return null;
  }
  const { taker_bps, note } = value;
  if (!wholeBpsOrNull(taker_bps) || !stringOrNull(note)) {
    return null;
  }
  return { taker_bps, note };
}

function adaptRecord(value: unknown): VenueCapability | null {
  if (!isFields(value)) {
    return null;
  }
  const { venue, region, paper } = value;
  const live = booleans(value.live, ["qualified", "paper_only"] as const);
  const research = booleans(value.research, ["batch", "load_candles"] as const);
  const keys = booleans(value.keys, ["web_onboarding"] as const);
  const preflight = booleans(value.preflight, ["supported", "web_live_arm"] as const);
  const data = value.public_data;
  const stop = adaptStop(value.stop);
  const fee = value.fee_assumption === undefined ? undefined : adaptFeeAssumption(value.fee_assumption);
  if (
    typeof venue !== "string" ||
    venue === "" ||
    typeof region !== "string" ||
    typeof paper !== "boolean" ||
    live === null ||
    research === null ||
    keys === null ||
    preflight === null ||
    stop === null ||
    fee === null ||
    !isFields(data) ||
    typeof data.scheduled !== "boolean" ||
    !stringOrNull(data.host)
  ) {
    return null;
  }
  return {
    venue,
    region,
    paper,
    live,
    public_data: { scheduled: data.scheduled, host: data.host },
    research,
    keys,
    preflight,
    stop,
    ...(fee === undefined ? {} : { fee_assumption: fee }),
  };
}

/**
 * The matrix, when `raw` has the documented shape; otherwise null. Fields
 * this build does not know are ignored, and a record without
 * `fee_assumption` reads without one. One malformed or repeated record
 * fails the whole read, so no screen answers from part of it.
 */
export function adaptVenueCapabilityMatrix(raw: unknown): VenueCapabilityMatrix | null {
  if (!isFields(raw) || raw.schema_version !== "1" || !Array.isArray(raw.venues)) {
    return null;
  }
  const venues: VenueCapability[] = [];
  const seen = new Set<string>();
  for (const value of raw.venues) {
    const record = adaptRecord(value);
    if (record === null || seen.has(record.venue)) {
      return null;
    }
    seen.add(record.venue);
    venues.push(record);
  }
  return { schema_version: "1", venues };
}

/** Read the matrix once. Throws when the engine refuses or the body is malformed. */
export async function fetchVenueCapabilityMatrix(
  fetchImpl: typeof fetch = fetch,
): Promise<VenueCapabilityMatrix> {
  const response = await fetchImpl(VENUE_CAPABILITIES_PATH, {
    method: "GET",
    credentials: "include",
  });
  if (!response.ok) {
    throw new Error(`venue capabilities request failed: ${response.status}`);
  }
  const matrix = adaptVenueCapabilityMatrix(await response.json());
  if (matrix === null) {
    throw new Error("venue capabilities response is malformed");
  }
  return matrix;
}

// ---- the workstation's current read ------------------------------------------

const UNREAD: VenueMatrixRead = { state: "unread" };
const FAILED: VenueMatrixRead = { state: "failed" };

let current: VenueMatrixRead = UNREAD;
// Each load and each forget starts a new generation; an older answer is dropped.
let generation = 0;
const listeners = new Set<() => void>();

function settle(next: VenueMatrixRead): void {
  current = next;
  for (const listener of [...listeners]) {
    listener();
  }
}

/** The workstation's current read of the matrix. */
export function venueCapabilityMatrixRead(): VenueMatrixRead {
  return current;
}

/** Call `listener` whenever the current read changes. Returns the unsubscribe. */
export function subscribeVenueCapabilityMatrix(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Read the matrix from the engine and make it the current read. A refused,
 * failed or malformed read leaves `failed`. An answer that arrives after a
 * newer load or a forget is dropped.
 */
export async function loadVenueCapabilityMatrix(
  fetchImpl: typeof fetch = fetch,
): Promise<VenueMatrixRead> {
  const mine = ++generation;
  let next: VenueMatrixRead;
  try {
    next = { state: "read", matrix: await fetchVenueCapabilityMatrix(fetchImpl) };
  } catch {
    next = FAILED;
  }
  if (mine === generation) {
    settle(next);
  }
  return next;
}

/** Drop the current read, as when a new session may face another engine build. */
export function forgetVenueCapabilityMatrix(): void {
  generation += 1;
  settle(UNREAD);
}

/**
 * The venues the engine's matrix marks qualified for live, this build's order
 * first (Kraken first). None before a read and none when the read failed.
 */
export function qualifiedLiveVenues(read: VenueMatrixRead = current): readonly string[] {
  if (read.state !== "read") {
    return [];
  }
  const held = read.matrix.venues.filter((record) => record.live.qualified).map((record) => record.venue);
  const known: readonly string[] = QUALIFIED_LIVE_VENUES;
  return [...known.filter((id) => held.includes(id)), ...held.filter((id) => !known.includes(id)).sort()];
}
