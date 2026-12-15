import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";
import { OperationsView } from "./OperationsView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const account = {
  kind: "margin", venue: "binance", markets: ["BTCUSDT"], direction: "short",
  state: "active", entry_fills: 1, account_id: "a".repeat(64),
};
const market = { venue: "kraken", market: "ETHUSD", buy_fills: 2 };
const snapshot = { generation: 4, arms: 1, markets: [market], forward: [account] };

async function advance(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

async function toggle(disclosure: HTMLDetailsElement, open: boolean) {
  await act(async () => {
    disclosure.open = open;
    fireEvent(disclosure, new Event("toggle"));
  });
}

async function setup(report: unknown = snapshot) {
  vi.useFakeTimers();
  const freeze = { generation: 4, engaged: true };
  const receipts = vi.fn((_signal: AbortSignal) => Promise.resolve(Response.json(report)));
  vi.stubGlobal("fetch", (url: string, options: RequestInit) =>
    url.endsWith("/committed") ? receipts(options.signal!) : Promise.resolve(Response.json(freeze)));
  const { unmount } = render(
    <EntryFreezeProvider sessionReady={Promise.resolve(true)}><EntryFreezeBanner /></EntryFreezeProvider>,
  );
  await advance(0);
  const disclosure = screen.getByLabelText("Entry freeze").querySelector("details")!;
  expect(receipts).not.toHaveBeenCalled();
  await toggle(disclosure, true);
  return { disclosure, receipts, freeze, unmount };
}

it("updates arm, fill and closing state after five seconds without a generation change", async () => {
  const { receipts } = await setup();
  expect(screen.getByText(/1 paper arm/)).toBeTruthy();
  receipts.mockResolvedValueOnce(Response.json({
    ...snapshot, arms: 0, markets: [{ ...market, buy_fills: 3 }], forward: [{ ...account, state: "closed" }],
  }));
  await advance(4999);
  expect(receipts).toHaveBeenCalledTimes(1);
  await advance(1);
  expect(screen.getByText(/0 paper arms/)).toBeTruthy();
  expect(screen.getByText(/3 recorded buy fills/)).toBeTruthy();
  expect(screen.getByText(/short · closed/)).toBeTruthy();
});

it("shows distinct full account IDs for the same market and marks missing identifiers unknown", async () => {
  const other = "b".repeat(64);
  await setup({ ...snapshot, forward: [account, { ...account, account_id: other }, { ...account, account_id: undefined }] });
  expect(screen.getByText(account.account_id)).toBeTruthy();
  expect(screen.getByText(other)).toBeTruthy();
  expect(screen.getByText(/Account ID unknown/)).toBeTruthy();
});

it("waits until a read settles, supersedes it on focus, and ignores late replies", async () => {
  const { receipts } = await setup();
  let late!: (response: Response) => void;
  receipts.mockImplementationOnce(() => new Promise(resolve => { late = resolve; }));
  await advance(5000);
  await advance(6000);
  expect(receipts).toHaveBeenCalledTimes(2);
  receipts.mockResolvedValueOnce(Response.json({ ...snapshot, arms: 8 }));
  await act(async () => { fireEvent.focus(window); });
  expect(receipts.mock.calls[1][0].aborted).toBe(true);
  expect(screen.getByText(/8 paper arms/)).toBeTruthy();
  await act(async () => { late(Response.json(snapshot)); });
  await advance(4999);
  expect(screen.getByText(/8 paper arms/)).toBeTruthy();
  await advance(1);
  expect(receipts).toHaveBeenCalledTimes(4);
});

it("withdraws stale receipts on timeout even when the transport ignores abort, then recovers", async () => {
  const { receipts } = await setup();
  let late!: (response: Response) => void;
  receipts.mockImplementationOnce(() => new Promise(resolve => { late = resolve; }));
  await advance(5000);
  await advance(8000);
  expect(receipts.mock.calls[1][0].aborted).toBe(true);
  expect(screen.getByText(/Receipts unavailable/)).toBeTruthy();
  expect(screen.queryByText(/1 paper arm/)).toBeNull();
  await act(async () => { late(Response.json(snapshot)); });
  expect(screen.getByText(/Receipts unavailable/)).toBeTruthy();
  await advance(5000);
  expect(screen.getByText(/1 paper arm/)).toBeTruthy();
});

it("stops polling and cancels the pending read on collapse and unmount", async () => {
  const { disclosure, receipts, unmount } = await setup();
  receipts.mockImplementation(() => new Promise(() => {}));
  await advance(5000);
  await toggle(disclosure, false);
  expect(receipts.mock.calls[1][0].aborted).toBe(true);
  fireEvent.focus(window);
  await advance(15000);
  expect(receipts).toHaveBeenCalledTimes(2);
  await toggle(disclosure, true);
  unmount();
  expect(receipts.mock.calls[2][0].aborted).toBe(true);
  fireEvent.focus(window);
  await advance(15000);
  expect(receipts).toHaveBeenCalledTimes(3);
});

it("does not start reads behind a collapsed banner after release and re-engagement", async () => {
  const { receipts, freeze } = await setup();
  freeze.engaged = false;
  freeze.generation++;
  await advance(5000);
  expect(screen.queryByLabelText("Entry freeze")).toBeNull();
  const previous = receipts.mock.calls.length;
  freeze.engaged = true;
  freeze.generation++;
  await advance(10000);
  expect(screen.getByLabelText("Entry freeze").querySelector("details")!.open).toBe(false);
  expect(receipts).toHaveBeenCalledTimes(previous);
});

it.each([
  { generation: 5 }, { arms: -1 }, { markets: [null] }, { markets: [{ ...market, buy_fills: 1.5 }] },
  { markets: [{ ...market, market: "" }] }, { markets: [{ ...market, venue: " " }] },
  { forward: [{ ...account, markets: [""] }] }, { forward: [{ ...account, account_id: "local/file" }] },
  { forward: [{ ...account, account_id: "A".repeat(64) }] }, { forward: [{ ...account, account_id: null }] },
])("withholds a mismatched or malformed snapshot (%#)", async invalid => {
  await setup({ ...snapshot, ...invalid });
  expect(screen.getByText(/Receipts unavailable/)).toBeTruthy();
  expect(screen.queryByText(/paper arms?/)).toBeNull();
});

it("explains short covers in Operations and the banner while new exposure is frozen", async () => {
  vi.stubGlobal("fetch", () => Promise.resolve(Response.json({ generation: 4, engaged: true })));
  const client = {
    getOperations: vi.fn().mockResolvedValue({
      schema_version: "1", deployments: [], alerts: [],
      live: { schema_version: "1", live_enabled: false, authorized: [],
        kill_switch: { engaged: true, reason: null, engaged_at: null }, promotion_available: false,
        promotion_code: "live_promotion_owner_deferred" },
    }),
    promote: vi.fn(), pauseEntries: vi.fn(), resumeEntries: vi.fn(), engageKill: vi.fn(),
    releaseKill: vi.fn(), ackAlert: vi.fn(),
  };
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}>
    <EntryFreezeBanner /><OperationsView client={client} />
  </EntryFreezeProvider>);
  for (const region of [await screen.findByTestId("ops-kill"), screen.getByLabelText("Entry freeze")]) {
    expect(region.textContent).toMatch(/arms, resumes and new exposure/i);
    expect(region.textContent).toMatch(/short covers/i);
  }
});
