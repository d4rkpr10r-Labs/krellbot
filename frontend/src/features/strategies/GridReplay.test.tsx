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
