import { act, cleanup, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ObservationStatus } from "./ObservationStatus";

const observed = {
  status: "observed", once: false, at_ms: 1_800_000_000_000, fresh_for_ms: 1234,
  limits: { kalshi: 3, polymarket: 7 }, spot_budget: 1,
  checked: 2, captured: 1, gaps: 1, backlog: 3, watched: 6, p95_ms: null, unknown: 1, shortfall: 2,
};

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("expires the observation pass even after a one-off read", () => {
  vi.useFakeTimers();
  const { container } = render(<ObservationStatus value={observed} />);
  expect(container.textContent).toContain("Continuous worker");
  expect(container.textContent).toContain("Kalshi 3");
  expect(container.textContent).toContain("Polymarket 7");
  expect(container.textContent).toContain("3 due");
  expect(container.textContent).toContain("2 of 6 outside target");
  expect(container.textContent).toContain("p95 unknown");
  act(() => { vi.advanceTimersByTime(1234); });
  expect(container.textContent).toContain("Stale");
  expect(container.textContent).not.toContain("3 due");
});

it("distinguishes a completed single pass from the continuing service", () => {
  const { container } = render(<ObservationStatus value={{ ...observed, once: true, unknown: 0, p95_ms: 30_000 }} />);
  expect(container.textContent).toContain("Single pass");
  expect(container.textContent).toContain("p95 30000 ms");
  expect(container.textContent).not.toContain("Continuous worker");
});

for (const value of [
  undefined, null, {}, { ...observed, observed: "private" }, { ...observed, watched: true },
  { ...observed, p95_ms: 5 }, { ...observed, fresh_for_ms: 31_000 }, { ...observed, unknown: 7 },
  { ...observed, unknown: 0, watched: 20, p95_ms: 29999, shortfall: 2 },
  { ...observed, unknown: 0, watched: 20, p95_ms: 30000, shortfall: 1 },
]) {
  it("withholds unverified or missing worker evidence " + JSON.stringify(value), () => {
    const { container } = render(<ObservationStatus value={value} />);
    expect(container.textContent).toContain("Observation worker status unknown");
    expect(container.textContent).not.toContain("private");
    expect(container.textContent).not.toContain("3 due");
  });
}
