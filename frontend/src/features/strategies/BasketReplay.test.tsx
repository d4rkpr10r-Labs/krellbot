import { createHash } from "node:crypto";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { GridReplay } from "./GridReplay";
import examples from "./basketReplayExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

type Row = Record<string, any>;
type Name = "inside" | "frozen" | "stops" | "full_stop";
// The route's own answers, each for its saved plan, written through it by tests/test_basket_api.py.
const answers = examples as unknown as Record<Name, { plan: Row; recording: Row; body: { revision_id: string; result: Row } }>;
const { plan } = answers.inside;
const revision = answers.inside.body.revision_id;
const unverified = "Cannot verify this basket result. Validate the saved revision and try again.";

function hash(value: unknown) {
  const keys = new Set<string>();
  JSON.stringify(value, (key, child) => { keys.add(key); return child; });
  return createHash("sha256").update(JSON.stringify(value, [...keys].sort())).digest("hex");
}

/** An answer as the route sent it, or with one change and its ledger and decision digests sealed again. */
function reply(name: Name, change?: (body: Row) => void, reseal = true) {
  const body = structuredClone(answers[name].body) as Row;
  if (change) {
    change(body);
    const r = body.result;
    if (reseal && r?.sha256) {
      r.sha256.cash = hash({ starting_cash: r.starting_cash, quote: r.quote, cash: r.cash, equity: r.equity, weights: r.weights });
      r.sha256.decisions = hash({ signals: r.decisions, fills: r.fills });
    }
  }
  return Response.json(body);
}

/** The panel as the Editor mounts it for a scenario's saved, validated plan. */
function panel(name: Name = "inside", saved: Row = answers[name].plan) {
  return render(<GridReplay revision={answers[name].body.revision_id} kind="basket" plan={saved} />);
}

function submit(name: Name = "inside") {
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: JSON.stringify(answers[name].recording) } });
  fireEvent.click(screen.getByRole("button", { name: "Replay basket" }));
}

const items = () => screen.getAllByRole("listitem").map(node => node.textContent);
const status = () => screen.getAllByRole("status").map(node => node.textContent);
const client = () => ({ create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() });

it("replays the saved basket and shows weights, targets, cash, stops and drift in the engine's exact text", async () => {
  const http = vi.fn().mockResolvedValue(reply("inside"));
  vi.stubGlobal("fetch", http);
  const strategies = client();
  render(<Editor client={strategies} initial={{ revision_id: revision, state: "validated", bytes: JSON.stringify(plan) }} />);
  submit();
  expect(await screen.findByText("4 simulated fills · Inside the drift band at the last close")).toBeTruthy();
  expect(http).toHaveBeenCalledWith("/api/v1/strategies/drafts/" + revision + "/basket-replay", expect.objectContaining({
    method: "POST", body: JSON.stringify(answers.inside.recording),
    headers: expect.objectContaining({ "X-Krellbot-CSRF": "csrf", "Content-Type": "application/json" }),
  }));
  expect(screen.getByText("Simulated on this recording. Not market performance.")).toBeTruthy();
  expect(screen.getByText("Starting cash 1000 USD · Remaining cash 298.72382736760 USD · Equity 1493.61913766760 USD")).toBeTruthy();
  expect(items()).toEqual(expect.arrayContaining([
    "BTC Weight 50.0000000111273346603963546971609226269409857288499631264565% · Target 50% · Quantity 37.34047845 · Stop 8.0",
    "ETH Weight 29.9999999999812535878164201003898612615189923224784717829398% · Target 30% · Quantity 89.61714826 · Stop 4.0",
    "USD cash Weight 19.9999999888914117517872252024492161115400219486715650906037% · Target 20% · 298.72382736760 USD",
    "Bar 2 · Entry signal · Rebalanced · Drift 80.0 at the open, " +
      "0.000000006966220799998065062510592537448237057816798377674800 at the close · Cash 199.36204153680 · Equity 996.81020733680",
    "Bar 2 · BTC · buy 49.84051036 at 10 · rebalance · Fee 1.99362041440 · Cash 499.60127598560",
    "Bar 4 · ETH · buy 29.80853582 at 5 · rebalance · Fee 0.59617071640 · Cash 298.72382736760",
  ]));
  expect(screen.getByText(answers.inside.body.result.sha256.recording)).toBeTruthy();
  expect(strategies.arm).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText(/Raw JSON/i), { target: { value: "{}" } });
  expect(screen.queryByText(/simulated fills/i)).toBeNull();
  expect(screen.queryByRole("button", { name: "Replay basket" })).toBeNull();
});

