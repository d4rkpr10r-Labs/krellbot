/**
 * Operations states a deployment's mode once: the mode badge above the
 * deployments names it for every row. A row repeats its own mode only when
 * the rows differ, so a paper row never loses the word "Paper".
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OperationsView } from "./OperationsView";
import type { DeploymentRow, OperationsClient, OperationsViewModel } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function deployment(over: Partial<DeploymentRow> = {}): DeploymentRow {
  return {
    venue: "kraken",
    pair: "SUIUSD",
    pack_id: "trend-follow",
    pack_version: "1.0.0",
    mode: "paper",
    entries_paused: false,
    promotion: { available: false, code: "live_disabled" },
    ...over,
  };
}

function makeClient(deployments: DeploymentRow[]): OperationsClient {
  const read: OperationsViewModel = {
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
  return {
    getOperations: vi.fn().mockResolvedValue(read),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
  };
}

function count(text: string, pattern: RegExp): number {
  return (text.match(pattern) ?? []).length;
}

describe("Operations says a deployment's mode once", () => {
  it("names Paper once, in the badge above the rows, when every row is paper", async () => {
    render(
      <OperationsView
        client={makeClient([deployment(), deployment({ pair: "ETHUSD", pack_id: "breakout" })])}
      />,
    );
    const first = await screen.findByTestId("ops-deployment-kraken-SUIUSD");
    const second = screen.getByTestId("ops-deployment-kraken-ETHUSD");
    const panel = screen.getByTestId("ops-deployments-panel");
    expect(within(screen.getByTestId("ops-mode-header")).getByText("Paper")).toBeDefined();
    expect(count(panel.textContent ?? "", /Paper/g)).toBe(1);
    expect(first.querySelector(".kbot-ops__deployment-mode")).toBeNull();
    expect(second.querySelector(".kbot-ops__deployment-mode")).toBeNull();
  });

  it("keeps each row's own mode when the rows differ", async () => {
    render(
      <OperationsView
        client={makeClient([
          deployment(),
          deployment({ venue: "coinbase", pair: "SUI-USD", mode: "live" }),
        ])}
      />,
    );
    const paper = await screen.findByTestId("ops-deployment-kraken-SUIUSD");
    const live = screen.getByTestId("ops-deployment-coinbase-SUI-USD");
    expect(paper.querySelector(".kbot-ops__deployment-mode")?.textContent).toBe("Paper");
    expect(live.querySelector(".kbot-ops__deployment-mode")?.textContent).toBe("Live");
    const chips = Array.from(
      screen.getByTestId("ops-mode-header").querySelectorAll(".kbot-ops__mode-chip"),
    ).map((chip) => chip.textContent);
    expect(chips).toEqual(["Paper", "Live"]);
  });
});
