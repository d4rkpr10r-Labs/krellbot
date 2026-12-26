/**
 * A typed depth study can choose any of the pair's latest 64 recordings, listed on request (M-04b, ADR 0717):
 * in sequence order, each at the time it was recorded, with failed reads offered but not choosable. In-memory
 * fakes of the loopback API; synthetic amounts, never market data or performance.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { SpotBooks } from "./SpotBooks";

vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const AT = 1789999900000;
const market = { venue: "kraken", pair: "XXBTZUSD" };
const time = (sequence: number) => AT + 15000 * sequence - (sequence === 40 ? 35000 : 0);
const gaps: Record<number, string> = { 10: "provider_unavailable", 20: "read_failed", 30: "missed_interval" };
// Sequences 7 to 70: two failed reads, a missed interval, and a clock that stepped back 20 s at 40.
const listed = Array.from({ length: 64 }, (_, i) => i + 7).map((sequence) => ({
  sequence,
  observed_ms: time(sequence),
  gap: gaps[sequence] ?? null,
}));
const recent = [69, 70].map((sequence) => ({ sequence, source_sequence: null, observed_ms: time(sequence), gap: null }));
const list = (snapshots: unknown[] = listed, more: Record<string, unknown> = {}) =>
  Response.json({ schema_version: "1", ...market, snapshots, ...more });
const sha = "a".repeat(64);
const receipt = {
  schema_version: "1",
  ...market,
  sequence: 7,
  observed_ms: time(7),
  side: "buy",
  limit: null,
  status: "partial",
  fee: "0.802",
  fee_bps: 40,
  cash_delta: "-201.302",
  requested: "5",
  filled: "2",
  remaining: "3",
  unfilled_because: "end_of_recorded_depth",
  legs: [{ price: "100.25", quantity: "2", fee: "0.802" }],
  receipt_sha256: sha,
  book_sha256: sha,
  fill_model: { id: "depth_constrained", size: "observed_depth_only", version: 1 },
};
const UNLISTED = "Earlier snapshots couldn't be listed just now. Refresh the recording and try again.";

/** Opens the study of a watched pair whose recorder lists only its two newest snapshots. */
async function opened(...replies: (Response | Promise<Response>)[]) {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ schema_version: "1", items: [{ ...market, recent }] }));
  for (const reply of replies) fetch.mockResolvedValueOnce(reply);
  vi.stubGlobal("fetch", fetch);
  render(<SpotBooks />);
  fireEvent.click(screen.getByText("Spot order books"));
  fireEvent.click(await screen.findByText("Record watched pairs"));
  fireEvent.click(await screen.findByText("Simulate against recorded depth"));
  await screen.findByRole("option", { name: /^#70 / });
  return fetch;
}

const offered = () => [...(screen.getByLabelText("Book sequence") as HTMLSelectElement).options].slice(1);
const LISTED = "Listed the pair's latest 64 recordings, oldest first, at their recorded times.";
/** The polite live region beside the button: mounted empty, so each listing is announced once. */
const announced = () =>
  screen.getByRole("button", { name: "Show earlier snapshots" }).parentElement!.querySelector('[aria-live="polite"]');

async function showEarlier() {
  fireEvent.click(screen.getByRole("button", { name: "Show earlier snapshots" }));
  await act(async () => {});
}

it("lists the latest 64 recordings on request, each once, in sequence order and at the time it was recorded", async () => {
  const errors = vi.spyOn(console, "error");
  const fetch = await opened(list());
  expect(offered().map((option) => Number(option.value))).toEqual([69, 70]);
  expect([announced()?.textContent, announced()?.getAttribute("role")]).toEqual(["", null]);
  await showEarlier();

  const [url, init] = fetch.mock.calls[1];
  expect(url).toBe("/api/v1/paper/depth-fill/snapshots?venue=kraken&pair=XXBTZUSD");
  expect(init).toMatchObject({ credentials: "same-origin", redirect: "error" });
  expect(init.method ?? "GET").toBe("GET");
  expect(announced()!.textContent).toBe(LISTED);
  const options = offered();
  expect(options.map((option) => Number(option.value))).toEqual(listed.map((row) => row.sequence));
  // Failed reads have no book; a missed interval keeps its own book.
  expect(options.filter((option) => option.disabled).map((option) => Number(option.value))).toEqual([10, 20]);
  // The clock stepped back at 40: it keeps its place and its own, earlier, time.
  const at = (sequence: number) => options.find((option) => option.value === String(sequence))!.textContent;
  expect(at(40)).toBe(`#40 · ${plainTime(time(40), { seconds: true }).text}`);
  expect(time(40)).toBeLessThan(time(39));
  expect(errors.mock.calls.flat().join(" ")).not.toMatch(/same key/);
});

it("estimates from a listed snapshot exactly as from one of the newest", async () => {
  const fetch = await opened(list(), Response.json(receipt));
  await showEarlier();
  fireEvent.change(screen.getByLabelText("Book sequence"), { target: { value: "7" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: "Simulate fill" }));

  expect(await screen.findByText(/2 of 5 would fill/)).toBeTruthy();
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({
    ...market,
    sequence: 7,
    side: "buy",
    quantity: "5",
    limit: null,
  });
});

it("says why a listed snapshot can be refused, including newer recordings moving it out of the latest 64", async () => {
  await opened(list(), Response.json({ code: "recorded_depth_unavailable" }, { status: 409 }));
  await showEarlier();
  fireEvent.change(screen.getByLabelText("Book sequence"), { target: { value: "7" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: "Simulate fill" }));

  expect((await screen.findByRole("alert")).textContent).toBe(
    "That snapshot can't be used: it has no usable book, it is no longer among the pair's latest 64 recordings, " +
      "or it couldn't be read just now. Choose another, or refresh the recording.",
  );
});

it("refuses an answer whose time is not the listed snapshot's, never showing an estimate for another book", async () => {
  await opened(list(), Response.json({ ...receipt, observed_ms: time(7) + 1 }));
  await showEarlier();
  fireEvent.change(screen.getByLabelText("Book sequence"), { target: { value: "7" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: "Simulate fill" }));

  expect((await screen.findByRole("alert")).textContent).toBe(
    "Estimate unavailable. Refresh the recording and try again.",
  );
  expect(screen.queryByText(/2 of 5 would fill/)).toBeNull();
});

it.each<[string, Response]>([
  ["another pair", list(listed, { pair: "ETHUSD" })],
  ["more than 64 rows", list([{ sequence: 6, observed_ms: time(6), gap: null }, ...listed])],
  ["a sequence twice", list([...listed.slice(0, 2), listed[1]])],
  ["rows out of order", list([listed[1], listed[0]])],
  ["a time that is not a whole number", list([{ sequence: 7, observed_ms: time(7) + 0.5, gap: null }])],
  ["a gap that is not text", list([{ sequence: 7, observed_ms: time(7), gap: 1 }])],
  ["a place that is not a whole number", list([{ sequence: "7", observed_ms: time(7), gap: null }])],
  ["a row whose place and gap are both damaged", list([{ sequence: 7.5, observed_ms: time(7), gap: ["read_failed"] }])],
  ["another schema", list(listed, { schema_version: "2" })],
  ["a refusal", Response.json({ code: "recorded_depth_unavailable" }, { status: 409 })],
])("offers nothing more for %s and says so", async (_, reply) => {
  await opened(reply);
  await showEarlier();

  expect(screen.getByRole("alert").textContent).toBe(UNLISTED);
  expect(offered().map((option) => Number(option.value))).toEqual([69, 70]);
});

it("says when the page's session has ended", async () => {
  await opened(Response.json({ detail: "session required" }, { status: 403 }));
  await showEarlier();

  expect(screen.getByRole("alert").textContent).toBe("This page's session has ended. Reload the page, then try again.");
});

it("sends one request for a repeated press while the list loads, and keeps the button's name", async () => {
  let reply: (response: Response) => void = () => {};
  const fetch = await opened(new Promise<Response>((resolve) => (reply = resolve)));
  await showEarlier();
  const button = screen.getByRole("button", { name: "Show earlier snapshots" });
  expect(button.getAttribute("aria-busy")).toBe("true");
  fireEvent.click(button);
  expect(fetch).toHaveBeenCalledTimes(2);
  await act(async () => {
    reply(list());
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  expect(button.getAttribute("aria-busy")).toBe("false");
  expect(offered()).toHaveLength(64);
  expect(announced()!.textContent).toBe(LISTED);
  // Listing again clears the line while it loads, so the same answer is announced again, once.
  fetch.mockResolvedValueOnce(new Promise<Response>((resolve) => (reply = resolve)));
  await showEarlier();
  expect(announced()!.textContent).toBe("");
  await act(async () => {
    reply(list());
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(announced()!.textContent).toBe(LISTED);
  expect(screen.getAllByText(LISTED)).toHaveLength(1);
});
