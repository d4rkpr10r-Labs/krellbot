import { describe, expect, it } from "vitest";
import { summarizeAlertCode } from "./alertCodeLabel";

/** Why a restored home holds a live run, as the Operations alert says it. */
const RESTORED_HOME_CODES = [
  ["restore_unmatched", "Restored home: the exchange does not match the restored records"],
  [
    "restore_unprotected",
    "Restored home: the exchange says a restored run's buy filled, no stop from that run rests on this market, " +
      "and nothing from Krellbot protects what it bought. See Restored home in Operations.",
  ],
  ["restore_unconfirmed", "Restored home: waiting for you to confirm the account and records"],
  ["restore_unreadable", "Restored home: the restore record cannot be read"],
  ["restored_home_unconfirmed", "Restored home: waiting for you to confirm the account and records"],
] as const;

describe("restored home alert codes", () => {
  it.each(RESTORED_HOME_CODES)("says why %s holds the run", (code, label) => {
    const result = summarizeAlertCode(code);
    expect(result.label).toBe(label);
    expect(result.isKnown).toBe(true);
    expect(result.label).not.toMatch(/_/);
  });

  it.each(RESTORED_HOME_CODES)("never promises that %s clears by itself", (code) => {
    const { label } = summarizeAlertCode(code);
    expect(label).not.toMatch(/\byet\b/);
    expect(label).not.toMatch(/once the exchange answers/);
  });
});
