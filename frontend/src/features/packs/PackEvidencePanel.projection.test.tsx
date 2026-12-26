import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { fetchPackEvidence } from "./client";
import { PackEvidencePanel } from "./PackEvidencePanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function record(paper: boolean) {
  return {
    schema_version: "2",
    pack_id: "demo",
    verification: "bound",
    validation: { status: "no_results" },
    results: {
      historical: {
        kind: "historical",
        runs: [],
        refused: [],
        unverifiable_jobs: 1,
        linked_jobs: ["sweep", "walk_forward", "portfolio"].map((kind) => ({
          kind: "research." + kind,
          job_id: "job-" + kind,
          state: "succeeded",
          runs: [{ run_id: "a".repeat(64), matches_pack: kind === "portfolio", state: "succeeded" }],
        })),
      },
      forward_paper: {
        kind: "forward_paper",
        summary: paper
          ? {
              runs: [
                {
                  kind: "forward_paper",
                  venue: "kraken",
                  pair: "SUIUSD",
                  ledger: {
                    status: "complete",
                    checks: "matches",
                    bought_qty: "10",
                    sold_qty: "10",
                    owned_qty: "0",
                    base: "SUI",
                    quote: "USD",
                    average_buy: "1.5",
                    average_sell: "2",
                    mark_price: "2",
                    realized_pnl: "5",
                    fees: "0.12",
                    net_pnl: "4.88",
                  },
                },
              ],
            }
          : "unavailable",
      },
      live: { kind: "live", results: [] },
    },
  };
}

it.each([true, false])("links all research kinds independently of paper availability %s", async (paper) => {
  const get = vi.fn().mockResolvedValue({ ok: true, json: async () => record(paper) });
  vi.stubGlobal("fetch", get);
  render(<PackEvidencePanel packId="demo" loadEvidence={fetchPackEvidence} />);
  fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
  const jobs = await screen.findByTestId("pack-evidence-linked-jobs");
  expect(get.mock.calls[0][1].headers["X-Krellbot-Evidence"]).toBe("2");
  for (const name of ["job-sweep", "job-walk_forward", "job-portfolio", "unverifiable"]) {
    expect(jobs.textContent).toContain(name);
  }
  if (paper) {
    const text = screen.getByTestId("pack-evidence-paper-run").textContent;
    for (const label of ["10 SUI", "1.5 USD", "2 USD", "4.88 USD", "unavailable", "across all revisions"]) {
      expect(text).toContain(label);
    }
  }
});

it.each(["mismatch", "unchecked", null])("withholds computed net when reconciliation is %s", async checks => {
  const data = record(true);
  const summary = data.results.forward_paper.summary;
  if (typeof summary === "string") throw new Error("Expected paper fixture");
  Object.assign(summary.runs[0].ledger, { checks });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => data }));
  render(<PackEvidencePanel packId="demo" loadEvidence={fetchPackEvidence} />);
  fireEvent.click(screen.getByRole("button", { name: "Show evidence" }));
  const row = await screen.findByTestId("pack-evidence-paper-run");
  expect(row.textContent).not.toContain("4.88 USD");
  expect(row.textContent).toContain("Net unavailable until quantities reconcile");
});
