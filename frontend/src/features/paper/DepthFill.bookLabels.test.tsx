import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { CarriedDepthFill, DepthFill } from "./DepthFill";

vi.mock("../../components/format/timeFormat", { spy: true });
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

const stamp = new Date(2026, 5, 12, 12).getTime();
const market = { venue: "kraken", pair: "SUIUSD" };
const recent = [null, "missed_interval", "invalid_book", "provider_unavailable", null].map((gap, i) => ({
  sequence: i + 3, observed_ms: stamp + 60_000 * i, gap,
}));

async function open() {
  const { rerender } = render(<DepthFill item={{ ...market, recent }} />);
  fireEvent.click(screen.getByText("Simulate against recorded depth"));
  const books = await screen.findByLabelText("Book sequence") as HTMLSelectElement;
  return { books, rerender };
}

it("formats five observations once across order, queue and delay edits", async () => {
  const { books } = await open();
  expect(Array.from(books.options, o => [o.value, o.disabled])).toEqual([
    ["", false], ["3", false], ["4", false], ["5", true], ["6", true], ["7", false],
  ]);
  expect(vi.mocked(plainTime).mock.calls.map(([ms]) => ms)).toEqual(recent.map(r => r.observed_ms));
  fireEvent.change(books, { target: { value: "4" } });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target: { value: "5" } });
  fireEvent.click(screen.getByLabelText("Share depth in arrival order"));
  fireEvent.change(screen.getByLabelText("Competing quantity ahead"), { target: { value: "1" } });
  fireEvent.click(screen.getByLabelText("Compare depth and delay"));
  fireEvent.change(screen.getByLabelText("Delay in milliseconds"), { target: { value: "20000" } });
  expect(books.value).toBe("4");
  expect(plainTime).toHaveBeenCalledTimes(5);
});

it("refreshes timestamps and gap flags when a replacement list reuses sequence numbers", async () => {
  const { books, rerender } = await open();
  const before = books.options[1].text;
  const updated = recent.map(r => ({ ...r, observed_ms: r.observed_ms + 86_400_000, gap: "invalid_book" }));
  rerender(<DepthFill item={{ ...market, recent: updated }} />);
  expect(books.options[1].text).not.toBe(before);
  expect(books.options[1].disabled).toBe(true);
  expect(books.options[2].disabled).toBe(true);
  expect(vi.mocked(plainTime).mock.calls.slice(-5).map(([ms]) => ms)).toEqual(updated.map(r => r.observed_ms));
});

it("keeps the chosen snapshot when the refreshed list repeats its sequence", async () => {
  const { books, rerender } = await open();
  const old = books.options[2].text;
  fireEvent.change(books, { target: { value: "4" } });
  const changed = { ...recent[1], observed_ms: stamp + 12_000, gap: "invalid_book" };
  rerender(<DepthFill item={{ ...market, recent: [changed, ...recent] }} />);
  expect(books.value).toBe("4");
  expect(books.options[2].text).toBe(old);
  expect(books.options[2].disabled).toBe(false);
});

it("adds the local year to a prior year's observations on the next edit", async () => {
  const now = vi.spyOn(Date, "now").mockReturnValue(new Date(2026, 11, 31, 23, 59).getTime());
  const { books } = await open();
  expect(books.options[1].text).not.toContain("2026");
  now.mockReturnValue(new Date(2027, 0, 1, 0, 1).getTime());
  fireEvent.change(books, { target: { value: "3" } });
  expect(books.options[1].text).toContain("2026");
  expect(books.value).toBe("3");
});

it("formats only the pinned opening time when changing a Research stress", async () => {
  const research = {
    ...market, status: "compared", job_id: "job", run_id: "a".repeat(64), bar_ts: stamp + 500,
    receipt_canonical_sha256: "b".repeat(64), fee_bps: 40,
    order: { side: "buy", quantity: "5", price: "100" },
    book: { sequence: recent[0].sequence, observed_ms: stamp, age_ms: 500, book_sha256: "c".repeat(64) },
  };
  render(<CarriedDepthFill latest={research} busy={false} />);
  fireEvent.click(screen.getByText("Vary depth, delay and queue for this fill"));
  fireEvent.click(await screen.findByLabelText("Compare depth and delay"));
  expect(screen.queryByLabelText("Book sequence")).toBeNull();
  expect(screen.getByText(/Bar open/).textContent).toContain(String(research.bar_ts));
  expect(vi.mocked(plainTime).mock.calls.map(([ms]) => ms)).toEqual([research.bar_ts]);
});
