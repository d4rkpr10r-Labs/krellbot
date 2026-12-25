/**
 * While new entries are frozen, the armed run list never offers Resume new
 * buys, not even on a run whose new buys are paused, and a click on it sends
 * nothing. Pause and Stop paper run keep their usual state. With the freeze
 * released, the paused run offers Resume again.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "../operations/EntryFreeze";
import { ArmedRecordsList } from "./ArmedRecordsList";
import type { PaperArmedClient, PaperArmedRecord, PaperClient } from "./client";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const paused: PaperArmedRecord = {
  venue: "kraken", pair: "SUIUSD", mode: "paper", pack_id: "trend-follow", entries_paused: true,
};

function client() {
  return {
    listArmed: vi.fn<PaperArmedClient["listArmed"]>().mockResolvedValue({ schema_version: "1", armed: true, records: [paused] }),
    getStatus: vi.fn<PaperClient["getStatus"]>().mockResolvedValue({ schema_version: "1", armed: true }),
    pauseEntries: vi.fn<PaperClient["pauseEntries"]>().mockResolvedValue({ ok: true }),
    resumeEntries: vi.fn<PaperClient["resumeEntries"]>().mockResolvedValue({ ok: true }),
    disarm: vi.fn<PaperClient["disarm"]>().mockResolvedValue({ ok: true }),
  } satisfies PaperArmedClient & PaperClient;
}

async function mount(frozen: boolean) {
  const freezeRead = vi.fn(async (path: string) => {
    if (path !== "/api/v1/operations/entry-freeze") throw new Error("Unexpected route " + path);
    return Response.json({ engaged: frozen, generation: frozen ? 2 : 1 });
  });
  vi.stubGlobal("fetch", freezeRead);
  const runs = client();
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}>
    <EntryFreezeBanner />
    <ArmedRecordsList client={runs} />
  </EntryFreezeProvider>);
  await waitFor(() => expect(freezeRead).toHaveBeenCalledOnce());
  if (frozen) await screen.findByTestId("entry-freeze-banner");
  const row = (await screen.findAllByTestId("paper-armed-row"))[0];
  row.focus();
  fireEvent.keyDown(row, { key: "Enter" });
  screen.getByTestId("paper-armed-detail");
  return runs;
}

function button(action: "pause" | "resume" | "disarm") {
  return screen.getByTestId(`paper-armed-row-${action}`) as HTMLButtonElement;
}

it("keeps Resume off on a paused run while entries are frozen, and a click sends nothing", async () => {
  const runs = await mount(true);
  expect(button("resume").disabled).toBe(true);
  expect(button("pause").disabled).toBe(true);
  expect(button("disarm").disabled).toBe(false);
  fireEvent.click(button("resume"));
  await new Promise((resolve) => setTimeout(resolve, 25));
  expect(runs.resumeEntries).not.toHaveBeenCalled();
});

it("offers Resume on the same paused run while entries are not frozen", async () => {
  await mount(false);
  await waitFor(() => expect(button("resume").disabled).toBe(false));
});
