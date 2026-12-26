import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";

afterEach(cleanup);

async function load() {
  const close = vi.fn(() => "12.345678912");
  const price = vi.fn(() => "12.345678912");
  const fee = vi.fn(() => "0.001");
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => ({
      legacy_receipt: {},
      trace: Array.from({ length: 300 }, (_, i) => ({
        bar_ts: 1000 + i, input: { get close() { return close(); } },
        target: { reason: i === 0 ? "entry" : "flat" },
      })),
    }),
    getFills: vi.fn().mockResolvedValue({ fills: {
      "1003": [{ side: "buy", qty: "1", get price() { return price(); }, get fee() { return fee(); }, is_stop: false }],
    } }),
  };
  await act(async () => { render(<ResearchView client={client} openedJob={{ id: "inspect" }} />); });
  const rows = screen.getByTestId("research-trace-scroll").querySelectorAll("button");
  await act(async () => { fireEvent.click(rows[1]); });
  expect(screen.getByTestId("research-bar-fills").textContent).toContain("No fill on this bar.");
  expect(client.getFills).toHaveBeenCalledTimes(1);
  close.mockClear();
  price.mockClear();
  fee.mockClear();
  return { rows, close, price, fee };
}

it("formats each displayed amount once and keeps the exact close and fee on the same bar", async () => {
  const { rows, close, price, fee } = await load();
  fireEvent.click(rows[3]);
  const detail = screen.getByTestId("research-bar-detail");
  const amount = detail.querySelector(".kbot-research__bar-close")!;
  expect(amount.textContent).toBe("close: 12.34567891");
  expect(amount.getAttribute("title")).toBe("12.345678912");
  const leg = screen.getByTestId("research-bar-fill");
  expect(leg.getAttribute("title")).toBe("buy 1 @ 12.345678912 · fee 0.001");
  expect(leg.textContent).toContain("12.34567891");
  expect(close).toHaveBeenCalledTimes(1);
  expect(price).toHaveBeenCalledTimes(1);
  expect(fee).toHaveBeenCalledTimes(1);
});
