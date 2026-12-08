/**
 * Advanced's paper status panel groups the run's controls where a person
 * looks (M41 "Run's controls where a person looks"): Pause new buys, Resume
 * new buys and Stop paper run form one "Control the run" group, Stop in the
 * destructive style (docs/design-system.md, Controls), and Refresh status
 * and Export sit apart from it. Labels, requests and their disclosures are
 * today's; only their placement changes.
 *
 * Every client here is an in-memory vi.fn() fake; no engine state is touched.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperCommandResult, PaperStatus } from "./client";
import { PAUSE_NEW_BUYS_DISCLOSURE, STOP_RUN_DISCLOSURE } from "./stopRunDisclosure";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const ARMED: PaperStatus = {
  schema_version: "1",
  armed: true,
  venue: "kraken",
  pair: "SUIUSD",
  entries_paused: false,
  mode: "paper",
  pack_id: "trend-follow",
};

function ok(code: string): PaperCommandResult {
  return { schema_version: "1", code, ok: true, message: code };
}

function client(): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue(ARMED),
    pauseEntries: vi.fn().mockResolvedValue(ok("entries_paused")),
    resumeEntries: vi.fn().mockResolvedValue(ok("entries_resumed")),
    disarm: vi.fn().mockResolvedValue(ok("disarmed")),
  } as PaperClient;
}

/** The M41.6 destructive pill selector (shell.css). */
const DESTRUCTIVE_BUTTON = 'button[class*="--danger"], button[class*="__danger"], button[class*="--destructive"]';

function describedText(control: HTMLElement): string {
  return (control.getAttribute("aria-describedby") ?? "")
    .split(/\s+/)
    .filter(Boolean)
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");
}

describe("Control the run", () => {
  it("groups Pause, Resume and Stop under one label, with Stop in the destructive style", async () => {
    render(<StatusPanel client={client()} />);
    const group = await screen.findByRole("group", { name: "Control the run" });
    const panel = screen.getByRole("region", { name: "Paper controls" });
    expect(panel.contains(group)).toBe(true);

    const names = within(group)
      .getAllByRole("button")
      .map((button) => button.textContent);
    expect(names).toEqual(["Pause new buys (doesn't sell)", "Resume new buys", "Stop paper run"]);

    const stop = within(group).getByRole("button", { name: "Stop paper run" });
    expect(stop.matches(DESTRUCTIVE_BUTTON)).toBe(true);
    for (const name of ["Pause new buys (doesn't sell)", "Resume new buys"]) {
      expect(within(group).getByRole("button", { name }).matches(DESTRUCTIVE_BUTTON)).toBe(false);
    }
  });

  it("keeps each control's disclosure inside the group", async () => {
    render(<StatusPanel client={client()} />);
    const group = await screen.findByRole("group", { name: "Control the run" });
    const pause = within(group).getByRole("button", { name: "Pause new buys (doesn't sell)" });
    const stop = within(group).getByRole("button", { name: "Stop paper run" });
    expect(describedText(pause)).toContain(PAUSE_NEW_BUYS_DISCLOSURE);
    expect(describedText(stop)).toContain(STOP_RUN_DISCLOSURE);
    expect(group.textContent).toContain(PAUSE_NEW_BUYS_DISCLOSURE);
    expect(group.textContent).toContain(STOP_RUN_DISCLOSURE);
  });

  it("puts Refresh status and Export outside the group, together", async () => {
    render(<StatusPanel client={client()} />);
    const group = await screen.findByRole("group", { name: "Control the run" });
    const refresh = screen.getByRole("button", { name: "Refresh status" });
    const exportButton = screen.getByTestId("paper-status-csv-export");
    expect(group.contains(refresh)).toBe(false);
    expect(group.contains(exportButton)).toBe(false);
    const tools = screen.getByTestId("paper-status-tools");
    expect(tools.contains(refresh)).toBe(true);
    expect(tools.contains(exportButton)).toBe(true);
    expect(refresh.matches(DESTRUCTIVE_BUTTON)).toBe(false);
  });

  it("sends today's requests for the panel's market from the group", async () => {
    const paper = client();
    render(<StatusPanel client={paper} />);
    const group = await screen.findByRole("group", { name: "Control the run" });

    fireEvent.click(within(group).getByRole("button", { name: "Pause new buys (doesn't sell)" }));
    await waitFor(() => {
      expect(paper.pauseEntries).toHaveBeenCalledWith("kraken", "SUIUSD");
    });
    await waitFor(() => {
      expect(within(group).getByRole("button", { name: "Resume new buys" }).hasAttribute("disabled")).toBe(false);
    });

    fireEvent.click(within(group).getByRole("button", { name: "Resume new buys" }));
    await waitFor(() => {
      expect(paper.resumeEntries).toHaveBeenCalledWith("kraken", "SUIUSD");
    });
    await waitFor(() => {
      expect(within(group).getByRole("button", { name: "Stop paper run" }).hasAttribute("disabled")).toBe(false);
    });

    fireEvent.click(within(group).getByRole("button", { name: "Stop paper run" }));
    await waitFor(() => {
      expect(paper.disarm).toHaveBeenCalledWith("kraken", "SUIUSD");
    });
    expect(paper.pauseEntries).toHaveBeenCalledTimes(1);
    expect(paper.resumeEntries).toHaveBeenCalledTimes(1);
    expect(paper.disarm).toHaveBeenCalledTimes(1);
  });
});
