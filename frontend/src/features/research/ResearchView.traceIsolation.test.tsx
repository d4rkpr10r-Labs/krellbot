import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import type { ResearchFills, ResearchJobSnapshot, StoredResult } from "./client";

afterEach(cleanup);

// In-memory fakes of the loopback research API; no engine or venue runs.
const fourBars = () => [
  { bar_ts: 1000, input: { close: 12 }, target: { reason: "entry", stop_price: 10 } },
  { bar_ts: 2000, input: { close: 13 }, target: { reason: "flat" } },
  { bar_ts: 3000, input: { close: 14 }, target: { reason: "exit" } },
  { bar_ts: 4000, input: { close: 13 }, target: { reason: "flat" } },
];

// Returns the same result object on every read, as a caching client would.
function fixedResult(readMetrics: () => unknown, getFills: ResearchClient["getFills"]): ResearchClient {
  const result = {
    legacy_receipt: { get metrics() { return readMetrics(); } },
    trace: fourBars(),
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

it("typing in the setup form leaves the charts and trace as drawn", async () => {
  let reads = 0;
  const watched = { bar_ts: 2000, get input() { reads++; return { close: 13 }; }, target: { reason: "flat" } };
  const client = fixedResult(() => ({}), undefined);
  const result = { legacy_receipt: {}, trace: [fourBars()[0], watched] };
  client.getResult = async () => result;
  render(<ResearchView client={client} openedJob={{ id: "typing" }} />);
  await screen.findByTestId("research-trace-scroll");
  select("2000");
  reads = 0;
  const fee = screen.getByLabelText(/fee basis points/i) as HTMLInputElement;
  fireEvent.change(fee, { target: { value: "12" } });
  expect(fee.value).toBe("12");
  expect(reads).toBe(0);
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("2000");
});

it("a reload turns fill markers off, so no fill status outlives the read it described", async () => {
  const getFills = vi.fn().mockResolvedValue(fills);
  render(<ResearchView client={fixedResult(() => ({}), getFills)} openedJob={{ id: "markers" }} />);
  await screen.findByTestId("research-trace-scroll");
  select("2000");
  fireEvent.click(screen.getByRole("button", { name: "Show fill markers" }));
  await waitFor(() => expect(screen.getByTestId("research-price-fill-status").textContent).toContain("can be drawn"));
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^load result$/i })); });
  expect(screen.getByTestId("research-price-fill-status").textContent).toBe("");
  select("2000");
  expect(screen.getByRole("button", { name: "Show fill markers" })).toBeDefined();
});

it("zooming keeps the selected row, and selecting another row keeps the zoom", async () => {
  render(<ResearchView client={fixedResult(() => ({}), undefined)} openedJob={{ id: "zoom" }} />);
  await screen.findByTestId("research-trace-scroll");
  select("2000");
  fireEvent.change(screen.getByRole("slider", { name: "Start bar" }), { target: { value: "1" } });
  expect(screen.getByTestId("research-result-context-zoom").textContent).toBe("1–3");
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("2000");
  select("4000");
  expect(screen.getByTestId("research-result-context-zoom").textContent).toBe("1–3");
});

