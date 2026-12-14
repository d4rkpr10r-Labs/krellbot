import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RevisionComparison } from "./RevisionComparison";

const rows = Array.from({ length: 6 }, (_, i) => ({
  job_id: "job-" + i, strategy_id: "sample", revision_id: String(i).repeat(64),
  run_id: "b".repeat(64), receipt_sha256: "a".repeat(64), pack_sha256: "c".repeat(64),
  return_pct: i * 2, drawdown_pct: 4, exposure_pct: 75, buy_hold_pct: 2, trade_count: i,
}));
const result = { revisions: rows, basis: "development", terms: {
  data_manifest_sha256: "a".repeat(64), clock_sha256: "c".repeat(64), tf: "1h", fee_bps: 10,
  slippage_bps: 15, slippage_mult: 1, venue: "kraken", pair: "SUIUSD", first_bar_ms: 1000,
  last_bar_ms: 3000, bar_count: 3, engine_version: "1", starting_cash: "10000",
} };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("compares five revisions against the selected result without automatic ranking", async () => {
  const request = vi.fn().mockResolvedValue(Response.json(result));
  vi.stubGlobal("fetch", request);
  render(<RevisionComparison jobId="job-0" />);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Compare saved revisions" }));
  const table = await screen.findByRole("table");
  expect(within(table).getAllByRole("columnheader")).toHaveLength(6);
  expect(table.textContent).toContain("44444444");
  expect(table.textContent).not.toContain("55555555");
  fireEvent.click(screen.getByText("Choose revisions and inspect run identities"));
  fireEvent.click(screen.getByRole("checkbox", { name: /55555555/ }));
  expect(within(table).getAllByRole("columnheader")).toHaveLength(7);
  expect(table.textContent).toContain("55555555");
  expect(request.mock.calls[0][0]).toBe("/api/v1/jobs/job-0/revision-comparison");
});

it("rejects evidence anchored to another result", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(result)));
  render(<RevisionComparison jobId="job-9" />);
  fireEvent.click(screen.getByRole("button", { name: "Compare saved revisions" }));
  await screen.findByText(/Comparison unavailable/);
  expect(screen.queryByRole("table")).toBeNull();
});
