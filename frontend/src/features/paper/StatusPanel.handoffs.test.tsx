import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient } from "./client";
import { adaptRehearsalStatus, type RehearsalClient } from "./rehearsalClient";

const rehearsalKey = "krellbot.disclosure.paper.rehearsal";

afterEach(() => {
  cleanup();
  window.localStorage.removeItem(rehearsalKey);
});

function clients() {
  const rehearsal: RehearsalClient = {
    getStatus: vi.fn().mockResolvedValue({
      schema_version: "1",
      label: "SYNTHETIC PAPER REHEARSAL — simulated fixture, not market data",
      status: "idle",
      cursor: 0,
      total_bars: 20,
      balances: { USD: "1000" },
      position: "0",
      resting_stop: null,
      recent_fills: [],
    }),
    start: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
    exit: vi.fn(),
    stop: vi.fn(),
  };
  const client: PaperClient = {
    getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
    listOwnedDrafts: vi.fn().mockResolvedValue([]),
    createRehearsalClient: () => rehearsal,
    arm: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  };
  return { client, rehearsal };
}

describe("Advanced Run handoffs", () => {
  it("shows rehearsal on request without starting anything or changing the next visit", async () => {
    window.localStorage.setItem(rehearsalKey, "0");
    const { client, rehearsal } = clients();
    const visit = render(<StatusPanel client={client} openRehearsal />);
    const summary = () => within(screen.getByTestId("paper-rehearsal-disclosure"))
      .getByRole("button", { name: /Synthetic paper rehearsal/ });
    await screen.findByTestId("rehearsal-command-start");
    expect(summary().getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(summary());
    expect(rehearsal.start).not.toHaveBeenCalled();
    expect(client.arm).not.toHaveBeenCalled();
    visit.unmount();

    render(<StatusPanel client={client} />);
    await screen.findByTestId("paper-arm-empty");
    expect(summary().getAttribute("aria-expanded")).toBe("false");
    expect(window.localStorage.getItem(rehearsalKey)).toBe("0");
  });

  it("offers a path to Strategies when no saved revisions can run", async () => {
    const { client } = clients();
    const open = vi.fn();
    render(<StatusPanel client={client} onOpenStrategies={open} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open Strategies" }));
    expect(open).toHaveBeenCalledTimes(1);
    expect(client.arm).not.toHaveBeenCalled();
  });

  it("keeps a stopped rehearsal available for review only", async () => {
    const { client, rehearsal } = clients();
    const idle = await rehearsal.getStatus();
    vi.mocked(rehearsal.getStatus).mockResolvedValue({ ...idle, status: "stopped" });
    render(<StatusPanel client={client} openRehearsal />);
    await screen.findByTestId("rehearsal-holdings-panel");
    expect((screen.getByTestId("rehearsal-command-start") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId("rehearsal-command-refresh") as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByTestId("rehearsal-sentence").textContent).not.toMatch(/start again|new start/);
  });

  it("selects the draft's available market after a retry and labels it with the pair", async () => {
    const { client } = clients();
    client.listOwnedDrafts = vi.fn().mockRejectedValueOnce(new Error("Read failed")).mockResolvedValue([{
      revision_id: "rev-1",
      strategy_id: "trend-follow",
      state: "validated",
      runnable: true,
      markets: [{ venue: "coinbase", pair: "BTC-USD" }],
    }]);
    render(<StatusPanel client={client} />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry revisions" }));
    const venue = await screen.findByTestId("paper-arm-venue") as HTMLSelectElement;
    expect(venue.value).toBe("coinbase");
    expect(venue.selectedOptions[0].textContent).toBe("Coinbase · BTC/USD");
    expect(venue.querySelector<HTMLOptionElement>('option[value="kraken"]')?.disabled).toBe(true);
    expect(client.arm).not.toHaveBeenCalled();
  });

  it("allows Stop after the engine reports a completed exit as paused", async () => {
    const { client, rehearsal } = clients();
    const idle = await rehearsal.getStatus();
    const result = adaptRehearsalStatus({ ...idle, status: "paused", outcome: "exited" });
    vi.mocked(rehearsal.getStatus).mockResolvedValue(result);
    render(<StatusPanel client={client} openRehearsal />);
    await screen.findByTestId("rehearsal-holdings-panel");
    expect(screen.getByTestId("rehearsal-sentence").textContent).toContain("closed its position");
    for (const command of ["start", "resume", "exit"]) {
      expect((screen.getByTestId(`rehearsal-command-${command}`) as HTMLButtonElement).disabled).toBe(true);
    }
    expect((screen.getByTestId("rehearsal-command-stop") as HTMLButtonElement).disabled).toBe(false);
  });
});
