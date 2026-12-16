import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RerunDecision } from "./RerunDecision";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const market = { venue: "coinbase", pair: "ETH-USD", pack: "sample" };
const replay = {
  pack_sha256: "a".repeat(64), data_manifest_sha256: "b".repeat(64), engine_version: "0.9.7",
  history_bars: 0, trade_from_ms: 1000, to_ms: 24000, fee_bps: 120, slippage_bps: 5, starting_cash: "1000",
};
const stamp = 11000;

function response(url: string, changed = {}) {
  const model = new URL(url, "http://localhost").searchParams.get("stop_model");
  const ratchet = model === "ratcheted_v1";
  return Response.json({
    ...replay, ...market, pack_id: market.pack, status: "simulated", schema_version: "1",
    stop_model: { id: model, assumptions: "Rule text" }, fill_model: { id: "next_open", version: 1, size: "unknown" },
    selected: {
      bar_ts: stamp, index: 10, signal: "exit", queued: ratchet ? null : "sell", position_before: "long",
      position_after: ratchet ? "flat" : "long", stop_before: ratchet ? "3403" : "2963",
      stop_after: ratchet ? null : "2963", unfunded: false,
      fills: ratchet ? [{ kind: "stop", price: "3059.989", qty: "0.106", trigger: "3403" }] : [],
    },
    first_stop: { index: ratchet ? 10 : 11 }, scenario_sha256: (ratchet ? "d" : "c").repeat(64),
    ordered_decision_sha256: "e".repeat(64), cash_sha256: "f".repeat(64),
    ...(ratchet ? changed : {}),
  });
}

it("runs both stop rules on demand for the same time and clears them on a bar change", async () => {
  const read = vi.fn(async (url: string) => response(url));
  vi.stubGlobal("fetch", read);
  const view = render(<RerunDecision market={market} replay={replay} stamp={stamp} />);
  expect(read).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Rerun the other rule" }));
  expect((await screen.findByRole("region", { name: "Stop rule comparison" })).textContent).toContain("3059.989");
  expect(read).toHaveBeenCalledTimes(2);
  expect(read.mock.calls.every(([url]) => url.includes("selected_ms=11000"))).toBe(true);
  view.rerender(<RerunDecision market={market} replay={replay} stamp={12000} />);
  expect(screen.queryByRole("region", { name: "Stop rule comparison" })).toBeNull();
  expect(read).toHaveBeenCalledTimes(2);
});

it.each([{ pack_sha256: "1".repeat(64) }, { to_ms: 25000 }, { fee_bps: 100 }, { selected: { bar_ts: 7000 } }])(
  "never compares mismatched evidence %o", async changed => {
    vi.stubGlobal("fetch", async (url: string) => response(url, changed));
    render(<RerunDecision market={market} replay={replay} stamp={stamp} />);
    fireEvent.click(screen.getByRole("button", { name: "Rerun the other rule" }));
    expect((await screen.findByRole("alert")).textContent).toContain("verify");
    expect(screen.queryByRole("region", { name: "Stop rule comparison" })).toBeNull();
  },
);
