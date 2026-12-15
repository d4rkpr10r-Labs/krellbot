import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReplayComparePanel } from "./ReplayComparePanel";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("shows the selected rejection and its check even when another difference explains the bar", async () => {
  const reason = "Paper and the backtest held different positions.";
  const rule = "The sized order fell below the instrument minimum. Check the order size.";
  const marker = { source: "paper", kind: "refusal", action: "minimum_not_met", input_index: 5, at_ms: 6000 };
  const bar = { class: "decision_differs", reason, paper: null, replay: null, gate: null, attribution: {} };
  vi.stubGlobal("fetch", async () => Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "demo",
    status: "compared", replay: { pack_sha256: "a", data_manifest_sha256: "b" },
    comparison: {
      version: "1", page: { start: 4, next: null, previous: null }, rules: {},
      attribution: { coverage: {status: "observed"} },
      refusals: { rules: { minimum_not_met: rule }, events: [
        { index: 5, bar_ts: 6000, signal: "entry", source: "paper", code: "minimum_not_met" },
      ] },
    },
    bars: [{ ...bar, bar_ts: 5000 }, { ...bar, bar_ts: 6000, markers: [marker],
      paper: { signal: "entry", action: "none", position: "flat", fill: null, stops: [] },
    }],
    bar_count: 6, counts: { match: 0 }, model_differences: [],
  }));
  render(<ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="demo" />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  const target = await screen.findByRole("button", {name: /Paper · refusal · minimum not met/});
  expect(screen.queryByRole("region", { name: "Selected blockers" })).toBeNull();
  fireEvent.click(target);
  const selected = within(screen.getByRole("region", { name: "Selected blockers" }));
  expect(selected.getByText(rule)).toBeDefined();
  expect(selected.getByText("minimum_not_met")).toBeDefined();
  expect(screen.getByText(reason)).toBeDefined();
  fireEvent.change(screen.getByLabelText("Inspect bar"), { target: {value: "4"} });
  expect(screen.queryByRole("region", { name: "Selected blockers" })).toBeNull();
});
