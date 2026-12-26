import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ResearchClient, ResearchViewProps } from "../features/research/ResearchView";
import { WorkstationShell } from "./WorkstationShell";

const reads = vi.hoisted(() => vi.fn());
vi.mock("../features/research/ResearchView", () => ({
  ResearchView({ client, onOpenMarkets, openedJob }: ResearchViewProps) {
    reads(client, openedJob);
    return <button onClick={onOpenMarkets} type="button">Browse from research</button>;
  },
}));
// Jobs opens a finished run the way its result button does.
vi.mock("./JobsDrawer", () => ({
  JobsDrawer({ onOpenResult }: { onOpenResult?: (id: string) => void }) {
    return (
      <>
        <button type="button" onClick={() => onOpenResult?.("run-a")}>Open run a</button>
        <button type="button" onClick={() => onOpenResult?.("run-b")}>Open run b</button>
      </>
    );
  },
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function researchClient(): ResearchClient {
  return { submitRun: vi.fn(), getResult: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), getResultDownload: vi.fn() };
}

it("keeps the research portal on unrelated updates and supplies the new client on replacement", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  window.history.replaceState(null, "", "/?view=research");
  const client = researchClient();
  const view = render(<WorkstationShell researchClient={client} />);
  const button = await screen.findByRole("button", { name: "Browse from research" });
  expect(reads).toHaveBeenCalledWith(client, null);
  reads.mockClear();
  view.rerender(<WorkstationShell researchClient={client} />);
  expect(reads).not.toHaveBeenCalled();
  const replacement = { ...client, getResult: vi.fn() };
  view.rerender(<WorkstationShell researchClient={replacement} />);
  expect(reads).toHaveBeenCalledExactlyOnceWith(replacement, null);
  fireEvent.click(button);
  expect(window.location.search).toContain("view=markets");
});

it("hands research each job opened from Jobs, including the same run opened again", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  window.history.replaceState(null, "", "/?view=research");
  render(<WorkstationShell researchClient={researchClient()} />);
  await screen.findByRole("button", { name: "Browse from research" });
  const opened = () => reads.mock.calls.map(([, job]) => job as { id: string } | null);
  reads.mockClear();
  fireEvent.click(screen.getByRole("button", { name: "Open run a" }));
  expect(opened().map(job => job?.id)).toEqual(["run-a"]);
  const first = opened()[0];
  reads.mockClear();
  fireEvent.click(screen.getByRole("button", { name: "Open run a" }));
  expect(opened().map(job => job?.id)).toEqual(["run-a"]);
  expect(opened()[0]).not.toBe(first);
  reads.mockClear();
  fireEvent.click(screen.getByRole("button", { name: "Open run b" }));
  expect(opened().map(job => job?.id)).toEqual(["run-b"]);
});

it("draws research again on the first shell update in a new local year", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  window.history.replaceState(null, "", "/?view=research");
  const now = vi.spyOn(Date, "now").mockReturnValue(new Date(2026, 11, 31, 23, 59).getTime());
  try {
    const client = researchClient();
    const view = render(<WorkstationShell researchClient={client} />);
    await screen.findByRole("button", { name: "Browse from research" });
    reads.mockClear();
    view.rerender(<WorkstationShell researchClient={client} />);
    expect(reads).not.toHaveBeenCalled();
    now.mockReturnValue(new Date(2027, 0, 1, 0, 1).getTime());
    view.rerender(<WorkstationShell researchClient={client} />);
    expect(reads).toHaveBeenCalledTimes(1);
  } finally {
    now.mockRestore();
  }
});
