import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { OperationsView } from "./OperationsView";
import type { OperationsClient, OperationsViewModel } from "./client";
import type { RestoredHomeClient, RestoredHomeView } from "./restoredHomeClient";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

function view(): OperationsViewModel {
  return {
    schema_version: "1",
    live: {
      schema_version: "1",
      live_enabled: false,
      authorized: [],
      kill_switch: {
        engaged: true,
        reason: "home restored; release entries pause and kill switch before live sends",
        engaged_at: null,
      },
      promotion_available: false,
      promotion_code: "live_promotion_owner_deferred",
    },
    deployments: [],
    alerts: [],
  };
}

function operations(): OperationsClient {
  return {
    getOperations: vi.fn().mockResolvedValue(view()),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    promote: vi.fn(),
    ackAlert: vi.fn(),
  };
}

const HELD: RestoredHomeView = {
  venues: [
    {
      venue: "kraken",
      label: "Kraken",
      message: "This home was restored from a backup. New live buys on Kraken wait until you confirm.",
      record_readable: true,
      account: { available: false, label: "Kraken account", message: "Kraken did not answer.", balances: [] },
      arms: [],
      can_confirm: false,
      confirm_token: "a".repeat(64),
    },
  ],
};

it("warns when the restore check fails and lets the person read again without confirming", async () => {
  const client: RestoredHomeClient = {
    getRestoredHome: vi.fn()
      .mockRejectedValueOnce(new Error("private diagnostic"))
      .mockResolvedValueOnce(HELD),
    confirmRestoredHome: vi.fn(),
  };
  render(<OperationsView client={operations()} restoredHomeClient={client} />);

  const alert = await screen.findByTestId("ops-restored-home-read-failed");
  expect(alert.getAttribute("role")).toBe("alert");
  expect(alert.textContent).toContain("could not check");
  expect(alert.textContent).not.toContain("private diagnostic");
  expect(client.getRestoredHome).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Read again" }));

  await waitFor(() => expect(screen.queryByTestId("ops-restored-home-read-failed")).toBeNull());
  expect(screen.getByTestId("ops-restored-home").textContent).toContain(HELD.venues[0].message);
  expect(client.getRestoredHome).toHaveBeenCalledTimes(2);
  expect(client.confirmRestoredHome).not.toHaveBeenCalled();
});
