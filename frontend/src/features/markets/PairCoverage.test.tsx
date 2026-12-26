import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";
import { answer, example, openExample, serve, UNREADABLE } from "./pairStudyFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

type Shortlist = ReturnType<typeof answer<"approved">>;
type Pair = Record<string, unknown> & { quotes: Record<"kalshi" | "polymarket", Record<string, unknown>> };
type Report = ReturnType<typeof answer<"study">>;
const empty = { status: "no_depth" };
const NO_ASKS = "Not shown to be the same bet. These exact terms are approved, but neither direction has a quoted ask " +
  "on both venues.";
const CAUTION = /^No quoted opposing asks:/;

/** A recorded shortlist with its first pair edited. By default Polymarket has no asks, so nothing can pair. */
function shortlist(name: "candidates" | "approved", edit: (pair: Pair) => void = pair => {
  pair.quotes.polymarket = { status: "current", yes: empty, no: empty };
  Object.assign(pair, { equivalent: false, orientation: "unknown" });
}) {
  const body: Shortlist = answer(name);
  edit(body.candidates[0] as unknown as Pair);
  return body;
}

/** An edit that leaves no direction with a usable ask on both venues, answered as the shortlist would answer it. */
function withheld(edit: (pair: Pair) => void) {
  return (pair: Pair) => {
    edit(pair);
    Object.assign(pair, { equivalent: false, orientation: "unknown" });
  };
}

/** The recorded study with an empty Polymarket book: three Kalshi contracts fill and none has a partner. */
function oneLeg(): Report {
  const study = answer("study");
  (study.legs as unknown as Record<string, unknown>).polymarket =
    { side: "no", filled: "0", status: "no_depth", debit: null, fee: null };
  Object.assign(study, { matched: "0", basis: "unmatched", unmatched: { kalshi: "3", polymarket: "0" } });
  return study;
}

