// The viewer's zone and "now" are pinned, so the plain times below never depend on the host.
process.env.TZ = "America/New_York";

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AlertRow, OperationsClient } from "../features/operations/client";
import { WorkstationAlerts } from "./WorkstationAlerts";

/**
 * Run's alerts read in plain words (M40.9): what happened and where, the
 * local time, and the severity. The raw alert id is never the visible
 * text; it stays in the row's title for operators. Fixture alerts only.
 */
const NOW = Date.UTC(2026, 10, 30, 12, 0, 0);
const BEGAN = Date.UTC(2026, 10, 29, 14, 31, 32) / 1000;
const LAST = Date.UTC(2026, 10, 30, 2, 0, 0) / 1000;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  cleanup();
  vi.restoreAllMocks();
});

function alert(overrides: Partial<AlertRow>): AlertRow {
  return {
    id: "52138fae6909190d",
    kind: "feed_stale",
    severity: "warning",
    code: "candle_stale",
    venue: "kraken",
    pair: "SOLUSD",
    count: 1,
    first_ts: BEGAN,
    last_ts: LAST,
    acknowledged: false,
    ...overrides,
  };
}

function client(alerts: AlertRow[]): OperationsClient {
  return {
    getOperations: vi.fn().mockResolvedValue({
      schema_version: "1",
      live: {},
      deployments: [],
      alerts,
    }),
  } as unknown as OperationsClient;
}

async function rows(alerts: AlertRow[], onSelect = vi.fn()): Promise<HTMLElement[]> {
  render(<WorkstationAlerts client={client(alerts)} onSelect={onSelect} />);
  await screen.findByTestId("workstation-alerts-list");
  return screen.getAllByTestId("workstation-alert-row");
}

describe("Run's alerts in plain words", () => {
  it("says what happened, where and since when, with the raw id only in the title", async () => {
    const [row] = await rows([alert({})]);
    expect(row.textContent).toBe("Market data was out of date at the last checkWarningkraken SOLUSD · since Nov 29, 9:31 AM");
    expect(row.textContent).not.toContain("52138fae6909190d");
    expect(row.getAttribute("title")).toBe("Alert 52138fae6909190d (feed_stale, candle_stale)");
    expect(row.getAttribute("data-alert-id")).toBe("52138fae6909190d");
    const time = within(row).getByText("Nov 29, 9:31 AM");
    expect(time.tagName).toBe("TIME");
    expect(time.getAttribute("title")).toBe("2026-11-29T14:31:32.000Z");
    expect(time.getAttribute("dateTime")).toBe("2026-11-29T14:31:32.000Z");
  });

  it("dates a one-off alert by when it last happened, and counts a repeated one", async () => {
    const [held, refused] = await rows([
      alert({ id: "a1", kind: "intent_refused", code: "daily_loss_limit", count: 3 }),
      alert({ id: "a2", kind: "intent_refused", code: "insufficient_cash", pair: "ETHUSD" }),
    ]);
    expect(held.textContent).toBe("Buy held: today's loss reached the limitWarningkraken SOLUSD · 3 times, last Nov 29, 9:00 PM");
    expect(refused.textContent).toBe("An order was refused: insufficient cashWarningkraken ETHUSD · Nov 29, 9:00 PM");
  });

  it("shows no time and no order id when the alert carries none", async () => {
    const [row] = await rows([
      alert({ id: "r1", kind: "needs_reconcile", severity: "critical", code: "coid-entry-1", venue: null, pair: null, first_ts: 0, last_ts: 0 }),
    ]);
    expect(row.textContent).toBe("An order's outcome needs checkingCritical");
    expect(row.querySelector("time")).toBeNull();
    expect(row.getAttribute("title")).toBe("Alert r1 (needs_reconcile, coid-entry-1)");
  });

  it("words the engine's other alert kinds plainly, and names an unknown kind by its label", async () => {
    const headlines = (await rows([
      alert({ id: "k1", kind: "kill_switch", severity: "critical", code: "kill_switch_engaged", venue: null, pair: null }),
      alert({ id: "k2", kind: "restore_fence", severity: "critical", code: "restore_fence_engaged", venue: null, pair: null }),
      alert({ id: "k3", kind: "scheduler_stale", code: "tick_stale", pair: null }),
      alert({ id: "k4", kind: "tick_failure", severity: "critical", code: "boom", venue: null, pair: null }),
      alert({ id: "k5", kind: "unresolved_order_aging", code: "coid-2", venue: null, pair: null }),
      alert({ id: "k6", kind: "stop_price_unavailable", severity: "critical", code: "stop_price_unavailable" }),
      alert({ id: "k7", kind: "store_fault", severity: "critical", code: "store_corrupt", venue: null, pair: null }),
      alert({ id: "k8", kind: "metadata_refusal", code: "metadata_stale" }),
      alert({ id: "k9", kind: "rate_limited", code: "rl" }),
    ])).map((row) => row.querySelector(".kbot-workstation-alerts__kind")?.textContent);
    expect(headlines).toEqual([
      "Kill switch engaged",
      "Kill switch engaged after a home restore",
      "Market checks are overdue",
      "A scheduled market check failed",
      "An order is still unresolved after an hour",
      "The stop rule gave no price for a held position",
      "The order store couldn't be read",
      "The market's trading rules couldn't be used: metadata stale",
      "Rate limited",
    ]);
  });

  it("dates each alert from its own moment: an overdue check by the last check, a missing stop price by when it was first seen", async () => {
    const metas = (await rows([
      alert({ id: "w1", kind: "scheduler_stale", code: "tick_stale", pair: null }),
      alert({ id: "w2", kind: "stop_price_unavailable", severity: "critical", code: "stop_price_unavailable", count: 2 }),
      alert({ id: "w3", kind: "unresolved_order_aging", code: "coid-2", venue: null, pair: null }),
    ])).map((row) => row.querySelector(".kbot-workstation-alerts__meta")?.textContent);
    expect(metas).toEqual([
      "kraken · last check Nov 29, 9:31 AM",
      "kraken SOLUSD · first Nov 29, 9:31 AM",
      "since Nov 29, 9:31 AM",
    ]);
  });

  it("lays the headline and severity on one line and where and when on the next, over the shell's centred button", () => {
    const here = dirname(fileURLToPath(import.meta.url));
    const css = readFileSync(join(here, "WorkstationAlerts.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    // Two classes outrank `.kbot-shell button` (a class and a type), which is inline-flex.
    expect(css).toMatch(/\.kbot-workstation-alerts \.kbot-workstation-alerts__row\s*\{[^}]*display:\s*grid;[^}]*grid-template-columns:\s*1fr auto;/);
    expect(css).toMatch(/\.kbot-workstation-alerts__meta\s*\{[^}]*grid-column:\s*1 \/ -1;/);
    const phone = css.slice(css.indexOf("@media (max-width: 640px)"));
    expect(phone).toMatch(/\.kbot-workstation-alerts \.kbot-workstation-alerts__row\s*\{[^}]*min-height:\s*44px;/);
  });

  it("still selects the alert by its id when the row is pressed", async () => {
    const onSelect = vi.fn();
    const [row] = await rows([alert({})], onSelect);
    fireEvent.click(row);
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: "52138fae6909190d" }));
  });
});
