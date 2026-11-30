// The viewer's zone and "now" are pinned, so the plain times below never depend on the host.
process.env.TZ = "America/New_York";

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ForwardPaperLedgerPanel } from "./ForwardPaperLedgerPanel";
import type { ForwardPaperLedger, ForwardPaperLedgerEvent } from "./client";

/**
 * The forward ledger reads in plain words (M40.9): each row's Detail is a
 * short summary, its full JSON stays under a collapsed Details disclosure,
 * exactly as served, and its time is the viewer's local time with the exact
 * stamp in a title. Fixture rows only, not market performance.
 */
const NOW = Date.UTC(2026, 10, 30, 12, 0, 0);
const TS = Date.UTC(2026, 10, 29, 14, 31, 32) / 1000;

const EVENTS: ForwardPaperLedgerEvent[] = [
  { ts: TS, kind: "arm", venue: "kraken", pack: "sol-breakout", pair: "SOLUSD", detail: { mode: "paper", pack_version: "1.0.0" } },
  {
    ts: TS + 60,
    kind: "tick",
    venue: "kraken",
    pack: "sol-breakout",
    pair: "SOLUSD",
    detail: { pair: "SOLUSD", reason: "entry", entry_qty: "2.15644", exit_qty: "0", stop_qty: "0", owned_qty_after: "2.15644" },
  },
  { ts: TS + 60, kind: "fill", venue: "kraken", pack: "", pair: "SOLUSD", detail: { coid: "entry-SOLUSD-1", side: "buy", ts_ms: (TS + 60) * 1000 } },
];

function ledger(events: ForwardPaperLedgerEvent[] = EVENTS): ForwardPaperLedger {
  return {
    schema_version: "1",
    mode: "paper",
    order: "forward",
    presentation: "local_evidence",
    disclaimer: "Paper evidence — not live P&L",
    events,
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  cleanup();
  vi.restoreAllMocks();
});

async function rows(events?: ForwardPaperLedgerEvent[]): Promise<HTMLElement[]> {
  render(<ForwardPaperLedgerPanel client={{ listForwardLedger: vi.fn().mockResolvedValue(ledger(events)) }} />);
  await screen.findByTestId("paper-forward-ledger-row-0");
  return screen.getAllByTestId(/^paper-forward-ledger-row-\d+$/);
}

function detailCell(row: HTMLElement): HTMLElement {
  return row.querySelector(".kbot-paper-ledger__detail") as HTMLElement;
}

describe("the forward ledger in plain words", () => {
  it("shows a short summary for each row, not its JSON", async () => {
    const [arm, tick, fill] = await rows();
    expect(within(detailCell(arm)).getByTestId("paper-forward-ledger-detail-summary").textContent).toBe(
      "Paper run started, version 1.0.0",
    );
    expect(within(detailCell(tick)).getByTestId("paper-forward-ledger-detail-summary").textContent).toBe(
      "Bought 2.15644 · holding 2.15644",
    );
    expect(within(detailCell(fill)).getByTestId("paper-forward-ledger-detail-summary").textContent).toBe("Buy filled");
  });

  it("keeps each row's full JSON, exactly as served, under a collapsed Details disclosure", async () => {
    const all = await rows();
    all.forEach((row, index) => {
      const disclosure = detailCell(row).querySelector("details") as HTMLDetailsElement;
      expect(disclosure.open).toBe(false);
      expect(disclosure.querySelector("summary")?.textContent).toBe("Details");
      const json = within(disclosure).getByTestId("paper-forward-ledger-detail-json");
      expect(JSON.parse(json.textContent ?? "")).toEqual(EVENTS[index].detail);
    });
    const tickDetails = detailCell(all[1]).querySelector("details") as HTMLDetailsElement;
    fireEvent.click(tickDetails.querySelector("summary") as HTMLElement);
    expect(tickDetails.open).toBe(true);
  });

  it("names each Details toggle for its row, so a screen reader hears which entry it opens", async () => {
    const all = await rows();
    const names = all.map((row) => detailCell(row).querySelector("summary")?.getAttribute("aria-label"));
    expect(names).toEqual([
      "Details for arm, Nov 29, 9:31 AM",
      "Details for tick, Nov 29, 9:32 AM",
      "Details for fill, Nov 29, 9:32 AM",
    ]);
    const [undated] = await (async () => {
      cleanup();
      return rows([{ ...EVENTS[0], ts: 0 }]);
    })();
    expect(detailCell(undated).querySelector("summary")?.getAttribute("aria-label")).toBe("Details for arm");
  });

  it("shows each row's time as a local time with the exact stamp in its title", async () => {
    const [arm] = await rows();
    expect(screen.getAllByRole("columnheader")[0].textContent).toBe("Time");
    const time = arm.querySelector(".kbot-paper-ledger__ts time") as HTMLElement;
    expect(time.textContent).toBe("Nov 29, 9:31 AM");
    expect(time.getAttribute("title")).toBe("2026-11-29T14:31:32.000Z");
    expect(time.getAttribute("dateTime")).toBe("2026-11-29T14:31:32.000Z");
  });

  it("says a row with no stamp has no time, never 1970", async () => {
    const [arm] = await rows([{ ...EVENTS[0], ts: 0 }]);
    expect(arm.querySelector(".kbot-paper-ledger__ts")?.textContent).toBe("—");
    expect(arm.querySelector(".kbot-paper-ledger__ts time")).toBeNull();
  });

  it("shows no disclosure for a row with an empty detail", async () => {
    const [arm] = await rows([{ ...EVENTS[0], detail: {} }]);
    expect(detailCell(arm).querySelector("details")).toBeNull();
    expect(detailCell(arm).textContent).toBe("Paper run started");
  });

  it("gives the Details toggle a 44px touch target on a phone", () => {
    const here = dirname(fileURLToPath(import.meta.url));
    const css = readFileSync(join(here, "ForwardPaperLedgerPanel.signal.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    const phone = css.slice(css.indexOf("@media (max-width: 640px)"));
    expect(phone).toMatch(/\.kbot-paper-ledger__json-toggle\s*\{[^}]*min-height:\s*44px;[^}]*\}/);
    expect(phone).toMatch(/\.kbot-paper-ledger__json-toggle\s*\{[^}]*min-width:\s*44px;[^}]*\}/);
  });
});
