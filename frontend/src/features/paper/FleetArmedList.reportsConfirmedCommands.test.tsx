/**
 * The fleet tells the shell when one of its row commands is confirmed
 * (M39.40), so Paper status and the armed records re-read what changed: a
 * stop here updates "Showing 1 of N" there. A refused or failed command
 * reports nothing.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FleetArmedList } from "./FleetArmedList";
import type { FleetArmedClient, FleetArmedDeployment, FleetArmedView, PaperClient } from "./client";

afterEach(cleanup);

function deployment(venue: string, pair: string): FleetArmedDeployment {
  return {
    venue,
    pair,
    mode: "paper",
    pack_id: `pack-${pair}`,
    entries_paused: false,
    last_tick_ts_ms: null,
    last_tick_result: "no tick yet",
    last_refusal_code: null,
    detail_href: `/?view=workstation&venue=${venue}&pair=${pair}`,
  };
}

const SOL = deployment("kraken", "SOLUSD");
const BTC = deployment("binance", "BTCUSDT");

function view(deployments: FleetArmedDeployment[]): FleetArmedView {
  return { schema_version: "1", armed: deployments.length > 0, armed_count: deployments.length, deployments };
}

function client() {
  return {
    listFleet: vi.fn<FleetArmedClient["listFleet"]>().mockResolvedValueOnce(view([SOL, BTC])).mockResolvedValue(view([SOL])),
    getStatus: vi.fn<PaperClient["getStatus"]>().mockResolvedValue({ schema_version: "1", armed: true }),
    pauseEntries: vi.fn<PaperClient["pauseEntries"]>().mockResolvedValue({ ok: true }),
    resumeEntries: vi.fn<PaperClient["resumeEntries"]>().mockResolvedValue({ ok: true }),
    disarm: vi.fn<PaperClient["disarm"]>().mockResolvedValue({ ok: true }),
  } satisfies FleetArmedClient & PaperClient;
}

function stopButtonFor(pair: string): HTMLButtonElement {
  return screen
    .getAllByTestId("fleet-armed-row-disarm")
    .find((button) => button.getAttribute("aria-label")?.endsWith(pair)) as HTMLButtonElement;
}

describe("the fleet reports confirmed row commands", () => {
  it("reports a confirmed stop once, with the command", async () => {
    const fleet = client();
    const onCommandConfirmed = vi.fn();
    render(<FleetArmedList client={fleet} onCommandConfirmed={onCommandConfirmed} />);
    await waitFor(() => expect(screen.getAllByTestId("fleet-armed-row")).toHaveLength(2));

    fireEvent.click(stopButtonFor("BTCUSDT"));

    await waitFor(() => expect(screen.getAllByTestId("fleet-armed-row")).toHaveLength(1));
    expect(onCommandConfirmed).toHaveBeenCalledExactlyOnceWith("disarm");
    expect(fleet.disarm).toHaveBeenCalledExactlyOnceWith("binance", "BTCUSDT");
    // The fleet's own read after the stop; the shell's refresh signal adds none here.
    expect(fleet.listFleet).toHaveBeenCalledTimes(2);
  });

  it("reports nothing when the stop is refused or fails", async () => {
    const fleet = client();
    fleet.disarm
      .mockResolvedValueOnce({ ok: false, code: "not_armed", message: "not armed" })
      .mockRejectedValueOnce(new Error("request failed: 503"));
    const onCommandConfirmed = vi.fn();
    render(<FleetArmedList client={fleet} onCommandConfirmed={onCommandConfirmed} />);
    await waitFor(() => expect(screen.getAllByTestId("fleet-armed-row")).toHaveLength(2));

    fireEvent.click(stopButtonFor("BTCUSDT"));
    await screen.findByTestId("fleet-armed-row-action-error");
    fireEvent.click(stopButtonFor("BTCUSDT"));
    await waitFor(() => expect(fleet.disarm).toHaveBeenCalledTimes(2));
    await act(async () => {
      await Promise.resolve();
    });

    expect(onCommandConfirmed).not.toHaveBeenCalled();
  });
});
