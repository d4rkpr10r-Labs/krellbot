import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";
import { OperationsView } from "./OperationsView";
import type { OperationsClient, OperationsViewModel } from "./client";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function review() {
  const view: OperationsViewModel = {
    schema_version: "1", deployments: [], alerts: [],
    live: { schema_version: "1", live_enabled: false, authorized: [],
      kill_switch: { engaged: true, reason: "test", engaged_at: 100 },
      promotion_available: false, promotion_code: "live_disabled" },
  };
  const client: OperationsClient = {
    getOperations: vi.fn().mockResolvedValue(view), engageKill: vi.fn(),
    releaseKill: vi.fn().mockResolvedValue({ ok: true }), promote: vi.fn(),
    pauseEntries: vi.fn(), resumeEntries: vi.fn(), ackAlert: vi.fn(),
  };
  let next: unknown = { engaged: true, generation: 1 };
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path !== "/api/v1/operations/entry-freeze") return new Response(null, { status: 503 });
    const value = await next;
    return Response.json(value);
  }));
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}>
    <EntryFreezeBanner /><OperationsView client={client} />
  </EntryFreezeProvider>);
  await screen.findByText("New entries frozen");
  const button = await screen.findByTestId("ops-kill-release");
  await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false));
  return { client, button: button as HTMLButtonElement, set: (value: unknown) => { next = value; } };
}

async function attemptRelease(next: unknown) {
  const { client, button, set } = await review();
  set(next);
  fireEvent.click(button);
  return client;
}

it.each([
  { engaged: true, generation: 3 },
  { engaged: false, generation: 2 },
  { engaged: true, generation: null },
  { engaged: "true", generation: 1 },
])("does not send a release for a superseded or unreadable freeze %j", async next => {
  const client = await attemptRelease(next);
  await waitFor(() => expect(client.releaseKill).not.toHaveBeenCalled());
  expect((await screen.findByTestId("ops-kill-command-feedback")).textContent).toContain("Review the current freeze");
  expect(client.releaseKill).not.toHaveBeenCalled();
});

it("allows a release when the same freeze is still visible", async () => {
  const client = await attemptRelease({ engaged: true, generation: 1 });
  await waitFor(() => expect(client.releaseKill).toHaveBeenCalledTimes(1));
});

it("withholds the old reason and release until the newer freeze has its own Operations view", async () => {
  const { client, button, set } = await review();
  const reads = vi.mocked(client.getOperations);
  const prior = reads.mock.calls.length;
  reads.mockRejectedValue(new Error("busy"));
  set({ engaged: true, generation: 3 });
  fireEvent.focus(window);
  await waitFor(() => expect(reads.mock.calls.length).toBeGreaterThan(prior));
  expect(button.disabled).toBe(true);
  expect(screen.getByTestId("ops-kill-state").textContent).not.toContain("test");
  fireEvent.click(button);
  expect(client.releaseKill).not.toHaveBeenCalled();
});

it("cancels a late release preflight after another tab replaces the freeze", async () => {
  const { client, button, set } = await review();
  const reads = vi.mocked(client.getOperations);
  const prior = reads.mock.calls.length;
  let finish!: () => void;
  set(new Promise(resolve => { finish = () => resolve({ engaged: true, generation: 1 }); }));
  fireEvent.click(button);
  set({ engaged: true, generation: 3 });
  fireEvent.focus(window);
  await waitFor(() => expect(reads.mock.calls.length).toBeGreaterThan(prior));
  await act(async () => { finish(); });
  expect(client.releaseKill).not.toHaveBeenCalled();
  expect((await screen.findByTestId("ops-kill-command-feedback")).textContent).toContain("No command sent");
});
