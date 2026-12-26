import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";
import { answer, openExample, serve } from "./pairStudyFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const REASON = "the market cannot trade at the reference time, the capture is dated after it, " +
  "or its market record or book was read before the market opened";

it("says in words that a capture read before its market opened is not current", async () => {
  const body = answer("candidates");
  const pair = body.candidates[0] as Record<string, unknown>;
  // The shortlist's answer when the Polymarket market record or book was read before that market opened.
  (pair.quotes as Record<string, unknown>).polymarket = { status: "ineligible" };
  pair.blocked = ["unverified_frame"];
  serve({ candidates: [body] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  const polymarket = screen.getByRole("region", { name: "Polymarket terms" }).textContent!;
  expect(polymarket).toContain(`Capture not current: ${REASON}. None of these terms are checked.`);
  expect(polymarket).toContain(`No quotes: ${REASON}.`);
  expect(document.body.textContent).toContain("A capture is missing or not current.");
  expect(document.body.textContent).not.toContain("ineligible");
  expect(screen.queryByRole("button", { name: "Simulate pair" })).toBeNull();
});
