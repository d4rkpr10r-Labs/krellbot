import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

afterEach(cleanup);

async function openTrace() {
  const signal = vi.fn(() => 0.123456789);
  const unrelated = vi.fn(() => 8.12);
  const recorded = vi.fn(() => true);
  const leg = { qty: "1", price: "10", fee: "0" };
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({
      legacy_receipt: {},
      trace: ["warmup", "entry", "entry", "exit", "entry", "entry"].map((reason, i) => ({
        bar_ts: 10 * (i + 1),
        input: { close: 10 },
        target: {
          reason,
          get long() { return reason === "entry" && recorded(); },
          get stop_price() { return i === 1 ? signal() : unrelated(); },
        },
      })),
    }),
    getFills: vi.fn().mockResolvedValue({ fills: {
      "30": [{ ...leg, side: "buy", is_stop: false }],
      "50": [{ ...leg, side: "sell", is_stop: true }],
    } }),
  };
  await act(async () => { render(<ResearchView client={client} openedJob={{ id: "stops" }} />); });
  const rows = screen.getByTestId("research-trace-scroll").querySelectorAll("button");
  await act(async () => { fireEvent.click(rows[0]); });
  expect(client.getFills).toHaveBeenCalledTimes(1);
  signal.mockClear();
  unrelated.mockClear();
  recorded.mockClear();
  return { rows, signal, unrelated, recorded };
}

it.each([
  [1, "enter", "set from this bar's close"],
  [2, "hold", "resting since the buy on bar 30"],
  [3, "exit", "resting since the buy on bar 30"],
  [4, "stay flat", "hit on this bar"],
] as const)("reads just the applicable stop once for bar %i", async (i, decision, basis) => {
  const { rows, signal, unrelated, recorded } = await openTrace();
  fireEvent.click(rows[i]);
  expect(screen.getByTestId("research-bar-decision").textContent).toBe("Decision: " + decision);
  const stop = screen.getByTestId("research-bar-stop");
  expect(stop.textContent).toBe("Stop price: 0.12345679 (" + basis + ")");
  expect(stop.getAttribute("title")).toBe("Stop price: 0.123456789 (" + basis + ")");
  expect(signal).toHaveBeenCalledTimes(1);
  expect(unrelated).not.toHaveBeenCalled();
  expect(recorded).toHaveBeenCalledTimes(i === 1 ? 1 : 0);
});

it("does not resolve a potential stop for an entry without a later bar", async () => {
  const { rows, signal, unrelated } = await openTrace();
  fireEvent.click(rows[5]);
  const stop = screen.getByTestId("research-bar-stop");
  expect(stop.textContent).toBe("Stop price: none (no open position)");
  expect(stop.hasAttribute("title")).toBe(false);
  expect(signal).not.toHaveBeenCalled();
  expect(unrelated).not.toHaveBeenCalled();
});
