import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  const button = screen.getByRole("button",{name:"Replay grid"}) as HTMLButtonElement;
  expect(button.disabled).toBe(false);
  expect(button.getAttribute("aria-disabled")).toBe("false");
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
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("Internal Server Error", { status: 500 })));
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

it("one live region announces the replay and then its outcome once", async () => {
  let finish!: (response: Response) => void;
  const http = vi.fn().mockReturnValue(new Promise<Response>(resolve => { finish = resolve; }));
  vi.stubGlobal("fetch", http);
  render(<GridReplay revision={revision}/>);
  expect(screen.getAllByRole("status").map(node => node.textContent)).toEqual([""]);
  const button = screen.getByRole("button", { name: "Replay grid" }) as HTMLButtonElement;
  submit();
  expect(screen.getAllByRole("status").map(node => node.textContent)).toEqual(["Replaying the recording…"]);
  // It stays focusable while busy, and a second press sends nothing.
  expect(button.disabled).toBe(false);
  expect(button.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(button);
  expect(http).toHaveBeenCalledTimes(1);
  finish(answer(200, { revision_id: revision, result }));
  expect(await screen.findByText("1 simulated fill · Remaining cash 378")).toBeTruthy();
  expect(screen.getAllByRole("status").map(node => node.textContent)).toEqual(["1 simulated fill · Remaining cash 378"]);
  expect(button.getAttribute("aria-disabled")).toBe("false");
});

it("a read-only or signed-out Tailscale session is told what to do", async () => {
  const cases: Array<[number, unknown, string]> = [
    [403, { code: "remote_read_only", ok: false, effect: "refused", message: "Read-only.", detail: "Read-only." },
      "This Tailscale session is read-only, so it can't run this replay. Replay the grid from a local session on this computer."],
    [401, { detail: "session required" },
      "This page's session has ended. Reload the page and log in again, then replay the grid again."],
    [403, { detail: "csrf required" }, "This page's session has ended. Reload the page, then replay the grid again."],
  ];
  for (const [status, body, message] of cases) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(status, body)));
    const view = render(<GridReplay revision={revision}/>);
    submit();
    expect((await screen.findByRole("alert")).textContent).toBe(message);
    view.unmount();
  }
});

it("focus moves to the outcome only from the Replay button or from nowhere", async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn().mockImplementation(() => new Promise<Response>(resolve => { finish = resolve; })));
  render(<GridReplay revision={revision}/>);
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: '{"frames":[]}' } });
  const button = screen.getByRole("button", { name: "Replay grid" });
  button.focus();
  fireEvent.click(button);
  expect(document.activeElement).toBe(button);
  finish(answer(200, { revision_id: revision, result }));
  await screen.findByText(/remaining cash 378/i);
  expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Simulated result" }));

  // Focus that dropped to the page moves to a refusal.
  button.focus();
  fireEvent.click(button);
  button.blur();
  expect(document.activeElement).toBe(document.body);
  finish(answer(409, { error: { code: "grid_not_validated", message: "Save and validate this exact grid revision first." } }));
  expect(await screen.findByRole("alert")).toBe(document.activeElement);

  // Focus the person moved elsewhere stays there.
  const recording = screen.getByLabelText("Recording JSON");
  button.focus();
  fireEvent.click(button);
  recording.focus();
  finish(answer(200, { revision_id: revision, result }));
  await screen.findByText(/remaining cash 378/i);
  expect(document.activeElement).toBe(recording);
});

it("an edited recording or a closed panel aborts the request", async () => {
  const signals: AbortSignal[] = [];
  vi.stubGlobal("fetch", vi.fn().mockImplementation((_url: string, init: RequestInit) => {
    signals.push(init.signal as AbortSignal);
    return new Promise<Response>(() => {});
  }));
  const view = render(<GridReplay revision={revision}/>);
  submit();
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: '{"frames":[1]}' } });
  expect(signals[0].aborted).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Replay grid" }));
  expect(signals[1].aborted).toBe(false);
  view.unmount();
  expect(signals[1].aborted).toBe(true);
});

