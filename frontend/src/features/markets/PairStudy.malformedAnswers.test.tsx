import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";
import { answer, KALSHI, openExample, serve, UNREADABLE } from "./pairStudyFake";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

type Shortlist = ReturnType<typeof answer<"candidates">>;
type Change = (body: Shortlist) => void;
const first = (body: Shortlist) => body.candidates[0] as Record<string, unknown> & Shortlist["candidates"][0];
const quote = (body: Shortlist, venue: "kalshi" | "polymarket", side: "yes" | "no") =>
  (first(body).quotes as unknown as Record<string, Record<string, Record<string, unknown>>>)[venue][side];

it.each<[string, "candidates" | "approved", Change]>([
  ["calls an unapproved pair the same bet", "candidates", body => { first(body).orientation = "same"; }],
  ["calls a pair with a stale capture the same bet", "approved", body => {
    (first(body).quotes as Record<string, unknown>).kalshi = { status: "stale" };
  }],
  ["approves a pair it also blocks", "approved", body => {
    (first(body).quotes as Record<string, unknown>).kalshi = { status: "stale" };
    first(body).blocked = ["unverified_frame"];
  }],
  ["names an orientation the shortlist never sends", "candidates", body => { first(body).orientation = "inverted"; }],
  ["prices a Polymarket order in USD", "candidates", body => { quote(body, "polymarket", "no").currency = "USD"; }],
  ["changes a declared side", "candidates", body => { first(body).declared_orientation.polymarket = "no"; }],
  ["adds a field", "candidates", body => { first(body).profit = "1"; }],
  ["prices one order inconsistently", "candidates", body => { quote(body, "polymarket", "no").cost = "2.07"; }],
  ["drops the fee terms behind a fee", "candidates", body => { quote(body, "kalshi", "yes").fee_schedule = null; }],
  ["names a market outside the batch", "candidates", body => { first(body).polymarket = "999"; }],
  ["counts the pairs wrongly", "candidates", body => { body.pairs_considered = 3; }],
])("shows nothing from a shortlist answer that %s", async (_, name, change) => {
  const body = answer(name);
  change(body);
  serve({ candidates: [body] });
  render(<PairStudy />);
  fireEvent.click(screen.getByRole("button", { name: "Compare two venues" }));
  fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
  expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
  expect(screen.queryByRole("button", { name: /^Review / })).toBeNull();
  expect(document.body.textContent).not.toContain("Same bet.");
});

it.each<[number, unknown, string, string]>([
  [401, { detail: "session required" }, "This page's session has ended. Reload the page and log in again.", "session required"],
  [403, {
    code: "remote_read_only", ok: false, effect: "refused",
    message: "Tailscale sessions are read-only. Change this in Settings from a local session on this computer.",
    detail: "Tailscale sessions are read-only. Change this in Settings from a local session on this computer.",
  }, "This Tailscale session is read-only, so it cannot run this research. Use a local session on this computer.", "Change this in Settings"],
  [403, { detail: "csrf required" }, "This page's session has ended. Reload the page, then try again.", "csrf required"],
  [409, { error: { code: "conflict", message: "Refresh the run and try again." } },
    "Something changed while Krellbot was working. Scan the snapshots again.", "Refresh the run"],
  [503, { error: { code: "unavailable", message: "Public market data is unavailable." } },
    "Krellbot is busy or unavailable. Try again shortly.", "Public market data"],
  [400, { error: { code: "invalid_candidates", message: "Check both sets of contracts and exclusions." } },
    "Krellbot could not read these snapshots. Compare the file with the example format.", "Check both sets"],
])("explains a %s refusal of the scan in plain words, never in the server's", async (status, body, words, raw) => {
  serve({ candidates: [Response.json(body, { status })] });
  render(<PairStudy />);
  fireEvent.click(screen.getByRole("button", { name: "Compare two venues" }));
  fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
  expect((await screen.findByRole("alert")).textContent).toBe(words);
  expect(document.body.textContent).not.toContain(raw);
  // The same batch can be scanned again.
  expect(screen.getByRole("button", { name: "Scan again" })).toBeTruthy();
});

it("explains an unreadable or absent scan answer in plain words", async () => {
  serve({ candidates: [new Response("<html>proxy error</html>", { status: 200 }), () => { throw new TypeError("Failed to fetch"); }] });
  render(<PairStudy />);
  fireEvent.click(screen.getByRole("button", { name: "Compare two venues" }));
  fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
  expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
  fireEvent.click(screen.getByRole("button", { name: "Scan again" }));
  expect((await screen.findByText(/did not answer/)).textContent).toBe(
    "Krellbot did not answer. Check that the workstation is running, then try again.");
  expect(document.body.textContent).not.toContain("proxy error");
  expect(document.body.textContent).not.toContain("Failed to fetch");
});

type Report = ReturnType<typeof answer<"study">>;
it.each<[string, (study: Report) => void]>([
  ["matches more than the smaller leg", study => { study.matched = "4"; study.unmatched.polymarket = "1"; }],
  ["leaves the wrong leg unmatched", study => { study.unmatched = { kalshi: "2", polymarket: "0" }; }],
  ["swaps the two currencies", study => { study.legs.kalshi.currency = "pUSD"; }],
  ["answers for another digest", study => { study.review_sha256 = "0".repeat(64); }],
  ["answers for another quantity", study => { study.requested = "6"; }],
  ["has levels that do not add up", study => { study.legs.polymarket.levels[0].quantity = "4"; }],
  ["calls a partial leg filled", study => { study.legs.kalshi.status = "filled"; }],
  ["names another basis", study => { study.basis = "unmatched"; }],
])("shows no study from an answer that %s", async (_, change) => {
  const study = answer("study");
  change(study);
  serve({ candidates: [answer("approved")], "paired-simulation": [study] });
  render(<PairStudy />);
  fireEvent.click(await openExample());
  fireEvent.click(screen.getByRole("button", { name: "Simulate pair" }));
  expect((await screen.findByRole("alert")).textContent).toBe(UNREADABLE);
  expect(screen.queryByRole("region", { name: "Paired simulation" })).toBeNull();
  expect(screen.getByRole("button", { name: `Review ${KALSHI} and 123` })).toBeTruthy();
});