it("a reload of the same result object clears the selection and drops its late fills", async () => {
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

it("an earlier manual reload that fails first leaves no error beside the later reload's result", async () => {
  let failEarlier!: () => void;
  let finishLater!: () => void;
  const client = fixedResult(() => ({}), undefined);
  const read = client.getResult;
  client.getResult = vi.fn()
    .mockImplementationOnce(read)
    .mockImplementationOnce(() => new Promise((_, reject) => {
      failEarlier = () => reject(new Error("overdue"));
    }))
    .mockImplementationOnce(() => new Promise((resolve) => {
      finishLater = () => resolve({ legacy_receipt: {}, trace: fourBars().slice(2) });
    }));
  render(<ResearchView client={client} openedJob={{ id: "ordered" }} />);
  await screen.findByTestId("research-trace-scroll");
  const load = screen.getByRole("button", { name: /load result/i });
  fireEvent.click(load);
  fireEvent.click(load);
  await act(async () => { failEarlier(); });
  expect(screen.queryByTestId("research-load-result-error")).toBeNull();
  await act(async () => { finishLater(); });
  expect(within(screen.getByTestId("research-trace-scroll")).queryByRole("button", { name: "1000" })).toBeNull();
  expect(screen.queryByTestId("research-load-result-error")).toBeNull();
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

it("a Load result that finds no result yet leaves the running job's own result to show", async () => {
  let finishJob!: () => void;
  const client = fixedResult(() => ({}), undefined);
  const read = client.getResult;
  client.getResult = vi.fn().mockResolvedValueOnce(null).mockImplementation(read);
  client.submitRun = vi.fn().mockResolvedValue({ id: "early", state: "queued" });
  client.getJob = vi.fn(() => new Promise<ResearchJobSnapshot>((resolve) => {
    finishJob = () => resolve({ id: "early", state: "succeeded" });
  }));
  render(<ResearchView client={client} />);
  for (const [label, value] of [[/dataset path/i, "fixture.csv"], [/fee basis points/i, "10"], [/^from$/i, "0"], [/^to$/i, "4000"]] as const) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(screen.getByRole("button", { name: /^run$/i }));
  await waitFor(() => expect(client.getJob).toHaveBeenCalledTimes(1));
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^load result$/i })); });
  expect(client.getResult).toHaveBeenCalledTimes(1);
  expect(screen.queryByTestId("research-trace-scroll")).toBeNull();
  await act(async () => { finishJob(); });
  expect(await screen.findByTestId("research-trace-scroll")).toBeDefined();
  expect(client.getResult).toHaveBeenCalledTimes(2);
});

it.each(["success", "failure"])("a Load result for the previous job cannot answer for the job opened after it on %s", async (outcome) => {
  const result = (fee: number): StoredResult => ({ legacy_receipt: { fee_bps: fee }, trace: fourBars() });
  let finish!: () => void;
  const client: ResearchClient = {
    submitRun: vi.fn(), cancelJob: vi.fn(), getJob: vi.fn(), getResultDownload: vi.fn(),
    getResult: vi.fn()
      .mockResolvedValueOnce(result(10))
      .mockImplementationOnce(() => new Promise((resolve, reject) => {
        finish = () => outcome === "success" ? resolve(result(10)) : reject(new Error("overdue"));
      }))
      .mockResolvedValueOnce(result(17)),
  };
  const view = render(<ResearchView client={client} openedJob={{ id: "first" }} />);
  expect((await screen.findByTestId("research-result-fee-bps")).textContent).toBe("10");
  fireEvent.click(screen.getByRole("button", { name: /^load result$/i }));
  view.rerender(<ResearchView client={client} openedJob={{ id: "second" }} />);
  expect((await screen.findByTestId("research-result-fee-bps")).textContent).toBe("17");
  select("4000");
  await act(async () => { finish(); });
  expect(screen.getByTestId("research-result-fee-bps").textContent).toBe("17");
  expect(screen.getByTestId("research-job-id").textContent).toContain("second");
  expect(screen.queryByTestId("research-load-result-error")).toBeNull();
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("4000");
});

it("a reload keeps keyboard focus on the trace row that had it", async () => {
  const client = fixedResult(() => ({}), undefined);
  // Each read answers with a new object, as the shipped client does.
  client.getResult = async () => ({ legacy_receipt: {}, trace: fourBars() });
  render(<ResearchView client={client} openedJob={{ id: "focus" }} />);
  const list = await screen.findByTestId("research-trace-scroll");
  const row = within(list).getByRole("button", { name: "3000" });
  row.focus();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^load result$/i })); });
  expect(screen.getByTestId("research-trace-scroll")).toBe(list);
  expect(document.activeElement).toBe(row);
  fireEvent.keyDown(row, { key: "ArrowDown" });
  expect(document.activeElement?.textContent).toBe("4000");
});
