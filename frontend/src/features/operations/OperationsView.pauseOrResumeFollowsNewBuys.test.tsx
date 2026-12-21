/**
 * Operations' Pause and Resume follow the run's new-buys state as the
 * engine reports it: only the control that changes it is enabled, and the
 * state reads as a sentence beside them. When the read does not say, Pause,
 * the protective control, stays offered (pausing again changes nothing),
 * Resume stays off, and the sentence says why. The requests the controls
 * send are the same as before.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OperationsView } from "./OperationsView";
import { createHttpClient } from "./client";
import { deploymentCsvRow } from "./deploymentCsv";
import type { DeploymentRow, OperationsClient, OperationsViewModel } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function deployment(over: Partial<DeploymentRow> = {}): DeploymentRow {
  return {
    venue: "kraken",
    pair: "SUIUSD",
    pack_id: "trend-follow",
    pack_version: "1.0.0",
    mode: "paper",
    entries_paused: false,
    promotion: { available: false, code: "live_disabled" },
    ...over,
  };
}

function view(deployments: DeploymentRow[]): OperationsViewModel {
  return {
    schema_version: "1",
    live: {
      schema_version: "1",
      live_enabled: false,
      authorized: [],
      kill_switch: { engaged: false, reason: null, engaged_at: null },
      promotion_available: false,
      promotion_code: "live_promotion_owner_deferred",
    },
    deployments,
    alerts: [],
  };
}

function makeClient(row: DeploymentRow): OperationsClient {
  return {
    getOperations: vi.fn().mockResolvedValue(view([row])),
    promote: vi.fn(),
    pauseEntries: vi.fn().mockResolvedValue({ schema_version: "1", code: "entries_paused", ok: true }),
    resumeEntries: vi.fn().mockResolvedValue({ schema_version: "1", code: "entries_resumed", ok: true }),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
  };
}

async function controls(): Promise<{
  row: HTMLElement;
  pause: HTMLButtonElement;
  resume: HTMLButtonElement;
  state: HTMLElement;
}> {
  const row = await screen.findByTestId("ops-deployment-kraken-SUIUSD");
  const pause = within(row).getByRole("button", { name: "Pause new buys" }) as HTMLButtonElement;
  const resume = within(row).getByRole("button", { name: "Resume new buys" }) as HTMLButtonElement;
  const state = within(row).getByTestId("ops-entries-state-kraken-SUIUSD");
  return { row, pause, resume, state };
}

describe("Operations' Pause and Resume follow the run's new buys", () => {
  it("offers only Pause while new buys are active, and says so in words", async () => {
    render(<OperationsView client={makeClient(deployment({ entries_paused: false }))} />);
    const { pause, resume, state } = await controls();
    expect(state.textContent).toBe("New buys are active.");
    expect(pause.disabled).toBe(false);
    expect(resume.disabled).toBe(true);
  });

  it("offers only Resume while new buys are paused, and says so in words", async () => {
    render(<OperationsView client={makeClient(deployment({ entries_paused: true }))} />);
    const { pause, resume, state } = await controls();
    expect(state.textContent).toBe("New buys are paused.");
    expect(pause.disabled).toBe(true);
    expect(resume.disabled).toBe(false);
  });

  it("keeps Pause and only Pause offered when the read does not say, and says why instead of guessing", async () => {
    const client = makeClient(deployment({ entries_paused: null }));
    render(<OperationsView client={client} />);
    const { pause, resume, state, row } = await controls();
    expect(pause.disabled).toBe(false);
    expect(resume.disabled).toBe(true);
    expect(state.textContent).toBe(
      "Krellbot could not read whether new buys are on. Pause is still offered; Resume stays off until it can. Refresh to read it again.",
    );
    // Neither state is claimed.
    expect(row.textContent).not.toMatch(/\bactive\b|\bpaused\b/i);

    fireEvent.click(resume);
    await new Promise((resolve) => setTimeout(resolve, 25));
    expect(client.resumeEntries).not.toHaveBeenCalled();

    // The protective control sends the same request as ever.
    fireEvent.click(pause);
    await waitFor(() => {
      expect(client.pauseEntries).toHaveBeenCalledWith("kraken", "SUIUSD");
    });
    expect(client.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("ties both controls to the sentence that says why one is off", async () => {
    render(<OperationsView client={makeClient(deployment({ entries_paused: true }))} />);
    const { pause, resume, state } = await controls();
    expect(state.id).not.toBe("");
    expect(pause.getAttribute("aria-describedby")).toBe(state.id);
    expect(resume.getAttribute("aria-describedby")).toBe(state.id);
  });

  it("a click on the control that is off sends nothing", async () => {
    const client = makeClient(deployment({ entries_paused: false }));
    render(<OperationsView client={client} />);
    const { resume } = await controls();
    fireEvent.click(resume);
    await new Promise((resolve) => setTimeout(resolve, 25));
    expect(client.resumeEntries).not.toHaveBeenCalled();
  });

  it("sends the same Pause request as before and reads the run again, which then offers Resume", async () => {
    const client = makeClient(deployment({ entries_paused: false }));
    vi.mocked(client.getOperations)
      .mockResolvedValueOnce(view([deployment({ entries_paused: false })]))
      .mockResolvedValue(view([deployment({ entries_paused: true })]));
    render(<OperationsView client={client} />);
    const { pause } = await controls();
    fireEvent.click(pause);
    await waitFor(() => {
      expect(client.pauseEntries).toHaveBeenCalledWith("kraken", "SUIUSD");
    });
    await waitFor(() => {
      expect(screen.getByTestId("ops-entries-state-kraken-SUIUSD").textContent).toBe(
        "New buys are paused.",
      );
    });
    const after = await controls();
    expect(after.pause.disabled).toBe(true);
    expect(after.resume.disabled).toBe(false);
    expect(client.pauseEntries).toHaveBeenCalledTimes(1);
    expect(client.resumeEntries).not.toHaveBeenCalled();
  });

  it("sends the same Resume request as before and reads the run again, which then offers Pause", async () => {
    const client = makeClient(deployment({ entries_paused: true }));
    vi.mocked(client.getOperations)
      .mockResolvedValueOnce(view([deployment({ entries_paused: true })]))
      .mockResolvedValue(view([deployment({ entries_paused: false })]));
    render(<OperationsView client={client} />);
    const { resume } = await controls();
    fireEvent.click(resume);
    await waitFor(() => {
      expect(client.resumeEntries).toHaveBeenCalledWith("kraken", "SUIUSD");
    });
    await waitFor(() => {
      expect(screen.getByTestId("ops-entries-state-kraken-SUIUSD").textContent).toBe(
        "New buys are active.",
      );
    });
    const after = await controls();
    expect(after.pause.disabled).toBe(false);
    expect(after.resume.disabled).toBe(true);
    expect(client.resumeEntries).toHaveBeenCalledTimes(1);
    expect(client.pauseEntries).not.toHaveBeenCalled();
  });
});

describe("the operations read keeps a missing new-buys state unknown", () => {
  function served(entries: Record<string, unknown>): Response {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        schema_version: "1",
        live: { live_enabled: false, authorized: [], kill_switch: {}, promotion_available: false },
        deployments: [
          {
            venue: "kraken",
            pair: "SUIUSD",
            pack_id: "trend-follow",
            pack_version: "1.0.0",
            mode: "paper",
            promotion: { available: false, code: "live_disabled" },
            ...entries,
          },
        ],
        alerts: [],
      }),
    } as Response;
  }

  it.each([
    ["true", { entries_paused: true }, true],
    ["false", { entries_paused: false }, false],
    ["missing", {}, null],
    ["not a boolean", { entries_paused: "yes" }, null],
  ])("reads an entries_paused that is %s as the engine sent it, or unknown", async (_, entries, expected) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(served(entries)));
    const read = await createHttpClient().getOperations();
    expect(read.deployments[0]?.entries_paused).toBe(expected);
  });
});

describe("the deployments export does not guess an unread new-buys state", () => {
  it("writes it as unknown, not active", () => {
    expect(deploymentCsvRow(deployment({ entries_paused: null }))).toEqual([
      "trend-follow",
      "kraken",
      "SUIUSD",
      "paper",
      "unknown",
    ]);
  });
});
