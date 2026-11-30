/**
 * The armed records tell the shell when one of their row commands is
 * confirmed (M39.40), so Paper status and the fleet re-read what changed: a
 * stop here updates "Showing 1 of N" there. A refused or failed command
 * reports nothing.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ArmedRecordsList } from "./ArmedRecordsList";
import type { PaperArmedClient, PaperArmedRecord, PaperArmedView, PaperClient } from "./client";

afterEach(cleanup);

const SOL: PaperArmedRecord = { venue: "kraken", pair: "SOLUSD", mode: "paper", pack_id: "mode-dca", entries_paused: false };
const BTC: PaperArmedRecord = { ...SOL, venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma-cross" };

const viewOf = (records: PaperArmedRecord[]): PaperArmedView => ({ schema_version: "1", armed: records.length > 0, records });

function client() {
  return {
    listArmed: vi.fn<PaperArmedClient["listArmed"]>().mockResolvedValueOnce(viewOf([SOL, BTC])).mockResolvedValue(viewOf([SOL])),
    getStatus: vi.fn<PaperClient["getStatus"]>().mockResolvedValue({ schema_version: "1", armed: true }),
    pauseEntries: vi.fn<PaperClient["pauseEntries"]>().mockResolvedValue({ ok: true }),
    resumeEntries: vi.fn<PaperClient["resumeEntries"]>().mockResolvedValue({ ok: true }),
    disarm: vi.fn<PaperClient["disarm"]>().mockResolvedValue({ ok: true }),
  } satisfies PaperArmedClient & PaperClient;
}

async function openRow(index: number): Promise<void> {
  const rows = await screen.findAllByTestId("paper-armed-row");
  rows[index].focus();
  fireEvent.keyDown(rows[index], { key: "Enter" });
}

describe("the armed records report confirmed row commands", () => {
  it("reports a confirmed stop once, with the command", async () => {
    const records = client();
    const onCommandConfirmed = vi.fn();
    render(<ArmedRecordsList client={records} onCommandConfirmed={onCommandConfirmed} />);
    await openRow(1);

    fireEvent.click(screen.getByTestId("paper-armed-row-disarm"));

    await waitFor(() => expect(screen.getAllByTestId("paper-armed-row")).toHaveLength(1));
    expect(onCommandConfirmed).toHaveBeenCalledExactlyOnceWith("disarm");
    expect(records.disarm).toHaveBeenCalledExactlyOnceWith("binance", "BTCUSDT");
    expect(records.listArmed).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("paper-armed-count").textContent).toBe("1 armed run");
  });

  it("reports nothing when the stop is refused or fails", async () => {
    const records = client();
    records.disarm
      .mockResolvedValueOnce({ ok: false, code: "not_armed", message: "not armed" })
      .mockRejectedValueOnce(new Error("request failed: 503"));
    const onCommandConfirmed = vi.fn();
    render(<ArmedRecordsList client={records} onCommandConfirmed={onCommandConfirmed} />);
    await openRow(1);

    fireEvent.click(screen.getByTestId("paper-armed-row-disarm"));
    await screen.findByTestId("paper-armed-row-action-error");
    fireEvent.click(screen.getByTestId("paper-armed-row-disarm"));
    await waitFor(() => expect(records.disarm).toHaveBeenCalledTimes(2));
    await act(async () => {
      await Promise.resolve();
    });

    expect(onCommandConfirmed).not.toHaveBeenCalled();
  });
});
