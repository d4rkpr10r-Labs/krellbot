/**
 * Settings' demo fixture rows name a fixture deployment's market by its one
 * name, "Kraken · SUI/USD", as every other screen does (M41.15). The venue
 * symbol the fixture carries ("kraken SUIUSD") sits only in a closed Details
 * with Copy, and the row still says it is a fixture.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DemoFixturePanel } from "./DemoFixturePanel";
import type { DemoFixtureClient, DemoFixtureStatus } from "./demoFixtureClient";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function seeded(venue: string, pair: string): DemoFixtureStatus {
  return {
    schema_version: "1",
    enabled: true,
    label: "Fixture / demo rehearsal — not live performance",
    badge: "Fixture demo",
    honesty_note:
      "Opt-in local preview seed only. Labeled fixture/demo/rehearsal — never live P&L, market performance, or soak PASS.",
    is_fixture: true,
    live_performance: false,
    soak_proof: false,
    deployments: [
      {
        id: "fixture-demo-paper-1",
        label: "Demo paper deployment (fixture)",
        venue,
        pair,
        mode: "paper",
        pack_id: "fixture-demo-sma",
        status: "rehearsal_idle",
        is_fixture: true,
        live_performance: false,
        soak_proof: false,
      },
    ],
    message: "Demo fixture seed enabled — labeled fixture/demo only.",
  };
}

function client(status: DemoFixtureStatus): DemoFixtureClient {
  return {
    getStatus: vi.fn().mockResolvedValue(status),
    seed: vi.fn().mockResolvedValue(status),
    clear: vi.fn().mockResolvedValue(status),
  };
}

/** The text a person reads without opening any Details. */
function visibleText(element: Element): string {
  const copy = element.cloneNode(true) as Element;
  for (const details of Array.from(copy.querySelectorAll("details"))) {
    details.remove();
  }
  return copy.textContent ?? "";
}

describe("Settings' demo fixture rows", () => {
  it("name the fixture's market by its one name, with the venue symbol only in a closed Details", async () => {
    render(<DemoFixturePanel client={client(seeded("kraken", "SUIUSD"))} />);
    const row = await screen.findByTestId("demo-fixture-row-fixture-demo-paper-1");
    expect(visibleText(row)).toContain("Kraken · SUI/USD · fixture");
    expect(visibleText(row)).not.toContain("SUIUSD");
    const details = screen.getByTestId("demo-fixture-row-details-fixture-demo-paper-1") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(row.contains(details)).toBe(true);
    expect(screen.getByTestId("demo-fixture-row-details-fixture-demo-paper-1-market-id").textContent).toContain(
      "kraken SUIUSD",
    );
    expect(screen.getByRole("button", { name: "Copy venue symbol kraken SUIUSD" })).toBeTruthy();
  });

  it("name Kraken's BTC/USD fixture the way Run does", async () => {
    render(<DemoFixturePanel client={client(seeded("kraken", "XXBTZUSD"))} />);
    const row = await screen.findByTestId("demo-fixture-row-fixture-demo-paper-1");
    expect(visibleText(row)).toContain("Kraken · BTC/USD · fixture");
    expect(visibleText(row)).not.toContain("XXBTZUSD");
  });
});
