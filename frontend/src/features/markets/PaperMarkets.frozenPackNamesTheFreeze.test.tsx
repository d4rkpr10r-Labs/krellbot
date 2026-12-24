/**
 * Under an entry freeze a pack for an eligible contract still cannot start a
 * run. The start control stays off and the freeze is the stated reason; the
 * summary never asks for a refresh the contract does not need.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "../operations/EntryFreeze";
import { ArmPredictionRun } from "./PaperMarkets";

const pack = {
  schema_version: 2, asset_class: "event_contract", id: "frozen-pack",
  market: { provider: "kalshi", market_id: "EXAMPLE-26DEC-YES" },
  forecast: { probability_yes: "0.6100", source: "unit fixture", input_version: "manual-v1", as_of_ms: 1796256000000, expires_at_ms: 1796342400000 },
  minimum_edge: "0.0400", leg_policy: "best_edge",
  risk: { per_order_contracts: "2.5", per_market_capital: "12", per_run_capital: "12", max_loss: "12", max_open_markets: 1 },
};

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function upload(obj: unknown) {
  const contents = JSON.stringify(obj);
  // Provide the browser File.text() method in jsdom.
  const file = Object.assign(new File([contents], "strategy.json"), { text: async () => contents });
  fireEvent.change(screen.getByLabelText("Strategy pack JSON"), { target: { files: [file] } });
}

it("keeps the pack's start off and names the freeze, not the contract's eligibility", async () => {
  const fetch = vi.fn(async (path: string) => {
    if (path === "/api/v1/operations/entry-freeze") return Response.json({ engaged: true, generation: 3 });
    throw new Error("Unexpected route " + path);
  });
  vi.stubGlobal("fetch", fetch);
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}>
    <EntryFreezeBanner />
    <ArmPredictionRun provider="kalshi" market={pack.market.market_id} canArm onStarted={vi.fn()} />
  </EntryFreezeProvider>);
  expect(within(await screen.findByTestId("entry-freeze-banner")).getByText("New entries frozen")).toBeDefined();
  fireEvent.click(screen.getByText("Paper trade this market"));
  fireEvent.change(screen.getByLabelText("Strategy setup"), { target: { value: "pack" } });
  upload(pack);
  expect(await screen.findByRole("heading", { name: pack.id })).toBeDefined();

  const start = screen.getByRole("button", { name: "Start paper run from pack" }) as HTMLButtonElement;
  expect(start.disabled).toBe(true);
  const reason = document.getElementById(start.getAttribute("aria-describedby") ?? "");
  expect(reason?.textContent).toBe("New entries are frozen. Release the freeze in Operations to start a paper run.");
  expect(screen.queryByText(/Refresh the contract to check eligibility/)).toBeNull();

  fireEvent.click(start);
  expect(fetch.mock.calls.map(([path]) => path)).not.toContain("/api/v1/prediction-paper/arm");
});
