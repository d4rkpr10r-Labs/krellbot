import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import type { ResearchFills } from "./client";

afterEach(cleanup);

function fixedResult(readMetrics: () => unknown, getFills: ResearchClient["getFills"]): ResearchClient {
  const result = {
    legacy_receipt: { get metrics() { return readMetrics(); } },
    trace: [
      { bar_ts: 1000, input: { close: 12 }, target: { reason: "entry", stop_price: 10 } },
      { bar_ts: 2000, input: { close: 13 }, target: { reason: "flat" } },
      { bar_ts: 3000, input: { close: 14 }, target: { reason: "exit" } },
      { bar_ts: 4000, input: { close: 13 }, target: { reason: "flat" } },
    ],
  };
  return {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: async () => result, getFills,
  };
}

const fills: ResearchFills = {
  fills: { "2000": [{ side: "buy", qty: "1", price: "12", fee: "0", is_stop: false }] },
};

function select(stamp: string) {
  const list = screen.getByTestId("research-trace-scroll");
  fireEvent.click(within(list).getByRole("button", { name: stamp }));
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe(stamp);
}

it("selecting trace rows and settling fills never rebuild the results dashboard", async () => {
  const metrics = vi.fn(() => ({ trade_count: 1 }));
  const getFills = vi.fn().mockResolvedValue(fills);
  render(<ResearchView client={fixedResult(metrics, getFills)} openedJob={{ id: "test" }} />);
  await screen.findByTestId("research-trace-scroll");
  expect(metrics).toHaveBeenCalled();
  metrics.mockClear();
  select("2000");
  await screen.findByText("Decision: hold");
  select("3000");
  expect(screen.getByTestId("research-bar-decision").textContent).toBe("Decision: exit");
  expect(getFills).toHaveBeenCalledTimes(1);
  expect(metrics).not.toHaveBeenCalled();
});

it("a fresh load of the same result clears selection and isolates overdue fills", async () => {
  let finish!: (value: ResearchFills) => void;
  const pending = new Promise<ResearchFills>((resolve) => { finish = resolve; });
  const getFills = vi.fn().mockReturnValueOnce(pending).mockResolvedValue(null);
  render(<ResearchView client={fixedResult(() => ({}), getFills)} openedJob={{ id: "cached" }} />);
  await screen.findByTestId("research-trace-scroll");
  select("2000");
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: /load result/i })); });
  expect(screen.queryByTestId("research-bar-detail")).toBeNull();
  expect(getFills).toHaveBeenCalledTimes(1);
  select("3000");
  await act(async () => { finish(fills); });
  expect(getFills).toHaveBeenCalledTimes(2);
  expect(screen.getByTestId("research-bar-decision").textContent).toBe("Decision: unavailable");
});

it.each(["success", "failure"])("an earlier manual reload cannot displace a later selection on %s", async (outcome) => {
  let finish!: () => void;
  const client = fixedResult(() => ({}), undefined);
  const read = client.getResult;
  client.getResult = vi.fn()
    .mockImplementationOnce(read)
    .mockImplementationOnce(() => new Promise((resolve, reject) => {
      finish = () => outcome === "success"
        ? resolve({ legacy_receipt: {}, trace: [] })
        : reject(new Error("overdue"));
    }))
    .mockImplementationOnce(read);
  render(<ResearchView client={client} openedJob={{ id: "parallel" }} />);
  await screen.findByTestId("research-trace-scroll");
  const load = screen.getByRole("button", { name: /load result/i });
  fireEvent.click(load);
  await act(async () => { fireEvent.click(load); });
  select("2000");
  await act(async () => { finish(); });
  expect(screen.queryByTestId("research-load-result-error")).toBeNull();
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("2000");
});
