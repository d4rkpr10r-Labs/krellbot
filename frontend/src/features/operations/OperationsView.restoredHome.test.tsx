/**
 * Operations shows a restored home's hold on live runs where the person
 * looks first: right under the status, kill switch, deployments and alerts,
 * never folded into an Advanced section. Fake clients only: no network, no
 * keys, no orders.
 */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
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

function restoredHome(answer: RestoredHomeView): RestoredHomeClient {
  return {
    getRestoredHome: vi.fn().mockResolvedValue(answer),
    confirmRestoredHome: vi.fn(),
  };
}

describe("Operations with a restored home", () => {
  it("shows the hold right after the first viewport, outside every Advanced section", async () => {
    render(<OperationsView client={operations()} restoredHomeClient={restoredHome(HELD)} />);
    const panel = await screen.findByTestId("ops-restored-home");
    const first = screen.getByTestId("ops-first-viewport");

    expect(first.contains(panel)).toBe(false);
    expect(first.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(panel.closest("[data-open]")).toBeNull();
    expect(panel.textContent).toContain("New live buys on Kraken wait until you confirm.");
  });

  it("adds nothing to the page when no restore holds a venue", async () => {
    const quiet = restoredHome({ venues: [] });
    render(<OperationsView client={operations()} restoredHomeClient={quiet} />);
    await screen.findByTestId("ops-first-viewport");
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(quiet.getRestoredHome).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("ops-restored-home")).toBeNull();
  });
});