it("says plainly when the basket ends outside the band and names a frozen bar's refused purchase", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("frozen")));
  panel("frozen");
  submit("frozen");
  expect(await screen.findByText("3 simulated fills · Outside the drift band at the last close")).toBeTruthy();
  const band = screen.getByText("Outside the drift band at the last close.").closest("p");
  expect(band?.textContent).toBe("Outside the drift band at the last close. The largest gap between a weight and its target is " +
    "10.0065642928599144772928486426131207332247205423769539588516 percentage points.");
  expect(items()).toContain("Bar 4 · Entry signal · Frozen: a purchase was refused · Drift " +
    "16.6666666605672106663893356253330969345063453047136440293300 at the open, " +
    "10.0065642928599144772928486426131207332247205423769539588516 at the close · Cash 448.36267718400 · Equity 1494.21530838400");
});

it("names warm-up, stops at the open and during the bar, and flat and exit signals as the guide does", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("stops")));
  panel("stops");
  submit("stops");
  expect(await screen.findByText("7 simulated fills · Outside the drift band at the last close")).toBeTruthy();
  const held = answers.stops.body.result.decisions[4].open_drift_pct;
  expect(items()).toEqual(expect.arrayContaining([
    "Bar 1 · Warm-up · Drift 80.0 at the close · Cash 1000 · Equity 1000",
    "Bar 3 · Entry signal · Stop at the open, so no rebalance · Drift 30.0 at the close · Cash 431.682615698736 · Equity 930.087719298736",
    "Bar 5 · Entry signal · Stop during the bar · Drift " + held + " at the open, 50.0 at the close · Cash 555.816161686524 · Equity 834.467312269524",
    "Bar 6 · Flat signal · Drift 50.0 at the close · Cash 555.816161686524 · Equity 834.467312269524",
    "Bar 7 · Exit signal · Drift 80.0 at the close · Cash 833.352707667192 · Equity 833.352707667192",
    "Bar 3 · ETH · sell 59.80861244 at 3.9 · stop · Fee 0.933014354064 · Cash 431.682615698736",
    "Bar 5 · BTC · sell 46.44185844 at 8.0 · stop · Fee 1.486139470080 · Cash 555.816161686524",
    "Bar 7 · ETH · sell 71.44901297 at 3.9 · exit signal · Fee 1.114604602332 · Cash 833.352707667192",
    "BTC Weight 0% · Target 50% · Quantity 0 · No stop",
  ]));
  expect(screen.getByText(/Bars count from zero.*Bar 0 trades nothing/)).toBeTruthy();
});

it("shows a stop at zero, as a 100% stop leaves it, as a stop that never triggers", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("full_stop")));
  panel("full_stop");
  submit("full_stop");
  expect(await screen.findByText("4 simulated fills · Inside the drift band at the last close")).toBeTruthy();
  expect(items()).toEqual(expect.arrayContaining([
    "BTC Weight 50.0000000111273346603963546971609226269409857288499631264565% · Target 50% · Quantity 37.34047845 · Stop never triggers",
    "ETH Weight 29.9999999999812535878164201003898612615189923224784717829398% · Target 30% · Quantity 89.61714826 · Stop never triggers",
  ]));
});

