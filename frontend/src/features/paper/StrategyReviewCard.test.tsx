// The viewer's zone is pinned, so a local time never reads the same as the UTC one beside it.
process.env.TZ = "America/New_York";

import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StrategyReviewCard } from "./StrategyReviewCard";

// The strategy review card (M35.5) against the review API's contract:
// `GET` and `POST /api/v1/paper/strategy-review`. Every figure here is a
// fixture, never market performance.

vi.mock("../../session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../session")>()),
  getCsrf: () => "session-token",
}));

const market = { venue: "coinbase", pair: "ETH-USD" };
const ROUTE = "/api/v1/paper/strategy-review";
const PACK = "b".repeat(64);
const KEY = "a".repeat(64);
const RUN = "c".repeat(64);
const NOT_CONFIRMED =
  "Krellbot couldn't confirm the decision was saved. Read the review again: if it isn't under Decisions, record it again.";

type Body = Record<string, unknown>;

function evidence(over: Body = {}): Body {
  return {
    venue: "coinbase",
    pair: "ETH-USD",
    pack_sha256: PACK,
    pack_file_sha256: "d".repeat(64),
    arm_id: "arm-1",
    armed_at_ts: 1_766_000_000,
    data_manifest_sha256: "e".repeat(64),
    run_id: RUN,
    receipt_sha256: "f".repeat(64),
    expected: {
      from: "2025-12-01",
      to: "2025-12-31",
      same_dataset: true,
      trade_count: 4,
      total_return_pct: 2.345,
      max_drawdown_pct: 1.5,
    },
    expected_reason: null,
    observed: { match: 20, signal_gated: 0, signal_without_fill: 0, bar_missing: 0, decision_differs: 1, unknown: 3 },
    window: { from_bar_ms: 1_766_000_000_000, to_bar_ms: 1_766_082_800_000, paper_ticks: 24 },
    ...over,
  };
}

function review(over: Body = {}): Body {
  return {
    schema_version: "1",
    mode: "paper",
    basis: "paper evidence and backtest",
    label: "Paper evidence and backtest, simulated.",
    venue: "coinbase",
    pair: "ETH-USD",
    status: "compared",
    unavailable: null,
    pack_sha256: PACK,
    evidence: evidence(),
    review_key: KEY,
    decisions: ["keep", "pause_entries", "retire"],
    commands: { pause_entries: "paper.pause_entries", retire: "paper.disarm" },
    effect: "Recording a decision only adds it to this log. It does not pause, retire, arm or change the paper run.",
    history: [],
    history_status: "complete",
    history_problem: null,
    ...over,
  };
}

function entry(decision: string, reason: string, over: Body = {}): Body {
  return { version: 1, recorded_ms: 1_766_090_000_000, decision, reason, review_key: KEY, evidence: evidence(), ...over };
}

const UNAVAILABLE = {
  status: "unavailable",
  unavailable: {
    code: "no_covering_dataset",
    message: "No dataset covers every bar this paper run was due to evaluate.",
    refusal_code: null,
  },
  evidence: null,
  review_key: null,
};

