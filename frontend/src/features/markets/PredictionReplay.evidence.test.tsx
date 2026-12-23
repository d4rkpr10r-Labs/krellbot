import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionReplay } from "./PredictionReplay";
import type { PredictionPack } from "./PredictionPack";
import { ReplayHashes } from "./ReplayEvidence";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const pack: PredictionPack = {
  schema_version: 2, asset_class: "event_contract", id: "demo", minimum_edge: "0.02", leg_policy: "best_edge",
  market: { provider: "polymarket", market_id: "12" },
  forecast: { probability_yes: "0.84", source: "private input", input_version: "station-2", as_of_ms: 1, expires_at_ms: 1000000 },
  risk: { per_order_contracts: "2", per_market_capital: "10", per_run_capital: "14", max_loss: "4", max_open_markets: 1 },
};

it("labels a changed strategy and exports named hashes without raw input or account fields", async () => {
  const evidence = {
    format: "krellbot.prediction-evidence.v1", kind: "variant", pack_sha256: "1".repeat(64),
    recording_sha256: "2".repeat(64), scenario_sha256: "3".repeat(64),
    effective_pack_sha256: "4".repeat(64), ordered_decisions_sha256: "5".repeat(64),
    cash_sha256: "6".repeat(64), metadata_sha256: "7".repeat(64),
    scenario: {changes: {"risk.max_loss": "2.00"}}, metadata: {},
  };
  const saved = {pack, pack_revision: evidence.pack_sha256};
  const recording = {format: "krellbot.prediction-recording.v1", ...pack.market, source: "Fixture",
    observations: [{captured_at_ms: 1000}, {captured_at_ms: 2000}]};
  const posts: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_: string, options) => {
    posts.push(options.body);
    return Response.json({
      label: "Replay of recorded data", observation_count: 2, gaps_over_60s: 0,
      account: {cash:"2", fees:"0", realized_pnl:"0", note:"private input"}, events: [], evidence,
    });
  }));
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"), {target: {files: [{size:200, text: async () => JSON.stringify(recording)}]}});
  fireEvent.click(await screen.findByLabelText("Try a variant"));
  fireEvent.change(screen.getByLabelText("Variant maximum loss"), {target: {value:"2.00"}});
  fireEvent.click(screen.getByRole("button", {name:"Replay variant"}));
  expect(await screen.findByText("Strategy variant")).toBeDefined();
  expect(JSON.parse(posts[0]).strategy).toEqual({...saved, changes: {"risk.max_loss": "2.00"}});
  for (const name of ["Saved pack", "Recording", "Scenario", "Effective pack", "Ordered decisions", "Cash ledger", "Metadata"]) {
    expect(screen.getByText(name + " SHA-256", {selector: "dt"})).toBeDefined();
  }
  const blobs: Blob[] = [];
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL(blob: Blob) { blobs.push(blob); return "blob:receipt"; }
    static revokeObjectURL() {}
  });
  vi.spyOn(HTMLAnchorElement.prototype,"click").mockImplementation(() => {});
  fireEvent.click(screen.getByRole("button", {name:"Export replay evidence"}));
  const text = await new Promise<string>(resolve => {
    const reader = new FileReader(); reader.onload = () => resolve(String(reader.result)); reader.readAsText(blobs[0]);
  });
  expect(JSON.parse(text)).toEqual(evidence);
  fireEvent.click(screen.getByLabelText("Try a variant"));
  expect(screen.queryByText("Strategy variant")).toBeNull();
});

it("names the exact saved pack until a variant value differs from it", async () => {
  const saved = {pack, pack_revision: "1".repeat(64)};
  const recording = {format: "krellbot.prediction-recording.v1", ...pack.market, source: "Fixture",
    observations: [{captured_at_ms: 1000}, {captured_at_ms: 2000}]};
  const posts: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_: string, options) => {
    posts.push(options.body);
    return Response.json({error: {message: "End fixture " + posts.length}}, {status: 400});
  }));
  const limits = " The smallest capital or loss limit bounds this simulation." +
    " The forecast must have been current at the first observation.";
  const exact = () => screen.queryByText("Using the exact saved pack." + limits, {selector: "p"});
  const variant = () => screen.queryByText("Using a variant of the saved pack." + limits, {selector: "p"});
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"), {target: {files: [{size:200, text: async () => JSON.stringify(recording)}]}});
  fireEvent.click(await screen.findByLabelText("Try a variant"));
  expect(exact()).not.toBeNull();
  fireEvent.click(screen.getByRole("button", {name:"Replay recording"}));
  expect(await screen.findByText("End fixture 1")).toBeDefined();
  expect(JSON.parse(posts[0]).strategy).toEqual(saved);
  const loss = screen.getByLabelText("Variant maximum loss");
  fireEvent.change(loss, {target: {value:"2.00"}});
  expect(variant()).not.toBeNull();
  expect(exact()).toBeNull();
  fireEvent.click(screen.getByRole("button", {name:"Replay variant"}));
  expect(await screen.findByText("End fixture 2")).toBeDefined();
  expect(JSON.parse(posts[1]).strategy).toEqual({...saved, changes: {"risk.max_loss": "2.00"}});
  fireEvent.change(loss, {target: {value: pack.risk.max_loss}});
  expect(exact()).not.toBeNull();
  fireEvent.change(loss, {target: {value:"2.00"}});
  fireEvent.click(screen.getByLabelText("Try a variant"));
  expect(exact()).not.toBeNull();
  expect(variant()).toBeNull();
});

it("asks for a new replay when a response has no evidence", () => {
  render(<ReplayHashes />);
  expect(screen.getByText("Replay evidence unavailable. Run the replay again to compare inputs.")).toBeDefined();
  expect(screen.queryByRole("button", {name:"Export replay evidence"})).toBeNull();
});