it("a file read that finishes late never replaces a newer recording", async () => {
  vi.stubGlobal("fetch", vi.fn());
  render(<GridReplay revision={revision}/>);
  let late!: (text: string) => void;
  const slow = new File(["{}"], "slow.json", { type: "application/json" });
  vi.spyOn(slow, "text").mockReturnValue(new Promise<string>(resolve => { late = resolve; }));
  fireEvent.change(screen.getByLabelText("Recording file"), { target: { files: [slow] } });
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: "typed" } });
  late('{"frames":"from the file"}');
  await new Promise(resolve => setTimeout(resolve, 1));
  expect((screen.getByLabelText("Recording JSON") as HTMLTextAreaElement).value).toBe("typed");
  let fail!: (cause: Error) => void;
  const broken = new File(["{}"], "broken.json", { type: "application/json" });
  vi.spyOn(broken, "text").mockReturnValue(new Promise<string>((_, reject) => { fail = reject; }));
  fireEvent.change(screen.getByLabelText("Recording file"), { target: { files: [broken] } });
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: "typed again" } });
  fail(new Error("unreadable"));
  await new Promise(resolve => setTimeout(resolve, 1));
  expect(screen.queryByRole("alert")).toBeNull();
  expect((screen.getByLabelText("Recording JSON") as HTMLTextAreaElement).value).toBe("typed again");
});

it("fills name a pack exit as the levels do, and bars count from zero", async () => {
  const fills = [{ ...result.fills[0], side: "sell", reason: "signal_exit" }];
  const levels = [{ ...result.levels[0], resting: null, pending_exit: "signal_exit" }];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(200, { revision_id: revision, result: { ...result, fills, levels } })));
  render(<GridReplay revision={revision}/>);
  submit();
  expect(await screen.findByText(/bar 3 .*sell 4 at 10 · pack exit/i)).toBeTruthy();
  expect(screen.getByText(/pack exit pending/i)).toBeTruthy();
  expect(screen.getByText(/bars count from zero/i)).toBeTruthy();
  expect(screen.getByRole("region", { name: "Grid replay" }).textContent).not.toMatch(/signal/i);
});

function gridPack() {
  return { ...seedOwnedStrategyPack("Grid"), schema_version: 1.1, execution: {
    entries: [], grid: { model: "grid_cross", sell_limits: ["12","10"] },
  }};
}

it("the grid replay is the editor's only primary action", () => {
  const client = {create: vi.fn(),edit:vi.fn(),validate:vi.fn(),arm:vi.fn()};
  const view = render(<Editor client={client} initial={{revision_id:revision,state:"validated",bytes:JSON.stringify(gridPack())}} />);
  const primary = Array.from(view.container.querySelectorAll(".kbot-strategy-editor__action--primary"));
  expect(primary.map(node => node.textContent)).toEqual(["Replay grid"]);
});

it("a panel belongs to one revision, so another validated revision starts empty", async () => {
  const other = "b".repeat(64);
  const pack = gridPack();
  const client = {create: vi.fn(), edit: vi.fn(), arm: vi.fn(),
    validate: vi.fn().mockResolvedValue({ revision_id: other, state: "validated", pack, errors: [] })};
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(200, { revision_id: revision, result })));
  render(<Editor client={client} initial={{revision_id:revision,state:"validated",bytes:JSON.stringify(pack)}} />);
  submit();
  expect(await screen.findByText(/remaining cash 378/i)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Validate" }));
  await waitFor(() => expect(client.validate).toHaveBeenCalled());
  await waitFor(() => expect(screen.queryByText(/remaining cash/i)).toBeNull());
  expect((screen.getByLabelText("Recording JSON") as HTMLTextAreaElement).value).toBe("");
});

it("editing the plan aborts a replay still running", () => {
  const signals: AbortSignal[] = [];
  vi.stubGlobal("fetch", vi.fn().mockImplementation((_url: string, init: RequestInit) => {
    signals.push(init.signal as AbortSignal);
    return new Promise<Response>(() => {});
  }));
  const client = {create: vi.fn(),edit:vi.fn(),validate:vi.fn(),arm:vi.fn()};
  render(<Editor client={client} initial={{revision_id:revision,state:"validated",bytes:JSON.stringify(gridPack())}} />);
  submit();
  fireEvent.change(screen.getByLabelText(/Raw JSON/i), {target:{value: "{}"}});
  expect(signals).toHaveLength(1);
  expect(signals[0].aborted).toBe(true);
});
