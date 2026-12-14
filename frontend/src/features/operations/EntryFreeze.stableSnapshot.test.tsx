import { act, cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EntryFreezeProvider, useEntryFreeze } from "./EntryFreeze";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function advance(ms = 5_000) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

async function observe() {
  vi.useFakeTimers();
  let response: unknown = { generation: 0, engaged: false };
  const reads = vi.fn(async (_path: string) => Response.json(response));
  vi.stubGlobal("fetch", reads);
  const renders: NonNullable<ReturnType<typeof useEntryFreeze>>[] = [];
  function Consumer() {
    renders.push(useEntryFreeze()!);
    return null;
  }
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}><Consumer /></EntryFreezeProvider>);
  await advance(0);
  return { reads, renders, current: () => renders.at(-1)!, reply: (value: unknown) => { response = value; } };
}

it("keeps polling a clear gate without rendering consumers for identical replies", async () => {
  const { reads, renders, current } = await observe();
  const first = current();
  expect(first.state).toEqual({ generation: 0, engaged: false });
  expect(renders).toHaveLength(2); // Before and after the initial read.
  for (let i = 0; i < 7; i++) await advance();
  await act(async () => { fireEvent.focus(window); });
  await act(async () => { first.refresh(); });
  expect(reads.mock.calls.map(([url]) => url)).toEqual(Array(10).fill("/api/v1/operations/entry-freeze"));
  expect(renders).toHaveLength(2);
  expect(current()).toBe(first);
});

it("reports stale reads and recovery even when the gate itself has not changed", async () => {
  const { reads, renders, current, reply } = await observe();
  const initial = current().state;
  reply({ generation: 0, engaged: 0 });
  await advance();
  expect(current().stale).toBe(true);
  expect(current().state).toBe(initial);
  reads.mockRejectedValueOnce(new Error("offline"));
  await advance();
  expect(renders).toHaveLength(3);
  reply({ generation: 0, engaged: false });
  await advance();
  expect(current().stale).toBe(false);
  expect(current().state).toBe(initial);
  expect(renders).toHaveLength(4);
});

it("publishes changes to either field including a legacy kill and loss of the generation", async () => {
  const { renders, current, reply } = await observe();
  for (const state of [
    { generation: 0, engaged: true },
    { generation: 1, engaged: true },
    { generation: null, engaged: true },
    { generation: 2, engaged: false },
  ]) {
    const prior = current().state;
    reply(state);
    await advance();
    expect(current().state).not.toBe(prior);
    expect(current().state).toEqual(state);
    expect(current().stale).toBe(false);
  }
  expect(renders).toHaveLength(6);
});
