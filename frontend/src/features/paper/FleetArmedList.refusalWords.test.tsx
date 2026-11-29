/**
 * The fleet's Result shows a refusal code as the plain sentence Paper status
 * uses for it. The exact code stays reachable for operators in a title.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FleetArmedList } from "./FleetArmedList";
import type { FleetArmedClient, FleetArmedDeployment } from "./client";

afterEach(() => {
  cleanup();
});

const HELD =
  "New buys held until 00:00 UTC: today's loss reached the limit. Exits and stops keep running.";

function deployment(overrides: Partial<FleetArmedDeployment> = {}): FleetArmedDeployment {
  return {
    venue: "kraken",
    pair: "SOLUSD",
    mode: "paper",
    pack_id: "mode-dca",
    entries_paused: false,
    last_tick_ts_ms: 1_700_000_100_000,
    last_tick_result: "15 ticks, last refusal daily_loss_limit",
    last_refusal_code: "daily_loss_limit",
    detail_href: "/?view=workstation&venue=kraken&pair=SOLUSD",
    ...overrides,
  };
}

function client(rows: FleetArmedDeployment[]): FleetArmedClient {
  return {
    listFleet: vi.fn().mockResolvedValue({ schema_version: "1", armed: true, deployments: rows }),
  };
}

describe("the fleet's Result in plain words", () => {
  it("shows Paper status's sentence for the daily loss limit, with the code in its title", async () => {
    render(<FleetArmedList client={client([deployment()])} />);
    const result = await screen.findByTestId("fleet-armed-last-result");
    expect(result.textContent).toBe(`15 ticks, last refusal: ${HELD}`);
    expect(result.textContent).not.toContain("daily_loss_limit");
    expect(result.getAttribute("title")).toBe("daily_loss_limit");

    fireEvent.click(screen.getByTestId("fleet-armed-row"));
    const selected = await screen.findByTestId("fleet-armed-selected-result");
    expect(selected.textContent).toBe(`15 ticks, last refusal: ${HELD}`);
    expect(selected.getAttribute("title")).toBe("daily_loss_limit");
  });

  it("humanises a code with no plain words yet, never raw snake_case", async () => {
    render(
      <FleetArmedList
        client={client([
          deployment({
            last_tick_result: "2 ticks, last refusal insufficient_cash",
            last_refusal_code: "insufficient_cash",
          }),
        ])}
      />,
    );
    const result = await screen.findByTestId("fleet-armed-last-result");
    expect(result.textContent).toBe("2 ticks, last refusal: Insufficient cash.");
    expect(result.getAttribute("title")).toBe("insufficient_cash");
  });

  it("leaves a result with no refusal as served, with no title", async () => {
    render(
      <FleetArmedList
        client={client([deployment({ last_tick_result: "3 ticks, no refusal", last_refusal_code: null })])}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("fleet-armed-last-result").textContent).toBe("3 ticks, no refusal");
    });
    expect(screen.getByTestId("fleet-armed-last-result").hasAttribute("title")).toBe(false);
  });
});
