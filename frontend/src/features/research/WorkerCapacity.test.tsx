import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, it, expect, vi } from "vitest";
import { WorkerCapacity } from "./WorkerCapacity";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("checks capacity only on demand, says when a job runs alone and clears stale counts", async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        schema_version: "1",
        workers: 2,
        queue_limit: 8,
        running: 1,
        queued: 5,
        exclusive: true,
      }),
    })
    .mockResolvedValueOnce({ ok: true, json: async () => ({}) });
  vi.stubGlobal("fetch", fetcher);
  render(<WorkerCapacity />);
  fireEvent.click(screen.getByText("How many jobs can run at once"));
  expect(fetcher).not.toHaveBeenCalled();
  screen.getByText(/share one processor core.*the whole set ends later than on one worker/);
  const button = screen.getByRole("button", { name: "Check job capacity" });
  fireEvent.click(button);
  await screen.findByText("Last check: 1 of 2 running, 5 of 8 waiting. The running job runs alone.");
  expect(fetcher).toHaveBeenCalledWith(
    "/api/v1/research/capacity",
    expect.objectContaining({ credentials: "same-origin" }),
  );
  fireEvent.click(button);
  await screen.findByText(/capacity unknown/i);
  expect(screen.queryByText(/5 of 8 waiting/)).toBeNull();
});

it("reads a refused check as unknown, never as counts", async () => {
  const fetcher = vi.fn().mockResolvedValue({
    ok: false,
    status: 403,
    json: async () => ({ schema_version: "1", workers: 1, queue_limit: 4, running: 0, queued: 0, exclusive: false }),
  });
  vi.stubGlobal("fetch", fetcher);
  render(<WorkerCapacity />);
  fireEvent.click(screen.getByText("How many jobs can run at once"));
  fireEvent.click(screen.getByRole("button", { name: "Check job capacity" }));
  await screen.findByText("Job capacity unknown. Check your workstation connection.");
  expect(screen.queryByText(/Last check/)).toBeNull();
});
