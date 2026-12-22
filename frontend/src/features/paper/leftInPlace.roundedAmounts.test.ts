/**
 * What a stopped run left in place reads like money (M39.41): the quantity
 * and the stop price show as sent up to 8 places, round only past 8, and a
 * nonzero value that rounds to zero reads "under 0.00000001". The exact
 * sentence is there for a `title` whenever the shown one differs. Fixture
 * numbers only, not market performance.
 */
import { describe, expect, it } from "vitest";
import { leftInPlaceSentence, leftInPlaceTitle } from "./leftInPlace";

describe("the left-in-place sentence", () => {
  it("shows a quantity and a stop with 8 places or fewer as sent, with no title", () => {
    const left = { asset: "ETH", qty: "0.16856", stop: "1634.10" };
    expect(leftInPlaceSentence(left)).toBe(
      "Left in place when you stopped this run: 0.16856 ETH, stop at 1634.10. This record alone cannot confirm whether exits are managed.",
    );
    expect(leftInPlaceTitle(left)).toBeUndefined();
  });

  it("reads dust as under 0.00000001, never 0, and keeps the exact sentence for the title", () => {
    const left = { asset: "ETH", qty: "0.000000004", stop: "1634.100000004" };
    expect(leftInPlaceSentence(left)).toBe(
      "Left in place when you stopped this run: under 0.00000001 ETH, stop at 1634.1. This record alone cannot confirm whether exits are managed.",
    );
    expect(leftInPlaceTitle(left)).toBe(
      "Left in place when you stopped this run: 0.000000004 ETH, stop at 1634.100000004. This record alone cannot confirm whether exits are managed.",
    );
  });
});