it.each<[string, (body: Row) => void, boolean?]>([
  ["another plan's digest", body => { body.result.sha256.pack = "f".repeat(64); }],
  ["another revision", body => { body.revision_id = "f".repeat(64); }],
  ["another recording's digest", body => { body.result.sha256.recording = answers.frozen.body.result.sha256.recording; }],
  ["another model", body => { body.result.model.id = "next_open"; }],
  ["another model version", body => { body.result.model.version = 2; }],
  ["a known size", body => { body.result.model.size = "full"; }],
  ["a field the engine never sends", body => { body.result.note = "Fills from the live book."; }],
  ["a weight given as a number", body => { body.result.weights[0].quantity = 37.34; }],
  ["a weight rounded for show", body => { body.result.weights[0].weight_pct = "50.00"; }, false],
  ["a fill changed after sealing", body => { body.result.fills[0].price = "9"; }, false],
  ["the quote currency before an asset", body => { body.result.weights.reverse(); }],
  ["bars out of order", body => { body.result.decisions.reverse(); }],
  ["a signal the engine never names", body => { body.result.decisions[0].signal = "long"; }],
  ["a fill reason the engine never names", body => { body.result.fills[0].reason = "limit"; }],
  ["a fill in a market the basket does not hold", body => { body.result.fills[0].symbol = "SOL"; }],
  ["no ordered decision digest", body => { delete body.result.sha256.decisions; }, false],
  // No digest covers the verdict or the model, so the panel checks them against the saved plan and the engine's words.
  ["a band verdict the last drift does not support", body => { body.result.within_tolerance = false; }],
  ["other model words", body => { body.result.model.assumptions = "Fills from the live book."; }],
  ["another resolution", body => { body.result.model.resolution = "tick"; }],
  ["another timeframe", body => { body.result.model.timeframe = "4h"; }],
  ["an outcome the engine never names", body => { body.result.decisions[0].reason = "hold"; }],
  ["the quote currency listed as an asset", body => {
    body.result.weights[0].symbol = "USD";
    for (const fill of body.result.fills) if (fill.symbol === "BTC") fill.symbol = "USD";
  }],
  ["a first fill beyond the fills", body => { body.result.decisions[0].first_fill = body.result.fills.length + 1; }],
  ["a signed amount", body => { body.result.fills[0].cash = "-" + body.result.fills[0].cash; }],
])("refuses an answer with %s and shows nothing", async (_, change, reseal = true) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("inside", change, reseal)));
  panel();
  submit();
  expect((await screen.findByRole("alert")).textContent).toBe(unverified);
  expect(status()).toEqual([""]);
  expect(screen.queryByRole("heading", { name: "Simulated result" })).toBeNull();
});

it.each([["0.05", true], ["0.0500000000000000000000001", false]])(
  "with a saved band of 0.05, an inside verdict at a last drift of %s is shown: %s",
  async (drift, shown) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("inside", body => { body.result.decisions.at(-1).max_drift_pct = drift; })));
    panel();
    submit();
    if (shown) expect(await screen.findByText("4 simulated fills · Inside the drift band at the last close")).toBeTruthy();
    else expect((await screen.findByRole("alert")).textContent).toBe(unverified);
  },
);

it("checks the verdict against the saved plan's own band", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("frozen")));
  const wide = structuredClone(answers.frozen.plan);
  wide.mode.threshold_pct = 20;
  panel("frozen", wide);
  submit("frozen");
  expect((await screen.findByRole("alert")).textContent).toBe(unverified);
});

it("refuses an answer for a recording other than the one sent", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("inside")));
  panel();
  submit("frozen");
  expect((await screen.findByRole("alert")).textContent).toBe(unverified);
  expect(screen.queryByText(/simulated fills/i)).toBeNull();
});

it("checks the recording as the engine reads it, with or without a byte order mark or spacing", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => reply("inside")));
  panel();
  fireEvent.change(screen.getByLabelText("Recording JSON"),
    { target: { value: "\uFEFF" + JSON.stringify(answers.inside.recording, null, 2) } });
  fireEvent.click(screen.getByRole("button", { name: "Replay basket" }));
  expect(await screen.findByText("4 simulated fills · Inside the drift band at the last close")).toBeTruthy();
});