function stubFetch(...answers: Array<Response | Error | Promise<Response>>) {
  const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => {
    const next = answers.shift();
    if (next === undefined) throw new Error("no answer queued");
    if (next instanceof Error) throw next;
    return next;
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

async function openCard() {
  render(<StrategyReviewCard {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Review strategy" }));
  const card = screen.getByRole("region", { name: "Strategy review" });
  await within(card).findByRole("button", { name: "Read again" });
  return card;
}

function typeReason(card: HTMLElement, text: string) {
  fireEvent.change(within(card).getByRole("textbox", { name: "Reason" }), { target: { value: text } });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("leaves the paper operation status clear and asks nothing until a review is requested", () => {
  const fetcher = stubFetch();
  render(<StrategyReviewCard {...market} />);
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.getByRole("button", { name: "Review strategy" }).getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByRole("region", { name: "Strategy review" })).toBeNull();
  expect(fetcher).not.toHaveBeenCalled();
});

it("shows the backtest and the paper run since it started apart, with no statistical test applied", async () => {
  const other = evidence({ expected: { ...(evidence().expected as Body), same_dataset: false } });
  const fetcher = stubFetch(Response.json(review({ evidence: other })));
  const card = await openCard();
  expect(fetcher.mock.calls[0][0]).toBe(`${ROUTE}?venue=coinbase&pair=ETH-USD`);
  expect(fetcher.mock.calls[0][1]).toMatchObject({ method: "GET", credentials: "same-origin", cache: "no-store" });
  expect(card.textContent).toContain("No statistical test applied.");
  expect(card.textContent).toContain("never market performance");
  const expected = within(card).getByRole("heading", { name: "Expected · backtest" }).parentElement!;
  const observed = within(card).getByRole("heading", { name: "Observed · paper run since it started" }).parentElement!;
  expect(expected.textContent).toContain("2025-12-01 to 2025-12-31");
  expect(expected.textContent).toContain("Trades4");
  expect(expected.textContent).toContain("Return2.34%");
  expect(expected.textContent).toContain("Max drawdown1.50%");
  expect(expected.textContent).toContain("Other data: this backtest didn't use the candles the paper run is compared on.");
  expect(expected.textContent).toContain(`Linked backtest ${RUN.slice(0, 12)}…`);
  expect(expected.textContent).not.toContain("Same decision");
  expect(observed.textContent).toContain("24 paper ticks");
  // Bar times read in UTC, like the backtest's days beside them.
  expect(observed.textContent).toContain("Bars (UTC) ");
  const [from, to] = observed.querySelectorAll("time");
  expect(from.getAttribute("dateTime")).toBe("2025-12-17T19:33:20.000Z");
  expect(from.textContent).toMatch(/^Dec 17(, 2025)?, 7:33 PM$/);
  expect(to.textContent).toMatch(/^Dec 18(, 2025)?, 6:33 PM$/);
  expect(observed.textContent).toContain("Same decision20");
  expect(observed.textContent).toContain("Unknown3");
  expect(observed.textContent).not.toContain("2.34%");
  expect(observed.querySelectorAll("time")).toHaveLength(2);
  expect(card.textContent).toContain("None recorded yet.");
  expect(within(card).getByRole("button", { name: "Record keep" })).toHaveProperty("disabled", true);
});

it("records one decision with the session token, sends the reason only in the body and leaves the run alone", async () => {
  const recorded = entry("pause_entries", "Check fees first.");
  const fetcher = stubFetch(
    Response.json(review()),
    Response.json({ ...review({ history: [recorded] }), appended: true }),
  );
  const card = await openCard();
  typeReason(card, "  Check fees first.  ");
  expect(card.textContent).toContain("It doesn't pause, stop or change this paper run.");
  fireEvent.click(within(card).getByRole("button", { name: "Record pause new buys" }));
  await within(card).findByText("Decision recorded. The paper run is unchanged.");
  expect(fetcher).toHaveBeenCalledTimes(2);
  const [url, init] = fetcher.mock.calls[1];
  expect(url).toBe(ROUTE);
  expect(init).toMatchObject({ method: "POST", credentials: "same-origin", cache: "no-store" });
  expect((init!.headers as Record<string, string>)["X-Krellbot-CSRF"]).toBe("session-token");
  expect(JSON.parse(init!.body as string)).toEqual({
    venue: "coinbase",
    pair: "ETH-USD",
    review_key: KEY,
    decision: "pause_entries",
    reason: "Check fees first.",
  });
  for (const [sent] of fetcher.mock.calls) expect(sent).not.toContain("fees");
  const decisions = within(card).getByRole("heading", { name: "Decisions" }).parentElement!;
  expect(decisions.textContent).toContain("Recorded: pause new buys");
  expect(decisions.textContent).toContain("Check fees first.");
  expect(decisions.textContent).toContain("Then: paper matched its replay on 20 of 24 bars · backtest return 2.34%");
  const reason = within(card).getByRole("textbox", { name: "Reason" });
  expect(reason).toHaveProperty("value", "");
  expect(document.activeElement).toBe(reason);
});

it("says the same decision sent again was already recorded", async () => {
  const kept = entry("keep", "Holding.");
  stubFetch(Response.json(review({ history: [kept] })), Response.json({ ...review({ history: [kept] }), appended: false }));
  const card = await openCard();
  typeReason(card, "Holding.");
  fireEvent.click(within(card).getByRole("button", { name: "Record keep" }));
  await within(card).findByText("That decision was already the last one recorded. Nothing was added.");
  expect(within(card).getAllByText("Holding.")).toHaveLength(1);
});

it("says in plain words why the backtest figures are unknown, even when a backtest is linked", async () => {
  const linked = evidence({ expected: null, expected_reason: "no_stored_trace", receipt_sha256: null });
  stubFetch(Response.json(review({ evidence: linked, history: [entry("keep", "Fine.", { evidence: linked })] })));
  const card = await openCard();
  const expected = within(card).getByRole("heading", { name: "Expected · backtest" }).parentElement!;
  expect(expected.textContent).toContain("Figures unknown. The linked backtest's result wasn't kept.");
  expect(expected.textContent).toContain(`Linked backtest ${RUN.slice(0, 12)}…`);
  expect(expected.textContent).not.toContain("%");
  expect(card.textContent).toContain("backtest figures unknown");
});

it("shows the history and the comparison's reason, and offers no decision, while the comparison cannot run", async () => {
  stubFetch(Response.json(review({ ...UNAVAILABLE, history: [entry("retire", "Too many gaps.")] })));
  const card = await openCard();
  expect(card.textContent).toContain("Comparison unavailable");
  expect(card.textContent).toContain("No dataset covers every bar this paper run was due to evaluate.");
  expect(card.textContent).toContain("No decision can be recorded until the comparison works again.");
  expect(card.textContent).toContain("Too many gaps.");
  expect(within(card).queryByRole("textbox", { name: "Reason" })).toBeNull();
  expect(within(card).queryByRole("button", { name: /^Record/ })).toBeNull();
  expect(within(card).queryByRole("heading", { name: "Expected · backtest" })).toBeNull();
});

it.each([
  ["full", [entry("keep", "Holding.")], "The review log is full, so no decision can be added."],
  ["damaged", [entry("keep", "Holding.")], "1 line(s) of the review log cannot be read."],
  ["unreadable", null, "The review log cannot be read, so it is not shown and no decision can be added."],
  ["unavailable", null, "The armed pack file changed or cannot be read."],
])("shows a %s log's message and offers no decision", async (status, history, message) => {
  const problem = { code: `review_log_${status}`, message, path: status === "unavailable" ? null : "strategy-reviews/x.jsonl" };
  stubFetch(Response.json(review({ history, history_status: status, history_problem: problem })));
  const card = await openCard();
  expect(card.textContent).toContain(message);
  expect(card.textContent).toContain(history ? "Holding." : "Decisions");
  expect(within(card).queryByRole("textbox", { name: "Reason" })).toBeNull();
  expect(within(card).queryByRole("button", { name: /^Record/ })).toBeNull();
});

it("hides recording after the evidence changed until the review is read again, keeping the typed reason", async () => {
  const changed = "What the comparison shows changed since the review was read. Read it again before deciding.";
  stubFetch(
    Response.json(review()),
    Response.json({ schema_version: "1", code: "review_changed", message: changed }, { status: 409 }),
    Response.json(review({ review_key: "9".repeat(64) })),
  );
  const card = await openCard();
  typeReason(card, "Retire it.");
  fireEvent.click(within(card).getByRole("button", { name: "Record retire" }));
  const alert = await within(card).findByRole("alert");
  expect(alert.textContent).toBe(changed);
  expect(document.activeElement).toBe(alert);
  expect(within(card).queryByRole("button", { name: /^Record/ })).toBeNull();
  fireEvent.click(within(card).getByRole("button", { name: "Read again" }));
  await within(card).findByRole("button", { name: "Record retire" });
  expect(within(card).queryByRole("alert")).toBeNull();
  expect(within(card).getByRole("textbox", { name: "Reason" })).toHaveProperty("value", "Retire it.");
});

it("keeps the form when another decision is being recorded or the reason is refused", async () => {
  const busy = "Another decision is being recorded. Try again in a moment.";
  const refused = "The reason looks like a private key or a license key. Keep keys out of the review log.";
  stubFetch(
    Response.json(review()),
    Response.json({ schema_version: "1", code: "review_busy", message: busy }, { status: 409 }),
    Response.json({ schema_version: "1", code: "review_reason_refused", message: refused }, { status: 400 }),
  );
  const card = await openCard();
  typeReason(card, "Keep it.");
  const keep = within(card).getByRole("button", { name: "Record keep" });
  fireEvent.click(keep);
  expect((await within(card).findByRole("alert")).textContent).toBe(busy);
  expect(within(card).getByRole("button", { name: "Record keep" })).toHaveProperty("disabled", false);
  fireEvent.click(within(card).getByRole("button", { name: "Record keep" }));
  await within(card).findByText(refused);
  const reason = within(card).getByRole("textbox", { name: "Reason" });
  expect(document.activeElement).toBe(reason);
  expect(reason.getAttribute("aria-invalid")).toBe("true");
  expect(reason).toHaveProperty("value", "Keep it.");
});

it.each([
  ["no answer", () => new TypeError("Failed to fetch")],
  ["a server error", () => Response.json({ schema_version: "1", code: "review_unavailable", message: "x" }, { status: 500 })],
  ["an answer without the decision", () => Response.json({ ...review({ history: [entry("keep", "Other.")] }), appended: true })],
  ["an answer with another reason", () => Response.json({ ...review({ history: [entry("retire", "Other.")] }), appended: true })],
  [
    "an answer on other evidence",
    () => Response.json({ ...review({ review_key: "9".repeat(64), history: [entry("retire", "Done with it.")] }), appended: true }),
  ],
  [
    "an answer whose last decision rested on other evidence",
    () => Response.json({ ...review({ history: [entry("retire", "Done with it.", { review_key: "9".repeat(64) })] }), appended: true }),
  ],
  [
    "an answer that doesn't say whether it added the decision",
    () => Response.json({ ...review({ history: [entry("retire", "Done with it.")] }), appended: "true" }),
  ],
])("asks to read the history again before a retry after %s", async (_name, interrupted) => {
  const saved = entry("retire", "Done with it.");
  stubFetch(Response.json(review()), interrupted(), Response.json(review({ history: [saved] })));
  const card = await openCard();
  typeReason(card, "Done with it.");
  fireEvent.click(within(card).getByRole("button", { name: "Record retire" }));
  const alert = await within(card).findByRole("alert");
  expect(alert.textContent).toBe(NOT_CONFIRMED);
  expect(document.activeElement).toBe(alert);
  expect(within(card).queryByRole("button", { name: /^Record/ })).toBeNull();
  expect(alert.textContent).not.toContain("Done with it.");
  fireEvent.click(within(card).getByRole("button", { name: "Read again" }));
  await within(card).findByText("Done with it.");
  expect(within(card).getByRole("textbox", { name: "Reason" })).toHaveProperty("value", "Done with it.");
});

it("words the session refusals as the other cards do", async () => {
  stubFetch(
    Response.json(review()),
    Response.json({ detail: "x", code: "remote_read_only", message: "y" }, { status: 403 }),
  );
  const card = await openCard();
  typeReason(card, "Keep.");
  fireEvent.click(within(card).getByRole("button", { name: "Record keep" }));
  expect((await within(card).findByRole("alert")).textContent).toBe(
    "This Tailscale session is read-only, so it can't record a decision. Use a local session on this computer.",
  );
});

it.each([
  ["another market", review({ pair: "BTC-USD" })],
  ["a compared review without evidence", review({ evidence: null })],
  ["figures without a linked run", review({ evidence: evidence({ run_id: null }) })],
  ["a missing history on a complete log", review({ history: null })],
  ["a full log without its message", review({ history_status: "full" })],
  ["a decision from another market", review({ history: [entry("keep", "Fine.", { evidence: evidence({ venue: "kraken" }) })] })],
  ["an unknown decision", review({ history: [entry("double_down", "Fine.")] })],
])("draws nothing from %s", async (_name, body) => {
  stubFetch(Response.json(body));
  const card = await openCard();
  expect(within(card).getByRole("alert").textContent).toBe(
    "Krellbot sent a reply this page can't read, so the review isn't shown. Try again.",
  );
  expect(within(card).queryByRole("heading", { name: "Decisions" })).toBeNull();
});

it("shows the review when only fields it never shows have changed", async () => {
  const drifted = evidence({ pack_file_sha256: "next", data_manifest_sha256: null, arm_id: 7, armed_at_ts: "soon", receipt_sha256: 1 });
  stubFetch(
    Response.json(
      review({
        decisions: ["keep"],
        commands: null,
        review_key: "key:2",
        evidence: drifted,
        history: [entry("keep", "Holding.", { version: 2, review_key: 7, evidence: drifted })],
        history_problem: { code: "note" },
      }),
    ),
  );
  const card = await openCard();
  expect(within(card).queryByRole("alert")).toBeNull();
  expect(card.textContent).toContain("Same decision20");
  expect(card.textContent).toContain("Holding.");
  expect(within(card).getByRole("button", { name: "Record keep" })).toBeTruthy();
});

it("lists the decisions newest first, each as a decision recorded, not an action taken", async () => {
  const later = entry("pause_entries", "Fees rose.", { recorded_ms: 1_766_100_000_000 });
  stubFetch(Response.json(review({ history: [entry("keep", "First look."), later] })));
  const card = await openCard();
  const items = within(card).getAllByRole("listitem");
  expect(items).toHaveLength(2);
  expect(items[0].textContent).toContain("Recorded: pause new buys");
  expect(items[0].textContent).toContain("Fees rose.");
  expect(items[1].textContent).toContain("Recorded: keep");
  expect(items[1].textContent).toContain("First look.");
});

it("sends one decision when its button is pressed again while it is on its way", async () => {
  let answer: (response: Response) => void = () => {};
  const fetcher = stubFetch(Response.json(review()), new Promise<Response>((resolve) => (answer = resolve)));
  const card = await openCard();
  typeReason(card, "Keep.");
  const keep = within(card).getByRole("button", { name: "Record keep" });
  fireEvent.click(keep);
  fireEvent.click(keep);
  fireEvent.click(within(card).getByRole("button", { name: "Record retire" }));
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => answer(Response.json({ ...review({ history: [entry("keep", "Keep.")] }), appended: true })));
  await within(card).findByText("Decision recorded. The paper run is unchanged.");
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it("confirms a decision whose reason ends in white space the server strips", async () => {
  const fetcher = stubFetch(
    Response.json(review()),
    Response.json({ ...review({ history: [entry("keep", "Holding.")] }), appended: true }),
  );
  const card = await openCard();
  typeReason(card, "Holding.\u0085\u001f ");
  fireEvent.click(within(card).getByRole("button", { name: "Record keep" }));
  await within(card).findByText("Decision recorded. The paper run is unchanged.");
  expect(JSON.parse(fetcher.mock.calls[1][1]!.body as string).reason).toBe("Holding.");
});

it("says plainly when Krellbot doesn't answer the read", async () => {
  stubFetch(new TypeError("Failed to fetch"));
  const card = await openCard();
  expect(within(card).getByRole("alert").textContent).toBe(
    "Krellbot didn't answer. Check that it is still running, then try again.",
  );
});

it.each([
  [
    Response.json({ schema_version: "1", code: "review_changed", message: "The paper run changed while it was read. Read the review again." }, { status: 409 }),
    "The paper run changed while it was read. Read the review again.",
  ],
  [Response.json({ schema_version: "1", code: "no_paper_arm", message: "x" }, { status: 404 }), "This market has no paper run now."],
  [Response.json({ detail: "x" }, { status: 403 }), "This page's session has ended. Reload the page, then try again."],
  [Response.json({ schema_version: "1", code: "review_unavailable", message: "x" }, { status: 500 }), "Krellbot couldn't read this review. Try again."],
])("says why a read was refused (%#)", async (refusal, words) => {
  stubFetch(refusal);
  const card = await openCard();
  expect(within(card).getByRole("alert").textContent).toBe(words);
});

it("drops a review that answers after the card closed", async () => {
  let answer: (response: Response) => void = () => {};
  const fetcher = stubFetch(new Promise<Response>((resolve) => (answer = resolve)));
  render(<StrategyReviewCard {...market} />);
  const toggle = screen.getByRole("button", { name: "Review strategy" });
  fireEvent.click(toggle);
  expect(screen.getByText("Reading the review…")).toBeTruthy();
  fireEvent.click(toggle);
  const signal = fetcher.mock.calls[0][1]!.signal!;
  expect(signal.aborted).toBe(true);
  await act(async () => answer(Response.json(review({ history: [entry("keep", "Late.")] }))));
  expect(screen.queryByRole("region", { name: "Strategy review" })).toBeNull();
  expect(screen.queryByText("Late.")).toBeNull();
});

it("drops a read that answers after the card was closed and opened again", async () => {
  let first: (response: Response) => void = () => {};
  let second: (response: Response) => void = () => {};
  const fetcher = stubFetch(
    new Promise<Response>((resolve) => (first = resolve)),
    new Promise<Response>((resolve) => (second = resolve)),
  );
  render(<StrategyReviewCard {...market} />);
  const toggle = screen.getByRole("button", { name: "Review strategy" });
  fireEvent.click(toggle);
  fireEvent.click(toggle);
  fireEvent.click(toggle);
  expect(fetcher.mock.calls[0][1]!.signal!.aborted).toBe(true);
  // The first read answers while the second is still on its way.
  await act(async () => {
    first(Response.json(review({ history: [entry("keep", "Late.")] })));
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
  expect(screen.queryByText("Late.")).toBeNull();
  expect(screen.getByText("Reading the review…")).toBeTruthy();
  await act(async () => second(Response.json(review())));
  await screen.findByText("None recorded yet.");
  expect(screen.queryByText("Late.")).toBeNull();
});

it("keeps the card open while a decision is on its way and drops its answer once the card is gone", async () => {
  let answer: (response: Response) => void = () => {};
  const fetcher = stubFetch(Response.json(review()), new Promise<Response>((resolve) => (answer = resolve)));
  const card = await openCard();
  typeReason(card, "Keep.");
  fireEvent.click(within(card).getByRole("button", { name: "Record keep" }));
  const toggle = screen.getByRole("button", { name: "Review strategy" });
  expect(toggle.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(toggle);
  expect(screen.getByRole("region", { name: "Strategy review" })).toBeTruthy();
  expect(within(card).getByRole("button", { name: "Recording…" }).getAttribute("aria-disabled")).toBe("true");
  cleanup();
  expect(fetcher.mock.calls[1][1]!.signal!.aborted).toBe(true);
  await act(async () => answer(Response.json({ ...review({ history: [entry("keep", "Keep.")] }), appended: true })));
});
