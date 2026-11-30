import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SchedulerPanel, schedulerClock } from "./SchedulerPanel";
import { adaptSchedulerStatus, type OperationsClient, type SchedulerStatus } from "./client";

// A container has no OS scheduler; `krellbot service run --container` runs in
// its own container, and GET /api/v1/scheduler reports it with kind
// "container". The panel names it and offers no OS install for it.

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const LAST_TICK = 1_700_002_860;
const NEXT_TICK = 1_700_006_460;

function containerStatus(container: NonNullable<SchedulerStatus["container"]>): SchedulerStatus {
  return {
    schema_version: "1",
    installed: true,
    enabled: !container.stale,
    last_error: null,
    kind: "container",
    container,
  };
}

function makeClient(next: SchedulerStatus): OperationsClient {
  return {
    getOperations: vi.fn(),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
    getScheduler: vi.fn().mockResolvedValue(next),
    installScheduler: vi.fn(),
    enableScheduler: vi.fn(),
  };
}

async function statusLine(): Promise<string> {
  await waitFor(() => expect(screen.getByTestId("ops-scheduler-status")).toBeTruthy());
  return screen.getByTestId("ops-scheduler-status").textContent ?? "";
}

function expectNoOsControls(): void {
  expect(screen.queryByTestId("ops-scheduler-install")).toBeNull();
  expect(screen.queryByTestId("ops-scheduler-enable")).toBeNull();
  expect(screen.queryByText(/Installs the OS hourly tick unit/)).toBeNull();
  expect(screen.queryByText(/Not installed/)).toBeNull();
}

describe("SchedulerPanel with the container scheduler", () => {
  it("shows a running container scheduler plainly and offers no install", async () => {
    const client = makeClient(
      containerStatus({ stale: false, last_tick: LAST_TICK, next_tick: NEXT_TICK, quiet_s: 120 }),
    );
    render(<SchedulerPanel client={client} />);

    expect(await statusLine()).toBe(
      `Container scheduler: running · last tick ${schedulerClock(LAST_TICK)} · next check ${schedulerClock(NEXT_TICK)}`,
    );
    expectNoOsControls();
    expect(screen.queryByTestId("ops-scheduler-container-fix")).toBeNull();
  });

  it("says when a running container scheduler has not ticked yet", async () => {
    const client = makeClient(
      containerStatus({ stale: false, last_tick: null, next_tick: NEXT_TICK, quiet_s: 30 }),
    );
    render(<SchedulerPanel client={client} />);

    expect(await statusLine()).toBe(
      `Container scheduler: running · no tick yet · next check ${schedulerClock(NEXT_TICK)}`,
    );
  });

  it("says a stale container scheduler has not ticked and points to a restart, not an install", async () => {
    const client = makeClient(
      containerStatus({ stale: true, last_tick: LAST_TICK, next_tick: null, quiet_s: 3 * 3600 + 30 }),
    );
    render(<SchedulerPanel client={client} />);

    expect(await statusLine()).toBe("Container scheduler: no tick for 3 hours");
    expect(screen.getByTestId("ops-scheduler-container-fix").textContent).toBe(
      "Restart the scheduler container.",
    );
    expectNoOsControls();
  });

  it("counts a long silence in days", async () => {
    const client = makeClient(
      containerStatus({ stale: true, last_tick: null, next_tick: null, quiet_s: 3 * 86400 }),
    );
    render(<SchedulerPanel client={client} />);

    expect(await statusLine()).toBe("Container scheduler: no tick for 3 days");
  });
});

describe("adaptSchedulerStatus with the container scheduler", () => {
  it("keeps the container kind and its times", () => {
    const raw = {
      schema_version: "1",
      installed: true,
      enabled: true,
      last_error: null,
      kind: "container",
      container: { stale: false, last_tick: LAST_TICK, next_tick: NEXT_TICK, quiet_s: 120 },
    };
    expect(adaptSchedulerStatus(raw)).toEqual(raw);
  });

  it("leaves an OS scheduler in its closed shape", () => {
    const raw = { schema_version: "1", installed: true, enabled: false, last_error: null };
    expect(Object.keys(adaptSchedulerStatus(raw)).sort()).toEqual(
      ["enabled", "installed", "last_error", "schema_version"],
    );
  });

  it("drops a malformed container block", () => {
    const adapted = adaptSchedulerStatus({
      schema_version: "1",
      installed: true,
      enabled: true,
      last_error: null,
      kind: "container",
      container: { stale: "no", quiet_s: "lots" },
    });
    expect(adapted.kind).toBeUndefined();
    expect(adapted.container).toBeUndefined();
  });
});