it("keeps the review apart from books with no usable opposing asks and still studies the one leg", async () => {
  const calls = serve({ candidates: [shortlist("approved")], "paired-simulation": [oneLeg()] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  const page = document.body.textContent!;
  expect(page).toContain(NO_ASKS);
  expect(page).not.toContain("Same bet.");
  expect(screen.getByText(CAUTION).textContent).toBe("No quoted opposing asks: neither direction has a quoted ask on " +
    "both venues. Approval cannot supply a price. A study of an approved pair still shows what each leg would fill, " +
    "if anything, and what would stay unmatched.");
  // The local decision stands. There is nothing to approve again, and it can still be revoked.
  expect(screen.queryByRole("button", { name: "Approve exact terms…" })).toBeNull();
  expect(screen.getByRole("button", { name: "Reject and revoke this pair" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Simulate pair" }));
  const result = await screen.findByRole("region", { name: "Paired simulation" });
  expect(JSON.parse(calls[1].body).observations).toEqual({ kalshi: example.kalshi[0].frame, polymarket: example.polymarket[0].frame });
  expect(within(result).getByRole("heading", { level: 3 }).textContent).toBe("0 matched · 3 unmatched on Kalshi");
  expect(result.textContent).toContain("Polymarket · NO · nothing to fill");
  expect(result.textContent).toContain("3 Kalshi contracts have no partner on Polymarket. They would stay exposed on their own.");
});

it.each<[string, (pair: Pair) => void]>([
  // Kalshi YES and Polymarket YES are the same outcome, so buying both is not a pair.
  ["only the same outcome has an ask on both venues", pair => {
    pair.quotes.kalshi.no = empty;
    pair.quotes.polymarket.no = empty;
  }],
  ["the asks Polymarket records are refused as crossed or malformed", pair => {
    pair.quotes.polymarket = { status: "current", yes: { status: "crossed" }, no: { status: "invalid_depth" } };
  }],
  ["Kalshi's minimum order breaks its own step", pair => {
    pair.quotes.kalshi = { status: "current", yes: { status: "quantity_rule" }, no: { status: "quantity_rule" } };
  }],
])("says an approved pair is not the same bet when %s, and still offers the study", async (_, edit) => {
  serve({ candidates: [shortlist("approved", withheld(edit))] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  expect(document.body.textContent).toContain(NO_ASKS);
  expect(screen.getByText(CAUTION)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Simulate pair" })).toBeTruthy();
});

it("warns before approval that approving cannot supply a missing price, and leaves the approval available", async () => {
  serve({ candidates: [shortlist("candidates")] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  expect(screen.getByText(CAUTION)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Approve exact terms…" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Simulate pair" })).toBeNull();
});

it("gives no ask caution for an unreviewed pair whose asks oppose", async () => {
  serve({ candidates: [answer("candidates")] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  expect(document.body.textContent).toContain("Not shown to be the same bet. Approve the exact terms first.");
  expect(screen.getByRole("button", { name: "Approve exact terms…" })).toBeTruthy();
  expect(screen.queryByText(CAUTION)).toBeNull();
});

it.each(["stale", "missing"])("names a %s capture and gives no ask caution, since its asks are unknown", async status => {
  serve({ candidates: [shortlist("approved", pair => {
    pair.quotes.polymarket = { status };
    Object.assign(pair, { blocked: ["unverified_frame"], equivalent: false, orientation: "unknown" });
  })] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  expect(document.body.textContent).toContain(
    "Not shown to be the same bet. These exact terms are approved, but a capture is missing or not current.");
  expect(screen.queryByText(CAUTION)).toBeNull();
  expect(screen.queryByRole("button", { name: "Simulate pair" })).toBeNull();
});

it("calls a pair the same bet when one direction has an ask on each venue", async () => {
  // Kalshi YES has no Polymarket NO to pair with, but Kalshi NO and Polymarket YES both have asks.
  serve({ candidates: [shortlist("approved", pair => { pair.quotes.polymarket.no = empty; })] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  expect(document.body.textContent).toContain("Same bet. These exact terms are approved, both captures are current " +
    "and one direction has a quoted ask on each venue.");
  expect(screen.queryByText(CAUTION)).toBeNull();
  expect(screen.getByRole("button", { name: "Simulate pair" })).toBeTruthy();
});

it.each<[string, "candidates" | "approved", (pair: Pair) => void]>([
  ["calls a pair with no opposing asks the same bet", "approved", pair => {
    pair.quotes.polymarket = { status: "current", yes: empty, no: empty };
  }],
  ["calls a pair with asks only on the same outcome the same bet", "approved", pair => {
    pair.quotes.kalshi.no = empty;
    pair.quotes.polymarket.no = empty;
  }],
  ["withholds the same bet from a pair with one opposing direction", "approved", pair => {
    pair.quotes.polymarket.no = empty;
    Object.assign(pair, { equivalent: false, orientation: "unknown" });
  }],
])("shows nothing from a shortlist answer that %s", async (_, name, edit) => {
  serve({ candidates: [shortlist(name, edit)] });
  render(<PairStudy />);
  fireEvent.click(screen.getByRole("button", { name: "Compare two venues" }));
  fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
  expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
  expect(screen.queryByRole("button", { name: /^Review / })).toBeNull();
  expect(document.body.textContent).not.toContain("Same bet.");
});

it.each<[string, (study: Report) => void]>([
  ["matches the leg that has no partner", study => { Object.assign(study, { matched: "3", basis: "recorded_depth" }); }],
  ["drops the unmatched leg", study => { study.unmatched = { kalshi: "0", polymarket: "0" }; }],
  ["claims recorded depth without a match", study => { study.basis = "recorded_depth"; }],
  ["matches a negative quantity", study => { study.matched = "-1"; }],
])("shows no one-leg study from an answer that %s", async (_, change) => {
  const study = oneLeg();
  change(study);
  serve({ candidates: [shortlist("approved")], "paired-simulation": [study] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  fireEvent.click(screen.getByRole("button", { name: "Simulate pair" }));
  expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
  expect(screen.queryByRole("region", { name: "Paired simulation" })).toBeNull();
});
