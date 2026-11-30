/**
 * A stale read never replaces a newer one when Run is selected again. A
 * bump while a panel's first read is in flight is skipped (that read is
 * fresh), and when two reads overlap only the newest answer is shown, in
 * whichever order they land.
 */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ArmedRecordsList } from "./ArmedRecordsList";
import { FleetArmedList } from "./FleetArmedList";
import { LastRunsPanel } from "./LastRunsPanel";
import type {
  FleetArmedClient,
  FleetArmedDeployment,
  FleetArmedView,
  PaperArmedClient,
  PaperArmedView,
  PaperClient,
  PaperHistory,
  PaperRunsClient,
} from "./client";

afterEach(() => {
  cleanup();
});

async function settle(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
}

/** A read whose every answer waits until the test gives it. */
function heldReads<T>() {
  const answers: Array<(value: T) => void> = [];
  const read = vi.fn(() => new Promise<T>((resolve) => answers.push(resolve)));
  const answer = async (index: number, value: T): Promise<void> => {
    await act(async () => {
      answers[index](value);
    });
  };
  return { read, answer };
}

function fleet(ticks: number): FleetArmedView {
  const row: FleetArmedDeployment = {
    venue: "kraken",
    pair: "SOLUSD",
    mode: "paper",
    pack_id: "mode-dca",
    entries_paused: false,
    last_tick_ts_ms: 1_700_000_000_000 + ticks,
    last_tick_result: `${ticks} ticks, no refusal`,
    last_refusal_code: null,
    detail_href: "/?view=workstation&venue=kraken&pair=SOLUSD",
  };
  return { schema_version: "1", armed: true, deployments: [row] };
}

function armed(paused: boolean): PaperArmedView {
  return {
    schema_version: "1",
    armed: true,
    records: [{ venue: "kraken", pair: "SOLUSD", mode: "paper", pack_id: "mode-dca", entries_paused: paused }],
  };
}

function fleetResult(): string {
  return screen.getByTestId("fleet-armed-last-result").textContent ?? "";
}

function armedRow(): string {
  return screen.getByTestId("paper-armed-row").textContent ?? "";
}

describe("the fleet never shows a stale read", () => {
  it("skips a bump while its first read is in flight", async () => {
    const { read, answer } = heldReads<FleetArmedView>();
    const client = { listFleet: read } as FleetArmedClient;
    const view = render(<FleetArmedList client={client} runRefreshKey={0} />);
    view.rerender(<FleetArmedList client={client} runRefreshKey={1} />);
    await settle();
    expect(read).toHaveBeenCalledTimes(1);
    await answer(0, fleet(14));
    expect(fleetResult()).toBe("14 ticks, no refusal");
    await settle();
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("keeps the newest of two overlapping reads, whichever lands last", async () => {
    const { read, answer } = heldReads<FleetArmedView>();
    const client = { listFleet: read } as FleetArmedClient;
    const view = render(<FleetArmedList client={client} refreshKey={0} runRefreshKey={0} />);
    await answer(0, fleet(14));

    // An after-command read, then selecting Run again; the older answer lands last.
    view.rerender(<FleetArmedList client={client} refreshKey={1} runRefreshKey={0} />);
    view.rerender(<FleetArmedList client={client} refreshKey={1} runRefreshKey={1} />);
    expect(read).toHaveBeenCalledTimes(3);
    await answer(2, fleet(16));
    await answer(1, fleet(15));
    expect(fleetResult()).toBe("16 ticks, no refusal");

    // Selecting Run again, then an after-command read; the older answer lands last.
    await settle();
    view.rerender(<FleetArmedList client={client} refreshKey={1} runRefreshKey={2} />);
    view.rerender(<FleetArmedList client={client} refreshKey={2} runRefreshKey={2} />);
    expect(read).toHaveBeenCalledTimes(5);
    await answer(4, fleet(18));
    await answer(3, fleet(17));
    expect(fleetResult()).toBe("18 ticks, no refusal");
  });
});

describe("the armed records never show a stale read", () => {
  function client(read: ReturnType<typeof vi.fn>) {
    return {
      listArmed: read,
      getStatus: vi.fn(),
      pauseEntries: vi.fn(),
      resumeEntries: vi.fn(),
      disarm: vi.fn(),
    } as unknown as PaperClient & PaperArmedClient;
  }

  it("skips a bump while its first read is in flight", async () => {
    const { read, answer } = heldReads<PaperArmedView>();
    const c = client(read);
    const view = render(<ArmedRecordsList client={c} runRefreshKey={0} />);
    view.rerender(<ArmedRecordsList client={c} runRefreshKey={1} />);
    await settle();
    expect(read).toHaveBeenCalledTimes(1);
    await answer(0, armed(false));
    expect(armedRow()).toContain("Entries active");
    await settle();
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("keeps the newest of two overlapping reads, whichever lands last", async () => {
    const { read, answer } = heldReads<PaperArmedView>();
    const c = client(read);
    const view = render(<ArmedRecordsList client={c} refreshKey={0} runRefreshKey={0} />);
    await answer(0, armed(false));

    view.rerender(<ArmedRecordsList client={c} refreshKey={1} runRefreshKey={0} />);
    view.rerender(<ArmedRecordsList client={c} refreshKey={1} runRefreshKey={1} />);
    expect(read).toHaveBeenCalledTimes(3);
    await answer(2, armed(true));
    await answer(1, armed(false));
    expect(armedRow()).toContain("Entries paused");

    await settle();
    view.rerender(<ArmedRecordsList client={c} refreshKey={1} runRefreshKey={2} />);
    view.rerender(<ArmedRecordsList client={c} refreshKey={2} runRefreshKey={2} />);
    expect(read).toHaveBeenCalledTimes(5);
    await answer(4, armed(false));
    await answer(3, armed(true));
    expect(armedRow()).toContain("Entries active");
  });
});

describe("Paper runs never show a stale read", () => {
  it("skips a bump while its first read is in flight", async () => {
    const { read, answer } = heldReads<PaperHistory>();
    const client = {
      getStatus: vi.fn(),
      pauseEntries: vi.fn(),
      resumeEntries: vi.fn(),
      disarm: vi.fn(),
      listRuns: read,
    } as unknown as PaperClient & PaperRunsClient;
    const view = render(<LastRunsPanel client={client} refreshKey={0} />);
    view.rerender(<LastRunsPanel client={client} refreshKey={1} />);
    await settle();
    expect(read).toHaveBeenCalledTimes(1);
    await answer(0, { schema_version: "1", runs: [] });
    expect(screen.getByTestId("paper-last-runs-empty")).toBeTruthy();
    await settle();
    expect(read).toHaveBeenCalledTimes(1);
  });
});
