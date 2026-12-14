import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

it.each(["Jobs", "Run"])("a delayed automatic %s read preserves a later manual trace selection", async (source) => {
  let finish!: () => void;
  const client = fixedResult(() => ({}), undefined);
  const read = client.getResult;
  client.getResult = vi.fn()
    .mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve({ legacy_receipt: {}, trace: [] });
    }))
    .mockImplementationOnce(read);
  client.submitRun = vi.fn().mockResolvedValue({ id: "trace", state: "queued" });
  client.getJob = vi.fn().mockResolvedValue({ id: "trace", state: "succeeded" });
  render(<ResearchView client={client} openedJob={source === "Jobs" ? { id: "trace" } : undefined} />);
  if (source === "Run") {
    for (const [label, value] of [[/dataset path/i, "fixture.csv"], [/fee basis points/i, "10"], [/^from$/i, "0"], [/^to$/i, "4000"]] as const) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  }
  await waitFor(() => expect(client.getResult).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: /^load result$/i }));
  await screen.findByTestId("research-trace-scroll");
  select("3000");
  await act(async () => { finish(); });
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("3000");
});

it("keeps mounted trace buttons registered through selection and delayed fills", async () => {
  let finish!: (value: ResearchFills) => void;
  const pending = new Promise<ResearchFills>((resolve) => { finish = resolve; });
  render(<ResearchView client={fixedResult(() => ({ trade_count: 1 }), () => pending)} openedJob={{ id: "trace" }} />);
  const list = await screen.findByTestId("research-trace-scroll");
  const buttons = within(list).getAllByRole("button");
  expect(buttons).toHaveLength(4);
  // Record only removals from maps whose values are these actual mounted
  // nodes. Removing a focus target creates a gap even if React reuses it.
  const removed: unknown[] = [];
  const original = Map.prototype.delete;
  const observe = vi.spyOn(Map.prototype, "delete").mockImplementation(function (this: Map<unknown, unknown>, key) {
    if (buttons.includes(this.get(key) as HTMLElement)) removed.push(key);
    return original.call(this, key);
  });
  try {
    select("2000");
    select("3000");
    await act(async () => { finish(fills); });
    fireEvent.keyDown(buttons[2], { key: "ArrowDown" });
    expect(document.activeElement).toBe(buttons[3]);
    expect(buttons[1].getAttribute("aria-pressed")).toBe("false");
    expect(buttons[2].getAttribute("aria-pressed")).toBe("true");
    expect(removed).toEqual([]);
  } finally {
    observe.mockRestore();
  }
});