it("shows nothing when the browser can't compute SHA-256", async () => {
  vi.stubGlobal("crypto", {});
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("inside")));
  panel();
  submit();
  expect((await screen.findByRole("alert")).textContent).toBe(unverified);
  expect(screen.queryByText(/simulated fills/i)).toBeNull();
});

it("an answer still being checked is dropped when the recording changes", async () => {
  const subtle = crypto.subtle;
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const digest = vi.fn(async (algorithm: AlgorithmIdentifier, data: BufferSource) => {
    await gate;
    return subtle.digest(algorithm, data);
  });
  vi.stubGlobal("crypto", { subtle: { digest } });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("inside")));
  panel();
  submit();
  await waitFor(() => expect(digest).toHaveBeenCalled());
  expect(status()).toEqual(["Replaying the recording…"]);
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: "{}" } });
  release();
  await new Promise(resolve => setTimeout(resolve, 10));
  expect(screen.queryByText(/simulated fills/i)).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(status()).toEqual([""]);
  expect(screen.getByRole("button", { name: "Replay basket" }).getAttribute("aria-disabled")).toBe("false");
});

it("a long result mounts one page of bars and one page of fills at a time", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("inside", ({ result }) => {
    const [fill] = result.fills;
    result.fills = Array.from({ length: 3000 }, (_, i) => ({ ...fill, bar: i + 1 }));
    const [, row] = result.decisions;
    result.decisions = Array.from({ length: 3000 }, (_, i) => ({ ...row, bar: i + 1, first_fill: i }));
  })));
  panel();
  submit();
  expect(await screen.findByText("3000 simulated fills · Inside the drift band at the last close")).toBeTruthy();
  expect(items()).toHaveLength(3 + 25 + 25);
  const later = screen.getByRole("button", { name: "Later bars" });
  later.focus();
  fireEvent.click(later);
  expect(document.activeElement?.textContent).toBe("Bars 26–50 of 3000");
  expect(items()).toHaveLength(3 + 25 + 25);
  expect(screen.getByText("Fills 1–25 of 3000")).toBeTruthy();
});

it("a basket's only primary action is its replay, and it cannot open in Run or Research", () => {
  const view = render(<Editor client={client()} onOpenResearch={vi.fn()}
    initial={{ revision_id: revision, state: "validated", bytes: JSON.stringify(plan) }} />);
  const primary = Array.from(view.container.querySelectorAll(".kbot-strategy-editor__action--primary"));
  expect(primary.map(node => node.textContent)).toEqual(["Replay basket"]);
  expect((screen.getByTestId("editor-open-in-run") as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByRole("button", { name: "Backtest in Research" })).toBeNull();
  expect(screen.getByText(/cannot open in Run or be backtested/)).toBeTruthy();
  view.unmount();
  render(<Editor client={client()} initial={{ revision_id: revision, state: "draft", bytes: JSON.stringify(plan) }} />);
  expect(screen.queryByRole("region", { name: "Basket replay" })).toBeNull();
});

it("a read-only or signed-out Tailscale session is told what to do about the basket", async () => {
  const cases: Array<[number, unknown, string]> = [
    [403, { code: "remote_read_only", ok: false, effect: "refused", message: "Read-only.", detail: "Read-only." },
      "This Tailscale session is read-only, so it can't run this replay. Replay the basket from a local session on this computer."],
    [401, { detail: "session required" },
      "This page's session has ended. Reload the page and log in again, then replay the basket again."],
    [403, { detail: "csrf required" }, "This page's session has ended. Reload the page, then replay the basket again."],
    [409, { error: { code: "basket_not_validated", message: "Save and validate this exact basket revision first." } },
      "Save and validate this exact basket revision first."],
  ];
  for (const [code, body, message] of cases) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(body, { status: code })));
    const view = panel();
    submit();
    expect((await screen.findByRole("alert")).textContent).toBe(message);
    view.unmount();
  }
});
