import { Profiler } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StatusPanel, type PaperArmDraftSummary, type PaperClient, type PaperStatus } from "./StatusPanel";

afterEach(cleanup);

const draft: PaperArmDraftSummary = {
  revision_id: "first-run", label: "starter", runnable: true,
  strategy_id:"starter", state:"validated", pair:"ETH-USD",
  markets: [{ venue: "coinbase", pair: "ETH-USD" }],
};

function desk(listOwnedDrafts: () => Promise<PaperArmDraftSummary[]>) {
  return {
    getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
    listOwnedDrafts: vi.fn(listOwnedDrafts),
    arm: vi.fn(),
  } as unknown as PaperClient;
}

it("opens a ready first-run form without committing a redundant loading view", async () => {
  const client = desk(() => Promise.resolve([{ ...draft, revision_id: "wrong", runnable: false }, draft]));
  const loading: boolean[] = [];
  render(<Profiler id="first run" onRender={() => {
    loading.push(screen.queryByTestId("paper-arm-loading") !== null);
  }}><StatusPanel client={client} /></Profiler>);
  expect(await screen.findByTestId("paper-arm-submit")).toBeDefined();
  expect(loading).not.toContain(true);
  expect((screen.getByTestId("paper-arm-revision") as HTMLSelectElement).value).toBe("first-run");
  expect(client.listOwnedDrafts).toHaveBeenCalledTimes(1);
  expect(client.arm).not.toHaveBeenCalled();
});

it("keeps a pending listing visible and does not use an earlier client's answer", async () => {
  let release!: (rows: PaperArmDraftSummary[]) => void;
  const first = desk(() => new Promise(resolve => { release = resolve; }));
  const second = desk(() => Promise.resolve([{ ...draft, revision_id: "current" }]));
  const view = render(<StatusPanel client={first} />);
  await screen.findByTestId("paper-arm-loading");
  expect(first.listOwnedDrafts).toHaveBeenCalledTimes(1);
  expect(screen.queryByTestId("paper-arm-submit")).toBeNull();
  view.rerender(<StatusPanel client={second} />);
  await screen.findByTestId("paper-arm-submit");
  await act(async () => release([draft]));
  expect((screen.getByTestId("paper-arm-revision") as HTMLSelectElement).value).toBe("current");
  expect(second.listOwnedDrafts).toHaveBeenCalledTimes(1);
});

it("withholds the old revision until the replacement client confirms status and a new list", async () => {
  const first = desk(() => Promise.resolve([draft]));
  let statusReady!: () => void;
  let listReady!: (rows: PaperArmDraftSummary[]) => void;
  const second = desk(() => new Promise(resolve => { listReady = resolve; }));
  second.getStatus = vi.fn(() => new Promise<PaperStatus>(resolve => {
    statusReady = () => resolve({ schema_version: "1", armed: false });
  }));
  const view = render(<StatusPanel client={first} />);
  await screen.findByTestId("paper-arm-submit");
  view.rerender(<StatusPanel client={second} />);
  expect(screen.queryByTestId("paper-arm-submit")).toBeNull();
  expect(second.listOwnedDrafts).not.toHaveBeenCalled();
  await act(async () => statusReady());
  await screen.findByTestId("paper-arm-loading");
  expect(screen.queryByTestId("paper-arm-submit")).toBeNull();
  await act(async () => listReady([{ ...draft, revision_id: "current" }]));
  const submit = await screen.findByTestId("paper-arm-submit");
  expect((screen.getByTestId("paper-arm-revision") as HTMLSelectElement).value).toBe("current");
  expect(second.listOwnedDrafts).toHaveBeenCalledTimes(1);
  expect((submit as HTMLButtonElement).disabled).toBe(false);
  fireEvent.click(submit);
  await waitFor(() => expect(second.arm).toHaveBeenCalledWith(
    expect.objectContaining({revision_id:"current", venue:"coinbase"}),
  ));
  expect(first.arm).not.toHaveBeenCalled();
});

it("accepts the new client's read when a refresh arrives with the switch", async () => {
  const first = desk(() => Promise.resolve([draft]));
  const second = desk(() => Promise.resolve([{ ...draft, revision_id: "second" }]));
  const view = render(<StatusPanel client={first} />);
  await screen.findByTestId("paper-arm-submit");
  view.rerender(<StatusPanel client={second} refreshKey={1} />);
  const current = await screen.findByTestId("paper-arm-revision") as HTMLSelectElement;
  expect(current.value).toBe("second");
  expect(second.listOwnedDrafts).toHaveBeenCalledTimes(1);
});

it("returning through a pending client requires fresh status before offering Start", async () => {
  const first = desk(() => Promise.resolve([draft]));
  const pending = desk(() => Promise.resolve([draft]));
  let confirm!: () => void;
  const wait = () => new Promise<PaperStatus>(resolve => {
    confirm = () => resolve({ schema_version: "1", armed: false });
  });
  pending.getStatus = vi.fn(wait);
  const view = render(<StatusPanel client={first} />);
  await screen.findByTestId("paper-arm-submit");
  view.rerender(<StatusPanel client={pending} />);
  const late = confirm;
  first.getStatus = vi.fn(wait);
  view.rerender(<StatusPanel client={first} />);
  expect(screen.queryByTestId("paper-arm-submit")).toBeNull();
  await act(async () => late());
  expect(screen.queryByTestId("paper-arm-submit")).toBeNull();
  expect(pending.listOwnedDrafts).not.toHaveBeenCalled();
  expect(first.listOwnedDrafts).toHaveBeenCalledTimes(1);
  await act(async () => confirm());
  await screen.findByTestId("paper-arm-submit");
  expect(first.listOwnedDrafts).toHaveBeenCalledTimes(2);
});

it("uses the current preferred revision and its venue after a new handoff", async () => {
  const alternate = { ...draft, revision_id: "other", markets: [{venue: "kraken", pair: "SUIUSD"}] };
  const client = desk(() => Promise.resolve([draft, alternate]));
  const view = render(<StatusPanel client={client} preferredRevisionId="other" />);
  const selected = await screen.findByTestId("paper-arm-revision") as HTMLSelectElement;
  expect(selected.value).toBe("other");
  view.rerender(<StatusPanel client={client} preferredRevisionId="first-run" />);
  await waitFor(() => expect(selected.value).toBe("first-run"));
  fireEvent.click(screen.getByTestId("paper-arm-submit"));
  await waitFor(() => expect(client.arm).toHaveBeenCalledWith(
    expect.objectContaining({ revision_id: "first-run", venue: "coinbase" }),
  ));
});
