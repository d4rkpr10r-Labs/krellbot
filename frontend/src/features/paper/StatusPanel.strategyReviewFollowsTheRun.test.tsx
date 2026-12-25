/**
 * The strategy review sits beside Why different? and belongs to the paper run
 * the status shows. It reads nothing until asked. Picking another run, or
 * starting a new run on the same market, closes an open review, and the
 * earlier run's late answer never appears. Every client is an in-memory fake.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { PaperArmDraftSummary, PaperClient, PaperCommandResult, PaperStatus, PaperStatusSelect } from "./client";
import { StatusPanel } from "./StatusPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const ETH = { venue: "coinbase", pair: "ETH-USD", pack: "j10-eth-breakout" };
const SOL = { venue: "kraken", pair: "SOLUSD", pack: "mode-dca" };
type Market = typeof ETH;

const pick = (select?: PaperStatusSelect): Market => (select?.pair === SOL.pair ? SOL : ETH);
const OK: PaperCommandResult = {
  schema_version: "1", code: "ok", ok: true, message: "ok", effect: "changed", revision_before: "a", revision_after: "b",
};
const ETH_DRAFT: PaperArmDraftSummary = {
  revision_id: "rev-eth", strategy_id: "strat-eth", state: "validated", runnable: true, label: "ETH range breakout",
  pair: "ETH-USD", timeframe: "1h", markets: [{ venue: ETH.venue, pair: ETH.pair }],
};
const LATE_ETH = {
  schema_version: "1", mode: "paper", venue: ETH.venue, pair: ETH.pair, status: "unavailable",
  unavailable: { code: "no_ticks_since_arm", message: "Late ETH answer.", refusal_code: null },
  pack_sha256: null, evidence: null, review_key: null, decisions: ["keep", "pause_entries", "retire"],
  commands: { pause_entries: "paper.pause_entries", retire: "paper.disarm" }, history: null,
  history_status: "unavailable", history_problem: { code: "review_revision_unknown", message: "x", path: null },
};

function client(): PaperClient {
  return {
    getStatus: vi.fn((select?: PaperStatusSelect) => {
      const m = pick(select);
      const status: PaperStatus = {
        schema_version: "1", armed: true, venue: m.venue, pair: m.pair, entries_paused: false, mode: "paper",
        pack_id: m.pack, armed_count: 2,
      };
      return Promise.resolve(status);
    }),
    getPosition: vi.fn((select?: PaperStatusSelect) => {
      const m = pick(select);
      return Promise.resolve({
        schema_version: "1", armed: true, venue: m.venue, pair: m.pair, mode: "paper", free_cash: "900",
        holdings: [], as_of_run: null,
      });
    }),
    pauseEntries: vi.fn().mockResolvedValue(OK),
    resumeEntries: vi.fn().mockResolvedValue(OK),
    disarm: vi.fn().mockResolvedValue(OK),
    listOwnedDrafts: vi.fn().mockResolvedValue([ETH_DRAFT]),
    arm: vi.fn().mockResolvedValue({ ...OK, code: "armed", message: "armed" }),
  };
}

/** Review fetches park until `answer` is called; every other request is refused. */
function holdReviews() {
  const held = { reviews: [] as string[], answer: (_body: object): void => undefined };
  vi.stubGlobal("fetch", (url: string) => {
    if (!url.startsWith("/api/v1/paper/strategy-review")) return Promise.resolve(new Response(null, { status: 404 }));
    held.reviews.push(url);
    return new Promise<Response>((resolve) => { held.answer = (body) => resolve(Response.json(body)); });
  });
  return held;
}

it("puts Review strategy right after Why different? and reads nothing until it is pressed", async () => {
  const reviews: string[] = [];
  vi.stubGlobal("fetch", (url: string) => {
    if (url.startsWith("/api/v1/paper/strategy-review")) reviews.push(url);
    return Promise.resolve(new Response(null, { status: 404 }));
  });
  render(<StatusPanel client={client()} select={{ venue: ETH.venue, pair: ETH.pair }} />);
  const compare = await screen.findByRole("button", { name: "Why different?" });
  const review = screen.getByRole("button", { name: "Review strategy" });
  expect(review.getAttribute("aria-expanded")).toBe("false");
  expect(compare.compareDocumentPosition(review) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const card = review.parentElement!;
  expect(card.querySelector("[role='status'], [aria-live]")).toBeNull();
  expect(reviews).toEqual([]);
});

it("closes an open review when the status shows another run and drops the earlier answer", async () => {
  const held = holdReviews();
  const { reviews } = held;
  const paper = client();
  const view = render(<StatusPanel client={paper} select={{ venue: ETH.venue, pair: ETH.pair }} />);
  fireEvent.click(await screen.findByRole("button", { name: "Review strategy" }));
  expect(await screen.findByText("Reading the review…")).toBeDefined();
  expect(reviews).toEqual(["/api/v1/paper/strategy-review?venue=coinbase&pair=ETH-USD"]);

  view.rerender(<StatusPanel client={paper} select={{ venue: SOL.venue, pair: SOL.pair }} />);
  await waitFor(() =>
    expect(screen.getByTestId("paper-status-pack").textContent).toBe(`${SOL.pack} on ${SOL.venue} ${SOL.pair}`),
  );
  expect(screen.getByRole("button", { name: "Review strategy" }).getAttribute("aria-expanded")).toBe("false");
  held.answer(LATE_ETH);
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(screen.queryByText(/Late ETH answer/)).toBeNull();
  expect(screen.queryByRole("region", { name: "Strategy review" })).toBeNull();
  expect(reviews).toHaveLength(1);
});

it("closes an open review when a new run starts on the same market and drops the earlier answer", async () => {
  const held = holdReviews();
  const paper = client();
  render(<StatusPanel client={paper} select={{ venue: ETH.venue, pair: ETH.pair }} />);
  fireEvent.click(await screen.findByRole("button", { name: "Review strategy" }));
  expect(await screen.findByText("Reading the review…")).toBeDefined();

  fireEvent.click(screen.getByTestId("paper-arm-another-disclosure-toggle"));
  const submit = (await screen.findByTestId("paper-arm-submit")) as HTMLButtonElement;
  await waitFor(() => expect(submit.disabled).toBe(false));
  fireEvent.click(submit);
  await waitFor(() => expect(paper.arm).toHaveBeenCalledTimes(1));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Review strategy" }).getAttribute("aria-expanded")).toBe("false"),
  );
  expect(screen.getByTestId("paper-status-pack").textContent).toBe(`${ETH.pack} on ${ETH.venue} ${ETH.pair}`);
  held.answer(LATE_ETH);
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(screen.queryByText(/Late ETH answer/)).toBeNull();
  expect(screen.queryByRole("region", { name: "Strategy review" })).toBeNull();
  expect(held.reviews).toHaveLength(1);
});
