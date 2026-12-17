import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ArmPredictionRun, PredictionRunsPanel } from "./PaperMarkets";
import { previewPack, type PredictionPack } from "./PredictionPack";

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const fixture: PredictionPack = {
  schema_version: 2, asset_class: "event_contract", id: "weather",
  market: { provider: "polymarket", market_id: "123" },
  forecast: { probability_yes: "0.3000", source: "Fixture signal", input_version: "model-v2", as_of_ms: 1700000000123, expires_at_ms: 1700003600456 },
  minimum_edge: "0.0200", leg_policy: "best_edge",
  entry: { kind: "mean_reversion", leg: "no", lookback: 5, drop: "0.033" },
  risk: { per_order_contracts: "10.50", per_market_capital: "12", per_run_capital: "100", max_loss: "8.250",
    max_open_markets: 1, sizing: { kind: "kelly", fraction: "0.2500" }, category_capital: "9.5", daily_loss: "15", take_profit: "0.7", stop_loss: "0.30" },
};

function change(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}
function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}
function setup(canArm = true) {
  const started = vi.fn(), replay = vi.fn();
  render(<ArmPredictionRun provider="polymarket" market="123" canArm={canArm} onStarted={started} onReplay={replay} />);
  click(canArm ? "Paper trade this market" : "Build a replay pack");
  return { started, replay };
}
function enterForecast() {
  const local = (ms: number) => new Date(ms - new Date(ms).getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  change("YES probability (0 to 1)", "0.3500");
  change("Estimate source", "User forecast");
  change("Estimate observed (local time)", local(Date.now() - 3600000));
  change("Estimate expires (local time)", local(Date.now() + 3600000));
  change("Run ID", "forecast-1");
}

it("validates a threshold pack, invalidates stale checks and explicitly arms the reviewed version", async () => {
  const fetch = vi.fn(async (path: string, _init: RequestInit) =>
    Response.json(path.endsWith("/validate") ? { valid: true, capital: "9.25" } : {}));
  vi.stubGlobal("fetch", fetch);
  const { started } = setup();
  change("Strategy setup", "threshold");
  change("Contract side", "no");
  change("Maximum ask", "0.55");
  enterForecast();
  change("Position sizing", "percent");
  change("Available cash (%)", "20");
  fireEvent.click(screen.getByText("Exposure and daily loss limits"));
  change("Capital per market", "10");
  change("Maximum loss per run", "9.25");
  change("Category exposure limit", "20");
  change("Daily loss limit", "30");
  fireEvent.click(screen.getByText("Take profit and stop loss"));
  change("Take profit bid", "0.80");
  change("Stop loss bid", "0.25");
  click("Validate pack");
  await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Simulated allocation 9.25"));
  expect(started).not.toHaveBeenCalled();
  expect(fetch).toHaveBeenCalledExactlyOnceWith("/api/v1/prediction-paper/validate", expect.objectContaining({
    method: "POST", credentials: "same-origin", headers: expect.objectContaining({ "X-Krellbot-CSRF": expect.any(String) }),
  }));
  expect(JSON.parse(String(fetch.mock.calls[0][1].body)).pack).toMatchObject({
    id: "forecast-1", market: fixture.market, minimum_edge: "0.02", leg_policy: "best_edge",
    entry: { kind: "threshold", leg: "no", max_price: "0.55" },
    forecast: { probability_yes: "0.3500", input_version: "manual-v1" },
    risk: { per_run_capital: "100", per_market_capital: "10", max_loss: "9.25", category_capital: "20", daily_loss: "30",
      sizing: { kind: "percent", percent: "20" }, take_profit: "0.80", stop_loss: "0.25" },
  });
  change("Strategy setup", "closing_window");
  expect(screen.queryByText("Download pack")).toBeNull();
  change("Minutes before close", "90");
  click("Validate pack");
  await screen.findByText("Download pack");
  change("Maximum contracts per order", "10");
  expect(screen.queryByText("Download pack")).toBeNull();
  click("Validate pack");
  await screen.findByText("Download pack");
  click("Start paper run");
  await waitFor(() => expect(started).toHaveBeenCalledOnce());
  const [path, request] = fetch.mock.calls[3];
  expect(path).toBe("/api/v1/prediction-paper/arm");
  expect(request.body).toBe(fetch.mock.calls[2][1].body);
  expect(JSON.parse(String(request.body)).pack.entry).toEqual({ kind: "closing_window", minutes: 90 });
});

it("edits and saves a historical forecast offline with exact caps, milliseconds and source version, then passes it to replay", async () => {
  const fetch = vi.fn(async () => Response.json({ valid: true, capital: "8.250" }));
  vi.stubGlobal("fetch", fetch);
  const blobs: Blob[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL(blob: Blob) { blobs.push(blob); return "blob:edited"; }
    static revokeObjectURL() {}
  });
  const { started, replay } = setup(false);
  change("Strategy setup", "pack");
  const contents = JSON.stringify(fixture);
  const file = Object.assign(new File([contents], "forecast.json"), { text: async () => contents });
  fireEvent.change(screen.getByLabelText("Strategy pack JSON"), { target: { files: [file] } });
  fireEvent.click(await screen.findByText("Edit pack"));
  change("Run ID", "weather-copy");
  change("Minimum drop from average", "0.05");
  click("Validate pack");
  await screen.findByText("Download pack");
  click("Download pack");
  const text = await new Promise<string>(resolve => {
    const reader = new FileReader(); reader.onload = () => resolve(String(reader.result)); reader.readAsText(blobs[0]);
  });
  const edited = { ...fixture, id: "weather-copy", entry: { ...fixture.entry, drop: "0.05" } };
  expect(JSON.parse(text)).toEqual(edited);
  click("Use in replay");
  expect(replay).toHaveBeenCalledWith(edited);
  expect((screen.getByText("Start paper run") as HTMLButtonElement).disabled).toBe(true);
  expect(started).not.toHaveBeenCalled();
  expect(fetch).toHaveBeenCalledOnce();
});

