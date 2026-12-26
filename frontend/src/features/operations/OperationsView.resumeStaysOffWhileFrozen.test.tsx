/**
 * While new entries are frozen, Operations never offers Resume new buys, not
 * even on a run whose new buys are paused, and a click on it sends nothing.
 * Pause, the protective control, keeps following the run. Once the freeze is
 * released, the paused run offers Resume again.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { OperationsView } from "./OperationsView";
import type { DeploymentRow, OperationsClient, OperationsViewModel } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function deployment(entries_paused: boolean): DeploymentRow {
  return {
    venue: "kraken",
    pair: "SUIUSD",
    pack_id: "trend-follow",
    pack_version: "1.0.0",
    mode: "paper",
    entries_paused,
    promotion: { available: false, code: "live_disabled" },
  };
}

function view(frozen: boolean, entriesPaused: boolean): OperationsViewModel {
  return {
    schema_version: "1",
    live: {
      schema_version: "1",
      live_enabled: false,
      authorized: [],
      kill_switch: frozen
        ? { engaged: true, reason: "unit check", engaged_at: 1_700_000_000 }
        : { engaged: false, reason: null, engaged_at: null },
      promotion_available: false,
      promotion_code: "live_promotion_owner_deferred",
    },
    deployments: [deployment(entriesPaused)],
    alerts: [],
  };
}

function client(frozen: boolean, entriesPaused: boolean): OperationsClient {
  return {
    getOperations: vi.fn().mockResolvedValue(view(frozen, entriesPaused)),
    promote: vi.fn(),
    pauseEntries: vi.fn().mockResolvedValue({ schema_version: "1", code: "entries_paused", ok: true }),
    resumeEntries: vi.fn().mockResolvedValue({ schema_version: "1", code: "entries_resumed", ok: true }),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
  };
}

async function control(name: "Pause new buys" | "Resume new buys"): Promise<HTMLButtonElement> {
  const row = await screen.findByTestId("ops-deployment-kraken-SUIUSD");
  return within(row).getByRole("button", { name }) as HTMLButtonElement;
}

it("keeps Resume off on a paused run while entries are frozen, and a click sends nothing", async () => {
  const frozen = client(true, true);
  render(<OperationsView client={frozen} />);
  const resume = await control("Resume new buys");
  expect(resume.disabled).toBe(true);
  fireEvent.click(resume);
  await new Promise((resolve) => setTimeout(resolve, 25));
  expect(frozen.resumeEntries).not.toHaveBeenCalled();
});

it("leaves Pause to follow the run while entries are frozen", async () => {
  render(<OperationsView client={client(true, false)} />);
  expect((await control("Pause new buys")).disabled).toBe(false);
  expect((await control("Resume new buys")).disabled).toBe(true);
});

it("offers Resume on the same paused run once the freeze is released", async () => {
  render(<OperationsView client={client(false, true)} />);
  expect((await control("Resume new buys")).disabled).toBe(false);
});
