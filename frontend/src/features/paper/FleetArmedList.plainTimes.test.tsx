// The viewer's zone and "now" are pinned, so the plain times below never depend on the host.
process.env.TZ = "America/New_York";

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FleetArmedList } from "./FleetArmedList";
import type { FleetArmedClient, FleetArmedDeployment } from "./client";

/**
 * The fleet's last market check reads as the viewer's local time in plain
 * words (M40.9), never a raw ISO stamp; the exact stamp stays in the
 * `title` and the `<time dateTime>`. Fixture times only.
 */
const NOW = Date.UTC(2026, 10, 30, 12, 0, 0);
const THIS_YEAR = Date.UTC(2026, 10, 29, 14, 31, 32);
const LAST_YEAR = Date.UTC(2025, 2, 2, 5, 0, 0);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  cleanup();
  vi.restoreAllMocks();
});

function deployment(overrides: Partial<FleetArmedDeployment>): FleetArmedDeployment {
  return {
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    pack_id: "trend-follow",
    entries_paused: false,
    last_tick_ts_ms: THIS_YEAR,
    last_tick_result: "2 ticks, no refusal",
    last_refusal_code: null,
    detail_href: "/?view=workstation&venue=kraken&pair=SUIUSD",
    ...overrides,
  };
}

function client(deployments: FleetArmedDeployment[]): FleetArmedClient {
  return {
    listFleet: vi.fn().mockResolvedValue({ schema_version: "1", armed: true, deployments }),
  };
}

describe("the fleet's last check in plain local time", () => {
  it("shows each row's last check as local month, day and clock, with the year only when it isn't this one", async () => {
    render(
      <FleetArmedList
        client={client([
          deployment({}),
          deployment({ venue: "coinbase", pair: "BTC-USD", last_tick_ts_ms: LAST_YEAR }),
        ])}
      />,
    );
    await waitFor(() => expect(screen.getAllByTestId("fleet-armed-last-tick")).toHaveLength(2));
    const [first, second] = screen.getAllByTestId("fleet-armed-last-tick");
    expect(first.textContent).toBe("Nov 29, 9:31 AM");
    expect(first.getAttribute("title")).toBe("2026-11-29T14:31:32.000Z");
    expect(first.getAttribute("dateTime")).toBe("2026-11-29T14:31:32.000Z");
    expect(second.textContent).toBe("Mar 2, 2025, 12:00 AM");
    expect(second.getAttribute("title")).toBe("2025-03-02T05:00:00.000Z");
    expect(screen.getByTestId("fleet-armed-table").textContent).not.toMatch(/\d{4}-\d{2}-\d{2}T\d{2}/);
  });

  it("shows the selected run's last check the same way", async () => {
    render(<FleetArmedList client={client([deployment({})])} />);
    await waitFor(() => expect(screen.getByTestId("fleet-armed-row")).toBeTruthy());
    fireEvent.click(screen.getByTestId("fleet-armed-row"));
    const selected = await screen.findByTestId("fleet-armed-selected-tick");
    expect(selected.textContent).toBe("Nov 29, 9:31 AM");
    expect(selected.getAttribute("title")).toBe("2026-11-29T14:31:32.000Z");
  });

  it("keeps a last check on one line, so AM or PM never wraps away from the clock", () => {
    const here = dirname(fileURLToPath(import.meta.url));
    const css = readFileSync(join(here, "FleetArmedList.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    expect(css).toMatch(/\.kbot-fleet \.kbot-fleet__tick-time\s*\{[^}]*white-space:\s*nowrap;/);
  });

  it("says a run with no check yet has none, with no stamp behind it", async () => {
    render(<FleetArmedList client={client([deployment({ last_tick_ts_ms: null, last_tick_result: "no tick yet" })])} />);
    const tick = await screen.findByTestId("fleet-armed-last-tick");
    expect(tick.textContent).toBe("—");
    expect(tick.hasAttribute("title")).toBe(false);
    expect(tick.hasAttribute("dateTime")).toBe(false);
  });
});