it("shows local validation errors without allowing export or starting a run", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ error: { message: "Check the stop loss." } }, { status: 400 })));
  const { started } = setup();
  enterForecast();
  click("Validate pack");
  expect((await screen.findByRole("alert")).textContent).toBe("Check the stop loss.");
  expect(screen.queryByText("Download pack")).toBeNull();
  expect(started).not.toHaveBeenCalled();
});

it("refuses unsafe optional pack values before previewing them", () => {
  for (const invalid of [
    { ...fixture, entry: null },
    { ...fixture, entry: { kind: "threshold", leg: {}, max_price: "0.4" } },
    { ...fixture, risk: { ...fixture.risk, sizing: { kind: "kelly", fraction: [] } } },
    { ...fixture, risk: { ...fixture.risk, take_profit: { price: 0.9 } } },
  ]) expect(() => previewPack(invalid)).toThrow(/version 2/);
});

it("shows the strategy and exit, and allows releasing its limits after a position closes", async () => {
  const changed = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ runs: [{
    run_id: fixture.id, ...fixture.market, ...fixture.forecast, minimum_edge: fixture.minimum_edge,
    pack: fixture, capital: "8.250", state: "armed", exited: true, last_check_ms: 1000,
    last_decision: { status: "filled", reason: "take_profit", intent: "sell_no", quantity: "5", limit_price: "0.72" },
    account: { cash: "9", available: "9", reserved: "0", fees: "0.1", realized_pnl: "0.85", positions: [], orders: [] },
  }] })));
  render(<PredictionRunsPanel initiallyOpen onRunsChanged={changed} />);
  expect(await screen.findByText("Exited")).toBeDefined();
  expect(screen.getByText(/sell no · 5 contracts/)).toBeDefined();
  expect(screen.queryByText("Pause entries")).toBeNull();
  fireEvent.click(screen.getByText("Strategy and estimate"));
  expect(screen.getByText(/Mean reversion · NO/)).toBeDefined();
  expect(screen.getByText(/Take profit at bid ≥ 0.7/)).toBeDefined();
  click("Stop run");
  click("Confirm stop");
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
});
