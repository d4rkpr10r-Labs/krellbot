import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Mock } from "vitest";
import type { TimedEquity as Series, TimedEquityRead, TimedEquityRow } from "./client";
import { TimedEquity } from "./TimedEquity";

/**
 * Where focus goes when a per-bar equity read settles, and what happens to
 * an answer from a reader that has since been replaced (ADR 0808). The
 * series is synthetic backtest marks, never market performance.
 */

afterEach(cleanup);

const ROWS: TimedEquityRow[] = [
  [1706745600000, "10000", "10000", "0"],
  [1706749200000, "10100", "9950", "0"],
  [1706752800000, "9900", "10050", "1.980198019801980198019801980"],
];

const TRACE = ROWS.map(([bar_ts]) => ({ bar_ts }));

const LOADED: TimedEquityRead = {
  status: "loaded",
  equity: {
    job_id: "job-a",
    run_id: "a1".repeat(32),
    receipt_canonical_sha256: "b2".repeat(32),
    series_sha256: "c3".repeat(32),
    rows: ROWS,
    months: [{ month: "2024-02", partial: true, gap: false, return_pct: "-1.00" }],
  } satisfies Series,
};

/** A reader whose one answer the test gives when it chooses. */
type Reader = (jobId: string, signal?: AbortSignal) => Promise<TimedEquityRead>;

function deferredReader(): { read: Mock<Reader>; answer: (value: TimedEquityRead) => Promise<void> } {
  let settle!: (value: TimedEquityRead) => void;
  const read = vi.fn<Reader>(() => new Promise<TimedEquityRead>((done) => { settle = done; }));
  return {
    read,
    answer: async (value) => {
      await act(async () => settle(value));
    },
  };
}

function heading(): HTMLElement {
  return screen.getByRole("heading", { level: 2, name: /per-bar equity/i });
}

function startRead(): HTMLElement {
  const button = screen.getByRole("button", { name: "Show per-bar equity" });
  button.focus();
  fireEvent.click(button);
  expect(document.activeElement).toBe(button);
  return button;
}

describe("Settling a per-bar equity read", () => {
  it("moves focus to the section heading when the button it was on goes away", async () => {
    const reader = deferredReader();
    render(<TimedEquity jobId="job-a" trace={TRACE} read={reader.read} range={null} canZoom={false} />);
    startRead();
    await reader.answer(LOADED);
    expect(screen.queryByRole("button", { name: /per-bar equity/ })).toBeNull();
    expect(document.activeElement).toBe(heading());
  });

  it("keeps focus on another control the user moved to while it read", async () => {
    const reader = deferredReader();
    render(
      <>
        <TimedEquity jobId="job-a" trace={TRACE} read={reader.read} range={null} canZoom={false} />
        <button type="button">Elsewhere</button>
      </>,
    );
    startRead();
    const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
    elsewhere.focus();
    await reader.answer(LOADED);
    expect(screen.getByTestId("research-timed-equity-strategy")).toBeTruthy();
    expect(document.activeElement).toBe(elsewhere);
  });

  it("leaves focus where it was after a click elsewhere, so the page does not jump", async () => {
    const reader = deferredReader();
    render(<TimedEquity jobId="job-a" trace={TRACE} read={reader.read} range={null} canZoom={false} />);
    startRead().blur();
    expect(document.activeElement).toBe(document.body);
    const focusHeading = vi.spyOn(HTMLElement.prototype, "focus");
    await reader.answer(LOADED);
    expect(screen.getByTestId("research-timed-equity-strategy")).toBeTruthy();
    expect(document.activeElement).toBe(document.body);
    expect(focusHeading).not.toHaveBeenCalled();
    focusHeading.mockRestore();
  });

  it("keeps focus on the button when the read fails and the button stays", async () => {
    const reader = deferredReader();
    let fail!: (error: Error) => void;
    reader.read.mockImplementationOnce(() => new Promise<never>((_, reject) => { fail = reject; }));
    render(<TimedEquity jobId="job-a" trace={TRACE} read={reader.read} range={null} canZoom={false} />);
    const button = startRead();
    await act(async () => fail(new Error("read timed out after 60000ms")));
    expect(screen.getByRole("alert").textContent).toMatch(/read timed out after 60000ms/);
    expect(document.activeElement).toBe(button);
  });

  it("never draws the late answer of a reader that was replaced while it read", async () => {
    const first = deferredReader();
    const second = vi.fn<Reader>();
    const view = render(<TimedEquity jobId="job-a" trace={TRACE} read={first.read} range={null} canZoom={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Show per-bar equity" }));
    view.rerender(<TimedEquity jobId="job-a" trace={TRACE} read={second} range={null} canZoom={false} />);

    await first.answer(LOADED);
    expect(screen.queryByTestId("research-timed-equity-strategy")).toBeNull();
    expect(screen.queryByTestId("research-timed-equity-heatmap")).toBeNull();
    expect(screen.getByRole("button", { name: "Show per-bar equity" }).getAttribute("aria-busy")).toBe("false");
    expect(screen.getByRole("status").textContent).toBe("");
    expect(second).not.toHaveBeenCalled();
  });
});
