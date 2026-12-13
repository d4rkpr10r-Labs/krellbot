import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { OperationsHealth } from "./OperationsHealth";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([false, null])("a stale foreground pass cannot promote schedule %s", async enabled => {
  const at = 1_800_000_000_000;
  vi.stubGlobal("EventSource", undefined);
  const read = vi.fn(async () => Response.json({
    schema_version: 1, as_of_ms: at, frozen: false, spot: [], events: [],
    observer: { status: "stale", at_ms: at - 60_000 },
    schedule: {
      enabled, capacity: 1, offline: false, error: false, period_ms: 3_600_000,
      next_tick_ms: null,
    },
  }));
  vi.stubGlobal("fetch", read);
  render(<OperationsHealth />);
  fireEvent.click(screen.getByRole("button", { name: "Read status once" }));
  expect(await screen.findByText(/Stale report from/)).toBeTruthy();
  const panel = screen.getByTestId("ops-paper-health").textContent;
  expect(panel).toContain(enabled === false ? "Schedule off" : "Schedule unknown");
  expect(panel).not.toMatch(/Schedule on|Next tick around|Continuous worker/);
  expect(read).toHaveBeenCalledTimes(1);
  expect(read).toHaveBeenCalledWith("/api/v1/operations/status", { cache: "no-store" });
});
