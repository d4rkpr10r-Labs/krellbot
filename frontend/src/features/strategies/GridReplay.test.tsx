import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";
import { GridReplay } from "./GridReplay";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const revision = "a".repeat(64);
const result = {
  version: 1, mode: "paper_replay", cash: "378",
  model: { id: "grid_cross", resolution: "bar", size: "unknown", assumptions: "Strict crossing" },
  fills: [{ bar: 3, side: "buy", level: 1, price: "10", qty: "4", reason: "limit", fee: "0", cash: "360" }],
  levels: [{ level: 1, buy: "10", sell: "12", held: "4", stop: "7", realized: "8", unrealized: "4",
    resting: {side: "sell", price: "12", qty: "4"}, pending_exit: null }],
  sha256: { pack: revision, recording: "b".repeat(64), decisions: "c".repeat(64), cash: "d".repeat(64) },
};
function submit() {
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: '{"frames":[]}' } });
  fireEvent.click(screen.getByRole("button", { name: "Replay grid" }));
}

it("binds grid replay to the validated editor revision and drops results on edit", async () => {
  const pack = { ...seedOwnedStrategyPack("Grid"), schema_version: 1.1, execution: {
    entries: [], grid: { model: "grid_cross", sell_limits: ["12","10"] },
  }};
  const client = {create: vi.fn(),edit:vi.fn(),validate:vi.fn(),arm:vi.fn()};
  const http = vi.fn().mockResolvedValue(new Response(JSON.stringify({revision_id: revision, result})));
  vi.stubGlobal("fetch", http);
  render(<Editor client={client} initial={{revision_id:revision,state:"validated",bytes:JSON.stringify(pack)}} />);
  submit();
  expect(await screen.findByText(/remaining cash 378/i)).toBeTruthy();
  expect(screen.getByText(/sell 4 at 12/i)).toBeTruthy();
  expect(screen.getByText(/available size unknown/i)).toBeTruthy();
  expect(screen.getByText(/bar 3 .*buy 4 at 10/i)).toBeTruthy();
  expect(screen.getByText(result.sha256.decisions)).toBeTruthy();
  expect(http).toHaveBeenCalledWith("/api/v1/strategies/drafts/"+revision+"/grid-replay",
    expect.objectContaining({method:"POST",body:'{"frames":[]}',headers:expect.objectContaining({"X-Krellbot-CSRF":"csrf"})}));
  expect(client.arm).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText(/Raw JSON/i), {target:{value: "{}"}});
  expect(screen.queryByText(/remaining cash/i)).toBeNull();
  expect(screen.queryByRole("button", {name:"Replay grid"})).toBeNull();
});

it("does not show a response for a different pack", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({
    revision_id:revision,result:{...result, sha256:{...result.sha256,pack:"f".repeat(64)}}
  }))));
  render(<GridReplay revision={revision}/>);
  submit();
  expect((await screen.findByRole("alert")).textContent).toMatch(/verify/i);
  expect(screen.queryByText(/remaining cash/i)).toBeNull();
});

it("an edit to the recording discards an in-flight replay", async () => {
  let finish!: (response:Response)=>void;
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(new Promise<Response>(resolve => { finish=resolve; })));
  render(<GridReplay revision={revision}/>);
  submit();
  fireEvent.change(screen.getByLabelText("Recording JSON"), {target:{value:"{}"}});
  finish(new Response(JSON.stringify({revision_id:revision,result})));
  await new Promise(resolve=>setTimeout(resolve, 1));
  expect(screen.queryByText(/remaining cash/i)).toBeNull();
  expect((screen.getByRole("button",{name:"Replay grid"}) as HTMLButtonElement).disabled).toBe(false);
});

function answer(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status });
}

it("shows the route's fixed refusal and never sends a person to a command line", async () => {
  const message = "Choose a recording of at most 1 MiB.";
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(413, { error: { code: "recording_too_large", message } })));
  render(<GridReplay revision={revision}/>);
  submit();
  expect((await screen.findByRole("alert")).textContent).toBe(message);
  const big = new File(["x".repeat(1024 * 1024 + 1)], "big.json", { type: "application/json" });
  const read = vi.spyOn(big, "text");
  fireEvent.change(screen.getByLabelText("Recording file"), { target: { files: [big] } });
  expect(screen.getByRole("alert").textContent).toBe(message);
  expect(read).not.toHaveBeenCalled();
  expect(screen.getByRole("region", { name: "Grid replay" }).textContent).not.toMatch(/krellbot grid|command/i);
});

it("does not blame the recording for a refusal that gives no reason", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(403, { detail: "csrf required" })));
  render(<GridReplay revision={revision}/>);
  submit();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toMatch(/could not run/i);
  expect(alert.textContent).not.toMatch(/recording|market|timeframe/i);
});

it("turning a page of fills keeps keyboard focus on the fill range", async () => {
  const fills = Array.from({ length: 30 }, (_, i) => ({ ...result.fills[0], bar: i + 1 }));
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(200, { revision_id: revision, result: { ...result, fills } })));
  render(<GridReplay revision={revision}/>);
  submit();
  const later = await screen.findByRole("button", { name: "Later fills" });
  later.focus();
  fireEvent.click(later);
  expect((later as HTMLButtonElement).disabled).toBe(true);
  expect(document.activeElement?.textContent).toBe("Fills 26–30 of 30");
  fireEvent.click(screen.getByRole("button", { name: "Earlier fills" }));
  expect(document.activeElement?.textContent).toBe("Fills 1–25 of 30");
});

it("labels results as simulated on this recording and a pending pack exit without bids", async () => {
  const levels = [{ ...result.levels[0], resting: null, pending_exit: "signal_exit" }];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(200, { revision_id: revision, result: { ...result, levels } })));
  render(<GridReplay revision={revision}/>);
  submit();
  expect(await screen.findByText(/not market performance/i)).toBeTruthy();
  expect(screen.getByText(/pack exit pending/i)).toBeTruthy();
  expect(screen.getByRole("region", { name: "Grid replay" }).textContent).not.toMatch(/bids/i);
});

it("a shown result clears when the recording is edited or another file is chosen", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => answer(200, { revision_id: revision, result })));
  render(<GridReplay revision={revision}/>);
  submit();
  expect(await screen.findByText(/remaining cash 378/i)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: '{"frames":[1]}' } });
  expect(screen.queryByText(/remaining cash/i)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Replay grid" }));
  expect(await screen.findByText(/remaining cash 378/i)).toBeTruthy();
  const file = new File(['{"frames":[]}'], "other.json", { type: "application/json" });
  fireEvent.change(screen.getByLabelText("Recording file"), { target: { files: [file] } });
  expect(screen.queryByText(/remaining cash/i)).toBeNull();
});

it("announces a replay in progress", async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(new Promise<Response>(resolve => { finish = resolve; })));
  render(<GridReplay revision={revision}/>);
  submit();
  expect(screen.getByRole("status").textContent).toMatch(/replaying/i);
  expect(screen.getByRole("button", { name: "Replay grid" }).getAttribute("aria-busy")).toBe("true");
  finish(answer(200, { revision_id: revision, result }));
  expect(await screen.findByText(/remaining cash 378/i)).toBeTruthy();
  expect(screen.queryByText(/replaying/i)).toBeNull();
});
