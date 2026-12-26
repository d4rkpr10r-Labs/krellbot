/**
 * How a screen shows an engine time (M40.9).
 *
 * The person reads their own local time in plain words: "Nov 29, 2:31 PM",
 * with the year only when it isn't the current one ("Mar 2, 2025, 12:00 AM").
 * The year is read in the same zone as the clock, for the stamp and for now.
 * The exact stamp stays reachable as ISO 8601 UTC (`iso`), for a `title` and
 * a `<time dateTime>`; exports and copies keep the wire value.
 *
 * A missing, zero, non-finite or out-of-`Date`-range stamp reads "—": never
 * a made-up date (the engine never stamps the epoch itself), never a
 * RangeError. Only plain spaces are used, never the narrow no-break space
 * some ICU versions put before "AM".
 */

export const NO_TIME = "—";

export type TimeOptions = {
  /** The moment the current year is read from. Defaults to now, as does an unusable value. */
  now?: number;
  /** An IANA zone. Defaults to the viewer's own; tests pin one. */
  timeZone?: string;
  /** Show seconds too, "2:31:15 PM", where stamps can be seconds apart. */
  seconds?: boolean;
};

export type PlainTime = {
  /** "Nov 29, 2:31 PM", or "—" when there is no usable stamp. */
  text: string;
  /** "Nov 29", or "Mar 2, 2025" outside the current year; "" when unavailable. */
  date: string;
  /** "2:31 PM"; "" when unavailable. */
  clock: string;
  /** The exact stamp, "2026-11-29T14:31:32.000Z"; null when unavailable. */
  iso: string | null;
};

const UNAVAILABLE: PlainTime = { text: NO_TIME, date: "", clock: "", iso: null };

/** English like the rest of the workstation's copy; the zone is the viewer's. */
const FIELDS: Intl.DateTimeFormatOptions = {
  era: "short",
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
};

// One formatter per zone and precision, made on first use (so a test's zone,
// set after imports, is the one read).
const formatters = new Map<string, Intl.DateTimeFormat>();

function formatterFor(timeZone: string | undefined, seconds = false): Intl.DateTimeFormat {
  const key = `${timeZone ?? ""}|${seconds ? "s" : ""}`;
  let formatter = formatters.get(key);
  if (formatter === undefined) {
    const fields: Intl.DateTimeFormatOptions = seconds ? { ...FIELDS, second: "2-digit" } : FIELDS;
    formatter = new Intl.DateTimeFormat("en-US", { ...fields, timeZone });
    formatters.set(key, formatter);
  }
  return formatter;
}

type Parts = Partial<Record<Intl.DateTimeFormatPartTypes, string>>;

function partsOf(formatter: Intl.DateTimeFormat, date: Date): Parts {
  const parts: Parts = {};
  for (const part of formatter.formatToParts(date)) {
    parts[part.type] = part.value;
  }
  return parts;
}

/** "2026", or "271822 BC" before the common era. */
function yearOf(parts: Parts): string {
  const year = parts.year ?? "";
  return parts.era !== undefined && parts.era !== "AD" ? `${year} ${parts.era}` : year;
}

/** The moment the current year is read from: `now` when it is a usable date, else the real clock. */
function nowDate(now: number | undefined): Date {
  const date = new Date(typeof now === "number" && Number.isFinite(now) ? now : Date.now());
  return Number.isNaN(date.getTime()) ? new Date() : date;
}

/** A stamp in epoch milliseconds as plain local words, with its exact ISO stamp. */
export function plainTime(ms: number | null | undefined, options: TimeOptions = {}): PlainTime {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms === 0) {
    return UNAVAILABLE;
  }
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) {
    return UNAVAILABLE;
  }
  const formatter = formatterFor(options.timeZone, options.seconds);
  const parts = partsOf(formatter, date);
  const year = yearOf(parts);
  const currentYear = yearOf(partsOf(formatter, nowDate(options.now)));
  const day = `${parts.month ?? ""} ${parts.day ?? ""}`;
  const shownDate = year === currentYear ? day : `${day}, ${year}`;
  const second = options.seconds ? `:${parts.second ?? ""}` : "";
  const clock = `${parts.hour ?? ""}:${parts.minute ?? ""}${second} ${parts.dayPeriod ?? ""}`;
  return {
    text: `${shownDate}, ${clock}`,
    date: shownDate,
    clock,
    iso: date.toISOString(),
  };
}

/** A stamp in whole epoch seconds (the journal's and the alerts' unit). */
export function plainTimeFromSeconds(seconds: number | null | undefined, options: TimeOptions = {}): PlainTime {
  return typeof seconds === "number" ? plainTime(seconds * 1000, options) : UNAVAILABLE;
}
