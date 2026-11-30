import { describe, expect, it } from "vitest";
import { NO_TIME, plainTime, plainTimeFromSeconds } from "./timeFormat";

// Every case pins its zone and its "now": nothing here reads the machine's zone or clock.
const NEW_YORK = "America/New_York";
const TOKYO = "Asia/Tokyo";
const NOW = Date.UTC(2026, 10, 30, 12, 0, 0);

describe("an engine time in plain local words", () => {
  it("shows the local month, day and clock, and the exact stamp as ISO for a title", () => {
    const shown = plainTime(Date.UTC(2026, 10, 29, 14, 31, 32), { timeZone: NEW_YORK, now: NOW });
    expect(shown).toEqual({
      text: "Nov 29, 9:31 AM",
      date: "Nov 29",
      clock: "9:31 AM",
      iso: "2026-11-29T14:31:32.000Z",
    });
  });

  it("shows the year only when it isn't the current one", () => {
    expect(plainTime(Date.UTC(2025, 2, 2, 5, 0, 0), { timeZone: NEW_YORK, now: NOW }).text).toBe(
      "Mar 2, 2025, 12:00 AM",
    );
    expect(plainTime(Date.UTC(2026, 2, 2, 5, 0, 0), { timeZone: NEW_YORK, now: NOW }).text).toBe(
      "Mar 2, 12:00 AM",
    );
  });

  it("reads the year in the viewer's zone, for the stamp and for now", () => {
    // 03:00 UTC on Jan 1, 2026 is still Dec 31, 2025 in New York, and already Jan 1 in Tokyo.
    const newYear = Date.UTC(2026, 0, 1, 3, 0, 0);
    expect(plainTime(newYear, { timeZone: NEW_YORK, now: NOW }).text).toBe("Dec 31, 2025, 10:00 PM");
    expect(plainTime(newYear, { timeZone: TOKYO, now: NOW }).text).toBe("Jan 1, 12:00 PM");
    // At 02:00 UTC on Jan 1, 2027 it is still 2026 in New York.
    const stillThisYear = Date.UTC(2027, 0, 1, 2, 0, 0);
    expect(plainTime(Date.UTC(2026, 6, 4, 16, 0, 0), { timeZone: NEW_YORK, now: stillThisYear }).text).toBe(
      "Jul 4, 12:00 PM",
    );
    expect(plainTime(Date.UTC(2026, 6, 4, 16, 0, 0), { timeZone: TOKYO, now: stillThisYear }).text).toBe(
      "Jul 5, 2026, 1:00 AM",
    );
  });

  it("follows daylight saving time in the viewer's zone", () => {
    expect(plainTime(Date.UTC(2026, 6, 1, 18, 5, 0), { timeZone: NEW_YORK, now: NOW }).clock).toBe("2:05 PM");
    expect(plainTime(Date.UTC(2026, 0, 15, 18, 5, 0), { timeZone: NEW_YORK, now: NOW }).clock).toBe("1:05 PM");
  });

  it("says midnight and noon as 12 AM and 12 PM", () => {
    expect(plainTime(Date.UTC(2026, 3, 1, 0, 0, 0), { timeZone: "UTC", now: NOW }).clock).toBe("12:00 AM");
    expect(plainTime(Date.UTC(2026, 3, 1, 12, 0, 0), { timeZone: "UTC", now: NOW }).clock).toBe("12:00 PM");
  });

  it("uses plain spaces only, so the text matches what a person types", () => {
    const { text } = plainTime(Date.UTC(2026, 3, 1, 15, 7, 0), { timeZone: "UTC", now: NOW });
    expect(text).toBe("Apr 1, 3:07 PM");
    expect(text).not.toMatch(/[  ]/);
  });

  it("uses the viewer's own zone and today's year by default", () => {
    const ms = Date.UTC(2026, 10, 29, 14, 31, 32);
    const own = Intl.DateTimeFormat().resolvedOptions().timeZone;
    expect(plainTime(ms).text).toBe(plainTime(ms, { timeZone: own, now: Date.now() }).text);
  });

  it("says a missing, zero or invalid stamp is unavailable, never a made-up date", () => {
    const none = { text: NO_TIME, date: "", clock: "", iso: null };
    for (const ms of [null, undefined, 0, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
      expect(plainTime(ms, { timeZone: "UTC", now: NOW })).toEqual(none);
    }
    // One past the widest Date range: no RangeError, no date.
    expect(plainTime(8_640_000_000_000_001, { timeZone: "UTC", now: NOW })).toEqual(none);
    expect(plainTime(-8_640_000_000_000_001, { timeZone: "UTC", now: NOW })).toEqual(none);
    expect(NO_TIME).toBe("—");
  });

  it("shows the widest valid dates with their real year, BC included", () => {
    expect(plainTime(8_640_000_000_000_000, { timeZone: "UTC", now: NOW })).toEqual({
      text: "Sep 13, 275760, 12:00 AM",
      date: "Sep 13, 275760",
      clock: "12:00 AM",
      iso: "+275760-09-13T00:00:00.000Z",
    });
    expect(plainTime(-8_640_000_000_000_000, { timeZone: "UTC", now: NOW }).text).toBe(
      "Apr 20, 271822 BC, 12:00 AM",
    );
  });

  it("never throws on an unusable 'now': it reads the current year from the real clock instead", () => {
    const ms = Date.UTC(2026, 10, 29, 14, 31, 32);
    const real = plainTime(ms, { timeZone: NEW_YORK });
    for (const now of [Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, 8_640_000_000_000_001]) {
      expect(plainTime(ms, { timeZone: NEW_YORK, now })).toEqual(real);
    }
  });

  it("reads a stamp in whole seconds the same way", () => {
    const seconds = Date.UTC(2026, 10, 29, 14, 31, 32) / 1000;
    expect(plainTimeFromSeconds(seconds, { timeZone: NEW_YORK, now: NOW })).toEqual(
      plainTime(seconds * 1000, { timeZone: NEW_YORK, now: NOW }),
    );
    expect(plainTimeFromSeconds(0, { timeZone: NEW_YORK, now: NOW }).text).toBe(NO_TIME);
    expect(plainTimeFromSeconds(null, { timeZone: NEW_YORK, now: NOW }).text).toBe(NO_TIME);
  });
});
