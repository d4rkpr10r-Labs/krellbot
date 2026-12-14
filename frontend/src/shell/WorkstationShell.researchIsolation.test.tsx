import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ResearchClient, ResearchViewProps } from "../features/research/ResearchView";
import { WorkstationShell } from "./WorkstationShell";

const reads = vi.hoisted(() => vi.fn());
vi.mock("../features/research/ResearchView", () => ({
  ResearchView({ client, onOpenMarkets }: ResearchViewProps) {
    reads(client);
    return <button onClick={onOpenMarkets} type="button">Browse from research</button>;
  },
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps the research portal on unrelated updates and supplies the new client on replacement", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  window.history.replaceState(null, "", "/?view=research");
  const client: ResearchClient = {
    submitRun: vi.fn(), getResult: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), getResultDownload: vi.fn(),
  };
  const view = render(<WorkstationShell researchClient={client} />);
  const button = await screen.findByRole("button", { name: "Browse from research" });
  expect(reads).toHaveBeenCalledWith(client);
  reads.mockClear();
  view.rerender(<WorkstationShell researchClient={client} />);
  expect(reads).not.toHaveBeenCalled();
  const replacement = { ...client, getResult: vi.fn() };
  view.rerender(<WorkstationShell researchClient={replacement} />);
  expect(reads).toHaveBeenCalledExactlyOnceWith(replacement);
  fireEvent.click(button);
  expect(window.location.search).toContain("view=markets");
});
