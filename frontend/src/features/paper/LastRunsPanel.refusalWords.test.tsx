/**
 * Paper runs is history: a run's last refusal and its Result name the
 * refusal by the short reason that holds in any tense, for a running run and
 * a stopped one alike, never Paper status's present sentence. The exact code
 * stays reachable for operators in a title.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LastRunsPanel } from "./LastRunsPanel";
import type { PaperClient, PaperRun, PaperRunsClient } from "./client";

afterEach(() => {
  cleanup();
});

function run(overrides: Partial<PaperRun> = {}): PaperRun {
  return {
    venue: "kraken",
    pair: "SOLUSD",
    pack_id: "mode-dca",
    first_ts_ms: Date.UTC(2026, 2, 2, 0, 0, 0),
    last_ts_ms: Date.UTC(2026, 2, 2, 15, 0, 0),
    ticks_total: 15,
    last_refusal_code: "daily_loss_limit",
    mode: "paper",
    status: "active",
    summary: "15 ticks, 10 fills, last refusal daily_loss_limit, active",
    recent_fills: [],
    ...overrides,
  };
}

function client(runs: PaperRun[]): PaperClient & PaperRunsClient {
  return {
    getStatus: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listRuns: vi.fn().mockResolvedValue({ schema_version: "1", runs }),
  } as unknown as PaperClient & PaperRunsClient;
}

function cells(row: HTMLElement): Record<string, HTMLElement> {
  const table = row.closest("table")!;
  const heads = [...table.querySelectorAll("thead th")].map((th) => (th.textContent ?? "").trim());
  const tds = [...row.querySelectorAll("td")];
  return Object.fromEntries(heads.map((head, i) => [head, tds[i] as HTMLElement]));
}

describe("Paper runs' refusals in plain words", () => {
  it("names the daily loss limit as what held the buy, with the code in its title", async () => {
    render(<LastRunsPanel client={client([run()])} />);
    const row = await screen.findByTestId("paper-last-runs-row-kraken-SOLUSD");
    const refusal = cells(row)["Last refusal"];
    expect(refusal.textContent).toBe("Held: today's loss reached the limit");
    expect(refusal.getAttribute("title")).toBe("daily_loss_limit");
    expect(row.textContent).not.toContain("daily_loss_limit");
  });

  it("never says a stopped run's exits and stops keep running", async () => {
    render(
      <LastRunsPanel
        client={client([
          run({ status: "closed", summary: "18 ticks, 10 fills, last refusal daily_loss_limit, closed" }),
        ])}
      />,
    );
    const row = await screen.findByTestId("paper-last-runs-row-kraken-SOLUSD");
    expect(cells(row)["Last refusal"].textContent).toBe("Held: today's loss reached the limit");
    expect(cells(row).Result.textContent).toBe("18 ticks, 10 fills, last buy held: today's loss reached the limit, closed");
    expect(row.textContent).not.toMatch(/keep running|until 00:00/i);
  });

  it("names the refusal in the Result, in the row and in the run's detail", async () => {
    render(<LastRunsPanel client={client([run()])} />);
    const row = await screen.findByTestId("paper-last-runs-row-kraken-SOLUSD");
    const result = cells(row).Result;
    expect(result.textContent).toBe("15 ticks, 10 fills, last buy held: today's loss reached the limit, active");
    expect(result.getAttribute("title")).toBe("daily_loss_limit");

    fireEvent.click(row);
    const detail = screen.getByTestId("paper-last-runs-detail");
    expect(within(detail).getByTestId("paper-last-runs-detail-summary").textContent).toBe(
      "15 ticks, 10 fills, last buy held: today's loss reached the limit, active",
    );
  });

  it("humanises a code with no plain words yet, never raw snake_case", async () => {
    render(
      <LastRunsPanel
        client={client([
          run({
            last_refusal_code: "store_full",
            status: "closed",
            summary: "4 ticks, 1 fill, last refusal store_full, closed",
          }),
        ])}
      />,
    );
    const row = await screen.findByTestId("paper-last-runs-row-kraken-SOLUSD");
    expect(cells(row)["Last refusal"].textContent).toBe("Store full");
    expect(cells(row)["Last refusal"].getAttribute("title")).toBe("store_full");
    expect(cells(row).Result.textContent).toBe("4 ticks, 1 fill, last refusal: store full, closed");
  });

  it("says none, with no title, for a run with no refusal", async () => {
    render(
      <LastRunsPanel
        client={client([run({ last_refusal_code: null, summary: "15 ticks, 10 fills, no refusal, active" })])}
      />,
    );
    const row = await screen.findByTestId("paper-last-runs-row-kraken-SOLUSD");
    expect(cells(row)["Last refusal"].textContent).toBe("none");
    expect(cells(row)["Last refusal"].hasAttribute("title")).toBe(false);
    expect(cells(row).Result.textContent).toBe("15 ticks, 10 fills, no refusal, active");
  });
});
