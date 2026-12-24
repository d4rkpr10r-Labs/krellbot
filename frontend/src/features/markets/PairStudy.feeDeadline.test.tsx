import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";
import { answer, example, openExample, serve } from "./pairStudyFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

type Shortlist = ReturnType<typeof answer<"approved">>;
const ENDED = "the fee terms end at or before the reference time";
// A known Kalshi fee change 48 seconds after the example's reference time, 2026-12-03 00:00:12 UTC.
const CHANGE_MS = example.at_ms + 48_000;

const kalshiQuotes = (body: Shortlist) =>
  (body.candidates[0].quotes as unknown as Record<string, Record<string, Record<string, unknown>>>).kalshi;

// Each answer below is what the real routes send for the example with these fee terms.
it("keeps the current Kalshi charge before a known fee change and says when the terms change", async () => {
  const body = answer("approved");
  const quotes = kalshiQuotes(body);
  for (const [side, cost] of [["yes", "0.0052"], ["no", "0.0062"]] as const) {
    Object.assign(quotes[side], {
      fee: "0.0002", cost, fee_schedule: { fee_type: "quadratic", multiplier: "1", valid_until_ms: String(CHANGE_MS) },
    });
  }
  serve({ candidates: [body] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  const kalshi = screen.getByRole("region", { name: "Kalshi terms" }).textContent!;
  const change = "fee terms change at 2026-12-03 00:01:00 UTC";
  expect(kalshi).toContain(`YES · ask 0.5 USD · one order of 0.01 costs 0.0052 USD, fee 0.0002 USD · ${change}`);
  expect(kalshi).toContain(`NO · ask 0.6 USD · one order of 0.01 costs 0.0062 USD, fee 0.0002 USD · ${change}`);
  expect(kalshi).not.toContain("waived");
  expect(screen.queryByRole("alert")).toBeNull();
});

it("shows each Kalshi ask without a cost once the fee terms end, and leaves the review and Polymarket alone", async () => {
  const body = answer("approved");
  const quotes = kalshiQuotes(body);
  for (const side of ["yes", "no"] as const) {
    Object.assign(quotes[side], { status: "fees_expired", fee: null, cost: null, fee_schedule: null });
  }
  const study = answer("study");
  (study.legs as Record<string, unknown>).kalshi = { side: "yes", filled: "0", status: "fees_expired", debit: null, fee: null };
  Object.assign(study, { basis: "unmatched", matched: "0", unmatched: { kalshi: "0", polymarket: "5" } });
  const calls = serve({ candidates: [body], "paired-simulation": [study] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  const kalshi = screen.getByRole("region", { name: "Kalshi terms" }).textContent!;
  expect(kalshi).toContain(`YES · ask 0.5 USD · cost unknown: ${ENDED}`);
  expect(kalshi).toContain(`NO · ask 0.6 USD · cost unknown: ${ENDED}`);
  expect(kalshi).not.toContain("costs");
  expect(screen.getByRole("region", { name: "Polymarket terms" }).textContent)
    .toContain("one order of 5 costs 2.06 pUSD, fee 0.06 pUSD · fee rate 0.05");
  // Fee terms never decide whether the approved pair is the same bet.
  expect(document.body.textContent).toContain("Same bet.");

  fireEvent.click(screen.getByRole("button", { name: "Simulate pair" }));
  const result = await screen.findByRole("region", { name: "Paired simulation" });
  expect(JSON.parse(calls[1].body).at_ms).toBe(example.at_ms);
  expect(within(result).getByRole("heading", { level: 3 }).textContent).toBe("0 matched · 5 unmatched on Polymarket");
  const text = result.textContent!;
  expect(text).toContain(`Kalshi · YES · ${ENDED}0 of 5 filled in simulation · 0 unmatchedNo cost`);
  expect(text).toContain("Polymarket · NO · filled5 of 5 filled in simulation · 5 unmatchedCost 2.06 pUSD, fee 0.06 pUSD");
  expect(text).toContain("5 Polymarket contracts have no partner on Kalshi. They would stay exposed on their own.");
  expect(screen.queryByRole("alert")).toBeNull();
});
