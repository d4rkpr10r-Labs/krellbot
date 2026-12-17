import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReplayComparePanel } from "./ReplayComparePanel";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function inspect(code = "no_covering_dataset", source = "paper") {
  vi.stubGlobal("fetch", async () => Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "demo",
    status: "unavailable", unavailable: {code, message:"No replay available."},
    journal_refusals: {
      version: "1", unknown: 2,
      rules: {daily_loss_limit: "Check the daily loss.", exits_pending: "Check the earlier exit."},
      events: [
        {index: 0, source, signal: "entry", bar_ts: 90000, code: "daily_loss_limit"},
        {index: 1, source, signal: "exit", bar_ts: 100000, code: "exits_pending"},
      ],
    },
  }));
  render(<ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="demo" />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
}

it("filters verified paper blockers without suggesting a comparison is available", async () => {
  inspect();
  expect(await screen.findByText(/No replay available/)).toBeDefined();
  fireEvent.click(screen.getByText(/Rejected decisions/));
  expect(screen.getByText(/2 unverified/)).toBeDefined();
  expect(screen.getByText(/1970-01-01T00:01:30.000Z/)).toBeDefined();
  expect(screen.getByText("Check the daily loss.")).toBeDefined();
  expect(screen.queryByLabelText("Refusal source")).toBeNull();
  expect(screen.queryByText(/Inspect bar/)).toBeNull();
  expect(screen.queryByText(/matching decisions/)).toBeNull();
  fireEvent.change(screen.getByLabelText("Refusal direction"), {target: {value:"exit"}});
  expect(screen.queryByText("Check the daily loss.")).toBeNull();
  expect(screen.getByText("Check the earlier exit.")).toBeDefined();
  fireEvent.change(screen.getByLabelText("Refusal code"), {target: {value:"daily_loss_limit"}});
  expect(screen.getByText(/No recorded refusals/)).toBeDefined();
});

it.each([["holdout_locked", "paper"], ["no_covering_dataset", "replay"]])(
  "withholds the journal inspector for %s and %s", async (code, source) => {
    inspect(code, source);
    expect(await screen.findByText(/No replay available/)).toBeDefined();
    expect(screen.queryByText(/Rejected decisions/)).toBeNull();
  },
);
