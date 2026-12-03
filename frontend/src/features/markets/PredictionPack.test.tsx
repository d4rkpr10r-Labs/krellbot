import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ArmPredictionRun } from "./PaperMarkets";
import { ExportPredictionPack } from "./PredictionPack";

const pack = {
  schema_version: 2, asset_class: "event_contract", id: "forecast-demo",
  market: { provider: "kalshi", market_id: "EXAMPLE-26DEC-YES" },
  forecast: { probability_yes: "0.6100", source: "<b>forecast</b>", input_version: "manual-v1", as_of_ms: 1796256000000, expires_at_ms: 1796342400000 },
  minimum_edge: "0.0400", leg_policy: "best_edge",
  risk: { per_order_contracts: "2.5", per_market_capital: "12", per_run_capital: "12", max_loss: "12", max_open_markets: 1 },
};
const revision = "a".repeat(64);

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

function upload(obj: unknown) {
  const contents = JSON.stringify(obj);
  // Provide the browser File.text() method in jsdom.
  const file = Object.assign(new File([contents], "strategy.json"), { text: async () => contents });
  fireEvent.change(screen.getByLabelText("Strategy pack JSON"), { target: { files: [file] } });
}

it("previews the file locally, rejects the wrong market, and arms only on explicit submission", async () => {
  const fetch = vi.fn(async () => Response.json({}));
  vi.stubGlobal("fetch", fetch);
  const started = vi.fn();
  render(<ArmPredictionRun provider="kalshi" market={pack.market.market_id} canArm onStarted={started} />);
  fireEvent.click(screen.getByText("Paper trade this market"));
  fireEvent.change(screen.getByLabelText("Strategy setup"), { target: { value: "pack" } });
  upload({ ...pack, market: { provider: "polymarket", market_id: "123" } });
  expect((await screen.findByRole("alert")).textContent).toContain("Polymarket · 123");
  expect(screen.queryByText("Start paper run from pack")).toBeNull();
  upload({ ...pack, risk: { ...pack.risk, max_loss: { amount: 12 } } });
  expect((await screen.findByRole("alert")).textContent).toContain("version 2 event-contract");
  upload(pack);
  expect(await screen.findByRole("heading", { name: pack.id })).toBeDefined();
  expect(screen.getByText("<b>forecast</b>")).toBeDefined();
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Start paper run from pack" }));
  await waitFor(() => expect(started).toHaveBeenCalledOnce());
  expect(fetch).toHaveBeenCalledWith("/api/v1/prediction-paper/arm", expect.objectContaining({
    method: "POST", body: JSON.stringify({ pack }), credentials: "same-origin", headers: expect.objectContaining({ "X-Krellbot-CSRF": expect.any(String) }),
  }));
});

it("reads just this run, exporting the stored pack with its precision and revision", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ pack, pack_revision: revision })));
  const blobs: Blob[] = [];
  const save = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  const url = class extends URL {
    static createObjectURL(blob: Blob) { blobs.push(blob); return "blob:pack"; }
    static revokeObjectURL() { }
  };
  vi.stubGlobal("URL", url);
  render(<ExportPredictionPack runId={pack.id} />);
  fireEvent.click(screen.getByRole("button", { name: "Export strategy pack" }));
  expect(await screen.findByText(revision)).toBeDefined();
  expect(fetch).toHaveBeenCalledWith("/api/v1/prediction-paper/runs/forecast-demo", expect.objectContaining({ credentials: "same-origin" }));
  expect(save).toHaveBeenCalledOnce();
  const text = await new Promise<string>(resolve => {
    const reader = new FileReader(); reader.onload = () => resolve(String(reader.result)); reader.readAsText(blobs[0]);
  });
  expect(JSON.parse(text)).toEqual(pack);
});
