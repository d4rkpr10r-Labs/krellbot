import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { OperationsView } from "./OperationsView";
import type { AlertRow, OperationsClient, OperationsViewModel } from "./client";

afterEach(() => {
  cleanup();
  window.localStorage.removeItem("krellbot.disclosure.ops.ack-alerts");
});

async function showFileAlert(kind: string, timestamp: number) {
  const alert: AlertRow = {
    id: "file",
    kind,
    severity: kind === "tick_failure" ? "critical" : "warning",
    code: kind === "tick_failure" ? "Scheduler failed" : "catalog/license-cache.json",
    venue: null,
    pair: null,
    count: 1,
    first_ts: timestamp,
    last_ts: timestamp,
    acknowledged: false,
  };
  const client = {
    getOperations: async (): Promise<OperationsViewModel> => ({
      schema_version: "1",
      live: {
        schema_version: "1",
        live_enabled: false,
        authorized: [],
        kill_switch: { engaged: false, reason: null, engaged_at: null },
        promotion_available: false,
        promotion_code: "live_promotion_owner_deferred",
      },
      deployments: [],
      alerts: [alert],
    }),
    listAcknowledged: async () => [{ ...alert, id: "prior", acknowledged: true }],
    ackAlert: vi.fn(),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
  } satisfies OperationsClient & { listAcknowledged: () => Promise<AlertRow[]> };
  render(<OperationsView client={client} />);
  fireEvent.click(await screen.findByTestId("ops-ack-alerts-disclosure-toggle"));
}

it("keeps the licence path exact and explains which entries are held", async () => {
  await showFileAlert("license_cache_broken", 1700000000);
  const row = within(await screen.findByTestId("ops-alert-file"));
  expect(row.getByText(/catalog\/license-cache\.json/).textContent).toContain(
    "New entries for paid packs are on hold",
  );
  expect(row.getByText("last 2023-11-14 22:13:20")).toBeTruthy();
});

it.each([
  "tick_failure",
  "license_cache_broken",
  "pack_file_skipped",
  "config_unreadable",
  "run_record_unreadable",
  "journal_unreadable",
])(
  "shows unknown %s times in both active and acknowledged rows",
  async (kind) => {
    await showFileAlert(kind, 0);
    const active = within(await screen.findByTestId("ops-alert-file"));
    expect(active.getByText("last —")).toBeTruthy();
    const prior = within(await screen.findByTestId("ops-acknowledged-alert-prior"));
    expect(prior.getAllByRole("cell").slice(6, 8).map((cell) => cell.textContent)).toEqual(["—", "—"]);
  },
);

it("distinguishes the stop record write time from the polling clock", async () => {
  await showFileAlert("stop_cancel_held", 0);
  const prior = within(await screen.findByTestId("ops-acknowledged-alert-prior"));
  expect(prior.getAllByRole("cell").slice(6, 8).map((cell) => cell.textContent)).toEqual([
    "—",
    "1970-01-01 00:00:00",
  ]);
});
