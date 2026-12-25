import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PortfolioHistoryPanel } from "./PortfolioHistoryPanel";
import { getPortfolioHistory, type PortfolioClient, type PortfolioDeployment } from "./client";

/**
 * A stopped deployment that left its position and resting stop in the paper
 * wallet reads "Stopped, position left in place" in Portfolio, with the same
 * plain sentence as Paper status and Paper runs, instead of "closed". Its P&L
 * stays unavailable. In-memory fakes only; numbers are fixture data, not
 * market performance.
 */

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function deployment(overrides: Partial<PortfolioDeployment>): PortfolioDeployment {
  return {
    venue: "coinbase",
    pair: "ETH-USD",
    pack_id: "eth-breakout",
    mode: "paper",
    status: "closed",
    starting_cash: null,
    fills_total: 3,
    first_ts_ms: 1000,
    last_ts_ms: 2000,
    last_pnl: null,
    pnl: [],
    ...overrides,
  };
}

function client(deployments: PortfolioDeployment[]): PortfolioClient {
  return { getHistory: vi.fn().mockResolvedValue({ schema_version: "1", equity: [], deployments }) };
}

const LEFT = { asset: "ETH", qty: "0.16856", stop: "1634.10" };

async function card(label: string): Promise<HTMLElement> {
  return screen.findByRole("article", { name: label });
}

describe("PortfolioHistoryPanel: a stopped deployment's leftovers", () => {
  it("labels it stopped with its position left in place, says what was left, and keeps P&L unavailable", async () => {
    render(<PortfolioHistoryPanel client={client([deployment({ left_in_place: LEFT })])} />);
    const eth = await card("ETH-USD eth-breakout");
    expect(within(eth).getByTestId("portfolio-deployment-status").textContent).toBe("Stopped, position left in place");
    expect(within(eth).getByTestId("portfolio-deployment-left").textContent).toBe(
      "Left in place when you stopped this run: 0.16856 ETH, stop at 1634.10. This record alone cannot confirm whether exits are managed.",
    );
    expect(within(eth).getByTestId("portfolio-deployment-pnl-absent").textContent).toBe("P&L unavailable");
    expect(eth.textContent).not.toMatch(/closed/i);
  });

  it("says there is no stop when none rests", async () => {
    render(<PortfolioHistoryPanel client={client([deployment({ left_in_place: { ...LEFT, stop: null } })])} />);
    const eth = await card("ETH-USD eth-breakout");
    expect(within(eth).getByTestId("portfolio-deployment-left").textContent).toBe(
      "Left in place when you stopped this run: 0.16856 ETH, with no stop. This record alone cannot confirm whether exits are managed.",
    );
  });

  it("leaves a deployment with nothing left, and an active one, as they were", async () => {
    render(
      <PortfolioHistoryPanel
        client={client([
          deployment({ pack_id: "flat", left_in_place: null }),
          deployment({ pack_id: "older" }),
          deployment({ pack_id: "running", status: "active", left_in_place: LEFT }),
        ])}
      />,
    );
    for (const [label, status] of [
      ["ETH-USD flat", "closed"],
      ["ETH-USD older", "closed"],
      ["ETH-USD running", "active"],
    ]) {
      const found = await card(label);
      expect(within(found).getByTestId("portfolio-deployment-status").textContent).toBe(status);
      expect(within(found).queryByTestId("portfolio-deployment-left")).toBeNull();
    }
  });

  it("decodes left_in_place from the portfolio history wire, and a malformed one as nothing left", async () => {
    const row = (left: unknown) => ({ ...deployment({}), left_in_place: left });
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({
          schema_version: "1",
          equity: [],
          deployments: [row(LEFT), row(null), row({ asset: "ETH", qty: "1e-5", stop: null }), row({ qty: "1" })],
        }),
      } as Response),
    );

    const history = await getPortfolioHistory();

    expect(history.deployments.map((d) => d.left_in_place)).toEqual([LEFT, null, null, null]);
  });

  it("keeps the leftover sentence wrapping inside its card at 390px, as a caution callout", () => {
    const here = dirname(fileURLToPath(import.meta.url));
    const css = readFileSync(join(here, "PortfolioHistoryPanel.signal.css"), "utf8");
    const rule = /\.kbot-portfolio__card-left\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(rule).toMatch(/overflow-wrap:\s*anywhere/);
    expect(rule).toMatch(/border-left:[^;]*var\(--caution-border/);
  });
});
