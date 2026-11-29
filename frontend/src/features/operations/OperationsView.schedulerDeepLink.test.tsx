/**
 * Operations → Scheduler is where "Turn on the hourly check" lands (M39.38).
 *
 * - `/?view=operations&focus=scheduler` opens the Scheduler section and puts
 *   keyboard focus on its install control (Enable, once installed), then
 *   drops `focus` from the address so a reload or another view doesn't repeat
 *   it.
 * - The section's label says why it matters while a paper run is armed, and
 *   keeps "Optional" while nothing is armed.
 */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resolveViewFromSearch } from "../../shell/route";
import { OperationsView } from "./OperationsView";
import type { DeploymentRow, OperationsClient, OperationsViewModel, SchedulerStatus } from "./client";
import { SCHEDULER_SETUP_HREF, schedulerFocusRequested } from "./schedulerFocus";

const OPTIONAL = "Optional OS hourly tick unit. Paper ticks only in this release.";
const NEEDED = "Needed for armed paper runs to check on their own.";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
  vi.restoreAllMocks();
});

function paperRun(over: Partial<DeploymentRow> = {}): DeploymentRow {
  return {
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    pack_version: "1",
    mode: "paper",
    entries_paused: false,
    promotion: { available: false, code: "live_promotion_owner_deferred" },
    ...over,
  };
}

function view(deployments: DeploymentRow[] = []): OperationsViewModel {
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

function scheduler(over: Partial<SchedulerStatus> = {}): SchedulerStatus {
  return { schema_version: "1", installed: false, enabled: false, last_error: null, ...over };
}

function makeClient(read: OperationsViewModel, schedulerRead: SchedulerStatus = scheduler()): OperationsClient {
  return {
    getOperations: vi.fn().mockResolvedValue(read),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
    getScheduler: vi.fn().mockResolvedValue(schedulerRead),
    installScheduler: vi.fn(),
    enableScheduler: vi.fn(),
  };
}

function schedulerBody(): HTMLElement {
  return screen.getByTestId("ops-scheduler-panel-body");
}

function schedulerSummary(): string {
  return screen.getByTestId("ops-scheduler-panel-toggle").textContent ?? "";
}

describe("the Scheduler deep link", () => {
  it("is a link to Operations that asks for the Scheduler", () => {
    const search = new URL(SCHEDULER_SETUP_HREF, "http://127.0.0.1").search;
    expect(SCHEDULER_SETUP_HREF).toBe("/?view=operations&focus=scheduler");
    expect(resolveViewFromSearch(search)).toBe("operations");
    expect(schedulerFocusRequested(search)).toBe(true);
    expect(schedulerFocusRequested("?view=operations")).toBe(false);
  });

  it("opens the Scheduler and focuses its install control", async () => {
    window.history.replaceState(null, "", SCHEDULER_SETUP_HREF);
    render(<OperationsView client={makeClient(view([paperRun()]))} />);

    const install = await screen.findByTestId("ops-scheduler-install");
    await waitFor(() => {
      expect(document.activeElement).toBe(install);
    });
    expect(schedulerBody().hidden).toBe(false);
    expect(screen.getByTestId("ops-scheduler-panel-toggle").getAttribute("aria-expanded")).toBe("true");
    expect(within(schedulerBody()).getByTestId("ops-scheduler-status").textContent).toBe("Not installed.");
  });

  it("focuses Enable when the hourly check is installed but off", async () => {
    window.history.replaceState(null, "", SCHEDULER_SETUP_HREF);
    render(<OperationsView client={makeClient(view([paperRun()]), scheduler({ installed: true }))} />);

    const enable = await screen.findByTestId("ops-scheduler-enable");
    await waitFor(() => {
      expect(document.activeElement).toBe(enable);
    });
  });

  it("opens the Scheduler even when the person collapsed it before", async () => {
    window.localStorage.setItem("krellbot.disclosure.ops.scheduler", "0");
    window.history.replaceState(null, "", SCHEDULER_SETUP_HREF);
    render(<OperationsView client={makeClient(view([paperRun()]))} />);

    const install = await screen.findByTestId("ops-scheduler-install");
    await waitFor(() => {
      expect(document.activeElement).toBe(install);
    });
    expect(schedulerBody().hidden).toBe(false);
  });

  it("drops focus from the address once it has landed, and keeps the view", async () => {
    window.history.replaceState(null, "", SCHEDULER_SETUP_HREF);
    render(<OperationsView client={makeClient(view([paperRun()]))} />);

    const install = await screen.findByTestId("ops-scheduler-install");
    await waitFor(() => {
      expect(document.activeElement).toBe(install);
    });
    expect(window.location.search).toBe("?view=operations");
  });

  it("leaves the Scheduler collapsed and unfocused without the link", async () => {
    window.history.replaceState(null, "", "/?view=operations");
    const client = makeClient(view([paperRun()]));
    render(<OperationsView client={client} />);

    await screen.findByTestId("ops-scheduler-panel");
    await waitFor(() => {
      expect(client.getScheduler).toHaveBeenCalled();
    });
    expect(schedulerBody().hidden).toBe(true);
    expect(document.activeElement).not.toBe(screen.queryByTestId("ops-scheduler-install"));
  });
});

describe("the Scheduler label", () => {
  it("says the hourly check is needed while a paper run is armed", async () => {
    render(<OperationsView client={makeClient(view([paperRun()]))} />);

    await screen.findByTestId("ops-scheduler-panel");
    expect(schedulerSummary()).toContain(NEEDED);
    expect(schedulerSummary()).not.toContain("Optional");
  });

  it("keeps Optional while nothing is armed", async () => {
    render(<OperationsView client={makeClient(view([]))} />);

    await screen.findByTestId("ops-scheduler-panel");
    expect(schedulerSummary()).toContain(OPTIONAL);
    expect(schedulerSummary()).not.toContain(NEEDED);
  });

  it("keeps Optional while only a live run is armed", async () => {
    render(<OperationsView client={makeClient(view([paperRun({ mode: "live" })]))} />);

    await screen.findByTestId("ops-scheduler-panel");
    expect(schedulerSummary()).toContain(OPTIONAL);
  });
});
