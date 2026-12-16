import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, it, expect, vi } from "vitest";
import { WorkerCapacity } from "./WorkerCapacity";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("checks capacity only on demand, disclosing exclusive jobs and clearing stale counts", async () => {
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
  fireEvent.click(screen.getByText("Research workers"));
  expect(fetcher).not.toHaveBeenCalled();
  const button = screen.getByRole("button", { name: "Check job capacity" });
  fireEvent.click(button);
  await screen.findByText(/1 of 2 running.*5 of 8 queued.*exclusive/i);
  expect(fetcher).toHaveBeenCalledWith(
    "/api/v1/research/capacity",
    expect.objectContaining({ credentials: "same-origin" }),
  );
  fireEvent.click(button);
  await screen.findByText(/capacity unknown/i);
  expect(screen.queryByText(/5 of 8 queued/)).toBeNull();
});
