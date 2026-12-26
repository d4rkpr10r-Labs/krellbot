import { createHash } from "node:crypto";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { GridReplay } from "./GridReplay";
import examples from "./marginReplayExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

type Row = Record<string, any>;
type Name = "short" | "gap" | "borrow" | "refused";
// The route's own answers, each for its saved plan, written through it by tests/test_margin_api.py.
const answers = examples as unknown as Record<Name, { plan: Row; recording: Row; body: { revision_id: string; result: Row } }>;
const { plan } = answers.short;
const revision = answers.short.body.revision_id;
const unverified = "Cannot verify this margin result. Validate the saved revision and try again.";

function hash(value: unknown) {
  const keys = new Set<string>();
  JSON.stringify(value, (key, child) => { keys.add(key); return child; });
  return createHash("sha256").update(JSON.stringify(value, [...keys].sort())).digest("hex");
}

const LEDGER = ["starting_cash", "quote", "product", "side", "leverage", "cash", "equity", "collateral", "signed_quantity",
  "entry_price", "stop", "liquidation_price", "net_carry", "liquidations", "uncovered"];

/** An answer as the route sent it, or with one change and its ledger and decision digests sealed again. */
function reply(name: Name, change?: (body: Row) => void, reseal = true) {
  const body = structuredClone(answers[name].body) as Row;
  if (change) {
    change(body);
    const r = body.result;
    if (reseal && r?.sha256) {
      r.sha256.cash = hash(Object.fromEntries(LEDGER.map(key => [key, r[key]])));
      r.sha256.decisions = hash({ signals: r.decisions, fills: r.fills, carry: r.carry });
    }
  }
  return Response.json(body);
}

/** The panel as the Editor mounts it for a scenario's saved, validated plan. */
function panel(name: Name = "short", saved: Row = answers[name].plan) {
  return render(<GridReplay revision={answers[name].body.revision_id} kind="margin" plan={saved} />);
}

function submit(name: Name = "short") {
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: JSON.stringify(answers[name].recording) } });
  fireEvent.click(screen.getByRole("button", { name: "Replay margin plan" }));
}

const items = () => screen.getAllByRole("listitem").map(node => node.textContent);
/** The paragraph that reads exactly this, however its words are marked up. */
const line = (text: string) => screen.getByText((_, node) => node?.tagName === "P" && node.textContent === text);
const model = "How this replay fills, pays and liquidates";
const status = () => screen.getAllByRole("status").map(node => node.textContent);
const client = () => ({ create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() });

it("replays the saved short and shows its collateral, maintenance, liquidation price and two funding receipts", async () => {
  const http = vi.fn().mockResolvedValue(reply("short"));
  vi.stubGlobal("fetch", http);
  const strategies = client();
  render(<Editor client={strategies} initial={{ revision_id: revision, state: "validated", bytes: JSON.stringify(plan) }} />);
  submit();
  expect(await screen.findByText("1 simulated fill · No liquidation")).toBeTruthy();
  expect(http).toHaveBeenCalledWith("/api/v1/strategies/drafts/" + revision + "/margin-replay", expect.objectContaining({
    method: "POST", body: JSON.stringify(answers.short.recording),
    headers: expect.objectContaining({ "X-Krellbot-CSRF": "csrf", "Content-Type": "application/json" }),
  }));
  expect(screen.getByText("Linear perpetual · Short · 4× leverage")).toBeTruthy();
  expect(screen.getByText("Short 20.000 open at 100 · Stop 150 · Liquidation price 119.238095238096")).toBeTruthy();
  expect(screen.getByText("Starting cash 1000 USDT · Cash 500.000 USDT · Collateral 504.000000 USDT · " +
    "Maintenance 100.00000 USDT · Equity 1004.000000 USDT")).toBeTruthy();
  expect(screen.getByText("No liquidation")).toBeTruthy();
  expect(screen.getByText("Net funding received 4.000000 USDT")).toBeTruthy();
  expect(items()).toEqual(expect.arrayContaining([
    "Bar 3 · Funding rate 0.001 on mark 100 · Received 2.000000 USDT",
    "Bar 4 · Funding rate 0.001 on mark 100 · Received 2.000000 USDT",
    "Bar 1 · Warm-up · Cash 1000 · Equity 1000",
    "Bar 2 · Entry signal · Opened · Collateral 500.000 · Maintenance 100.00000 · Liquidation price 119.04761904762 · " +
      "Cash 500.000 · Equity 1000.000",
    "Bar 4 · Entry signal · Held · Collateral 504.000000 · Maintenance 100.00000 · Liquidation price 119.238095238096 · " +
      "Cash 500.000 · Equity 1004.000000",
    "Bar 2 · sell 20.000 at 100 · entry · Fee 0.000 · Margin posted 500 · Cash 500.000",
  ]));
  expect(screen.getByText(answers.short.body.result.sha256.recording)).toBeTruthy();
  expect(strategies.arm).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText(/Raw JSON/i), { target: { value: "{}" } });
  expect(screen.queryByText(/simulated fill/i)).toBeNull();
  expect(screen.queryByRole("button", { name: "Replay margin plan" })).toBeNull();
});

it("says plainly when a mark gap liquidates the short and leaves a loss its collateral could not cover", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("gap")));
  panel("gap");
  submit("gap");
  expect(await screen.findByText("2 simulated fills · Liquidated once · Uncovered loss 95.400000 USDT")).toBeTruthy();
  // Both read in words, in bold, right after the position: never by colour alone.
  const position = screen.getByText("No open position");
  const liquidation = line("Liquidated once: the mark reached the liquidation price.");
  const uncovered = line("Uncovered loss 95.400000 USDT: the loss beyond the isolated collateral. It is never taken from cash.");
  expect([position.nextElementSibling, liquidation.nextElementSibling]).toEqual([liquidation, uncovered]);
  expect([liquidation, uncovered].map(node => node.querySelector("strong")?.textContent))
    .toEqual(["Liquidated once", "Uncovered loss 95.400000 USDT"]);
  expect(items()).toEqual(expect.arrayContaining([
    "Bar 4 · Funding rate 0.001 on mark 130 · Received 2.600000 USDT",
    "Bar 4 · Entry signal · Liquidated · Cash 500.000 · Equity 500.000",
    "Bar 4 · buy 20.000 at 130 · liquidation · Fee 0 · Returned 0 · Uncovered loss 95.400000 · Cash 500.000",
  ]));
});

it("a borrowed short pays interest on the mark and its stop closes it", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("borrow")));
  panel("borrow");
  submit("borrow");
  expect(await screen.findByText("2 simulated fills · No liquidation")).toBeTruthy();
  expect(screen.getByText("Spot margin short · Short · 4× leverage")).toBeTruthy();
  expect(screen.getByText("Interest payments 1–2 of 2")).toBeTruthy();
  expect(screen.getByText("No liquidation")).toBeTruthy();
  expect(screen.getByText("Borrow interest paid 4.000000 USDT")).toBeTruthy();
  expect(items()).toEqual(expect.arrayContaining([
    "Bar 3 · Interest rate 0.001 on mark 100 · Paid 2.000000 USDT",
    "Bar 4 · Entry signal · Stopped · Cash 896.000000 · Equity 896.000000",
    "Bar 4 · buy 20.000 at 105 · stop · Fee 0.000 · Returned 396.000000 · Cash 896.000000",
  ]));
});

it("names a frozen bar and an entry its opening mark would put at maintenance", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("refused")));
  panel("refused");
  submit("refused");
  expect(await screen.findByText("1 simulated fill · No liquidation")).toBeTruthy();
  expect(screen.getByText(/No funding fell due while a position was open/)).toBeTruthy();
  expect(items()).toEqual(expect.arrayContaining([
    "Bar 2 · Entry signal · Frozen: the entry was refused · Cash 1000 · Equity 1000",
    "Bar 3 · Entry signal · Refused: the opening mark would put it at or below maintenance · Cash 1000 · Equity 1000",
  ]));
});

it("shows the outcome first and keeps the model's words in a closed section near the end", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("gap")));
  panel("gap");
  submit("gap");
  await screen.findByText("2 simulated fills · Liquidated once · Uncovered loss 95.400000 USDT");
  const parts = Array.from(screen.getByRole("region", { name: "Margin results" }).children);
  expect(parts.slice(0, 8).map(node => node.textContent)).toEqual([
    "Simulated result",
    "Simulated on this recording. Not market performance and not a forecast.",
    "Terms, marks and rates as entered · Isolated collateral · Available size unknown",
    "Position at the last close",
    "Linear perpetual · Short · 4× leverage",
    "No open position",
    "Liquidated once: the mark reached the liquidation price.",
    "Uncovered loss 95.400000 USDT: the loss beyond the isolated collateral. It is never taken from cash.",
  ]);
  const words = answers.gap.body.result.model.assumptions;
  expect(parts.slice(-3).map(node => node.tagName + " " + (node.querySelector("summary")?.textContent ?? node.textContent)))
    .toEqual(["DETAILS " + model, "DETAILS SHA-256 digests", "BUTTON Download margin result"]);
  const rules = parts.at(-3) as HTMLDetailsElement;
  expect(rules.open).toBe(false);
  expect(rules.textContent).toBe(model + words);
  expect(parts.filter(node => node !== rules && node.textContent?.includes(words.slice(0, 40)))).toEqual([]);
});

it("says the terms are as entered, the collateral is isolated, size is unknown and the result is no forecast", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("short")));
  panel();
  const region = screen.getByRole("region", { name: "Margin replay" });
  expect(region.textContent).toContain("The replay uses the contract terms, marks and funding or borrow rates exactly " +
    "as you entered them. It cannot check where they came from. The position’s collateral is isolated: it never draws " +
    "on the rest of the cash.");
  submit();
  await screen.findByText("1 simulated fill · No liquidation");
  expect(screen.getByText("Simulated on this recording. Not market performance and not a forecast.")).toBeTruthy();
  expect(screen.getByText("Terms, marks and rates as entered · Isolated collateral · Available size unknown")).toBeTruthy();
  expect(region.textContent).not.toMatch(/undefined|NaN|null/);
});

it.each<[string, (body: Row) => void, boolean?]>([
  ["another plan's digest", body => { body.result.sha256.pack = "f".repeat(64); }],
  ["another revision", body => { body.revision_id = "f".repeat(64); }],
  ["another recording's digest", body => { body.result.sha256.recording = answers.gap.body.result.sha256.recording; }],
  ["another model", body => { body.result.model.id = "next_open"; }],
  ["another model version", body => { body.result.model.version = 2; }],
  ["a known size", body => { body.result.model.size = "full"; }],
  ["other model words", body => { body.result.model.assumptions = "Fills from the live book."; }],
  ["another timeframe", body => { body.result.model.timeframe = "4h"; }],
  ["a field the engine never sends", body => { body.result.note = "Fills from the live book."; }],
  ["no carry list", body => { delete body.result.carry; }],
  ["a side the saved plan does not hold", body => { body.result.side = "long"; }],
  ["leverage the saved plan does not hold", body => { body.result.leverage = 5; }],
  ["a product the saved plan does not hold", body => { body.result.product = "spot_margin_short"; }],
  ["an amount given as a number", body => { body.result.cash = 500; }],
  ["an amount rounded for show", body => { body.result.equity = "1004"; }, false],
  ["a fill changed after sealing", body => { body.result.fills[0].price = "99"; }, false],
  ["a carry payment changed after sealing", body => { body.result.carry[0].collateral_change = "20.000000"; }, false],
  ["bars out of order", body => { body.result.decisions.reverse(); }],
  ["a signal the engine never names", body => { body.result.decisions[0].signal = "long"; }],
  ["an outcome the engine never names", body => { body.result.decisions[1].reason = "rebalance"; }],
  ["a fill reason the engine never names", body => { body.result.fills[0].reason = "limit"; }],
  ["a first fill beyond the fills", body => { body.result.decisions[0].first_fill = body.result.fills.length + 1; }],
  ["a signed amount that is never signed", body => { body.result.fills[0].qty = "-" + body.result.fills[0].qty; }],
  ["an open position with no stop", body => { body.result.stop = null; }],
  ["an open position with no entry price", body => { body.result.entry_price = null; }],
  ["a long quantity for the saved short", body => { body.result.signed_quantity = "20.000"; }],
  ["a stop on a flat bar", body => { body.result.decisions[0].stop = "150"; }],
  ["an entry on the wrong side", body => { body.result.fills[0].side = "buy"; }],
  ["a liquidation no fill shows", body => { body.result.liquidations = 1; }],
  ["an empty quote currency", body => { body.result.quote = ""; }],
  ["no ordered decision digest", body => { delete body.result.sha256.decisions; }, false],
])("refuses an answer with %s and shows nothing", async (_, change, reseal = true) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("short", change, reseal)));
  panel();
  submit();
  expect((await screen.findByRole("alert")).textContent).toBe(unverified);
  expect(status()).toEqual([""]);
  expect(screen.queryByRole("heading", { name: "Simulated result" })).toBeNull();
});

it("refuses a consistent answer for a side the saved plan does not hold", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("short")));
  const saved = structuredClone(plan) as Row;
  saved.execution.margin.side = "long";
  panel("short", saved);
  submit();
  expect((await screen.findByRole("alert")).textContent).toBe(unverified);
  expect(screen.queryByText(/simulated fill/i)).toBeNull();
});

it("verifies a pasted recording that starts with a byte order mark, as the route reads it", async () => {
  const http = vi.fn().mockResolvedValue(reply("short"));
  vi.stubGlobal("fetch", http);
  panel();
  const pasted = "\uFEFF" + JSON.stringify(answers.short.recording);
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: pasted } });
  fireEvent.click(screen.getByRole("button", { name: "Replay margin plan" }));
  expect(await screen.findByText("1 simulated fill · No liquidation")).toBeTruthy();
  expect(http.mock.calls[0][1].body).toBe(pasted);
});

it("downloads the verified result as margin-replay.json, exactly as the route sent it", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("gap")));
  const made = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:margin-replay-test");
  const revoked = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
  const saved: string[] = [];
  const clicked = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(this.download + " " + this.href);
  });
  try {
    panel("gap");
    submit("gap");
    await screen.findByText("2 simulated fills · Liquidated once · Uncovered loss 95.400000 USDT");
    fireEvent.click(screen.getByRole("button", { name: "Download margin result" }));
    expect(saved).toEqual(["margin-replay.json blob:margin-replay-test"]);
    const blob = made.mock.calls[0][0] as Blob;
    expect(blob.type).toBe("application/json");
    expect(JSON.parse(await blob.text())).toEqual(answers.gap.body.result);
  } finally {
    made.mockRestore();
    revoked.mockRestore();
    clicked.mockRestore();
  }
});

it("refuses an answer for a recording other than the one sent", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("short")));
  panel();
  submit("gap");
  expect((await screen.findByRole("alert")).textContent).toBe(unverified);
  expect(screen.queryByText(/simulated fill/i)).toBeNull();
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
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply("short")));
  panel();
  submit();
  await waitFor(() => expect(digest).toHaveBeenCalled());
  expect(status()).toEqual(["Replaying the recording…"]);
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: "{}" } });
  release();
  await new Promise(resolve => setTimeout(resolve, 10));
  expect(screen.queryByText(/simulated fill/i)).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(status()).toEqual([""]);
  expect(screen.getByRole("button", { name: "Replay margin plan" }).getAttribute("aria-disabled")).toBe("false");
});

it("a shown result clears when the recording changes, and a busy replay sends once", async () => {
  let finish!: (response: Response) => void;
  const http = vi.fn().mockImplementation(() => new Promise<Response>(resolve => { finish = resolve; }));
  vi.stubGlobal("fetch", http);
  panel();
  submit();
  const button = screen.getByRole("button", { name: "Replay margin plan" });
  expect(status()).toEqual(["Replaying the recording…"]);
  expect(button.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(button);
  expect(http).toHaveBeenCalledTimes(1);
  finish(reply("short"));
  expect(await screen.findByText("1 simulated fill · No liquidation")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Recording JSON"), { target: { value: JSON.stringify(answers.gap.recording) } });
  expect(screen.queryByText(/simulated fill/i)).toBeNull();
  expect(screen.queryByRole("heading", { name: "Simulated result" })).toBeNull();
});

it("says the replay is unavailable when the workstation cannot be reached", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  panel();
  submit();
  expect((await screen.findByRole("alert")).textContent).toBe("Replay unavailable. Check the local connection.");
  expect(screen.getByRole("button", { name: "Replay margin plan" }).getAttribute("aria-disabled")).toBe("false");
});

it("a read-only or signed-out Tailscale session is told what to do about the margin plan", async () => {
  const cases: Array<[number, unknown, string]> = [
    [403, { code: "remote_read_only", ok: false, effect: "refused", message: "Read-only.", detail: "Read-only." },
      "This Tailscale session is read-only, so it can't run this replay. Replay the margin plan from a local session on this computer."],
    [401, { detail: "session required" },
      "This page's session has ended. Reload the page and log in again, then replay the margin plan again."],
    [403, { detail: "csrf required" }, "This page's session has ended. Reload the page, then replay the margin plan again."],
    [409, { error: { code: "margin_not_validated", message: "Save and validate this exact margin plan revision first." } },
      "Save and validate this exact margin plan revision first."],
  ];
  for (const [code, body, message] of cases) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(body, { status: code })));
    const view = panel();
    submit();
    expect((await screen.findByRole("alert")).textContent).toBe(message);
    view.unmount();
  }
});

it("a validated margin plan's only primary action is its replay, and Run cannot open it", () => {
  const view = render(<Editor client={client()} onOpenResearch={vi.fn()}
    initial={{ revision_id: revision, state: "validated", bytes: JSON.stringify(plan) }} />);
  const primary = Array.from(view.container.querySelectorAll(".kbot-strategy-editor__action--primary"));
  expect(primary.map(node => node.textContent)).toEqual(["Replay margin plan"]);
  expect((screen.getByTestId("editor-open-in-run") as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByRole("button", { name: "Backtest in Research" })).toBeNull();
  expect(screen.getByText(/^Isolated margin plan 1\.1\./).textContent).toBe("Isolated margin plan 1.1. Replay this saved " +
    "position on recorded trades, marks and funding or borrow rates. It cannot open in Run or be backtested.");
  view.unmount();
  render(<Editor client={client()} initial={{ revision_id: revision, state: "draft", bytes: JSON.stringify(plan) }} />);
  expect(screen.queryByRole("region", { name: "Margin replay" })).toBeNull();
  expect(screen.getByText(/^Isolated margin plan 1\.1\./).textContent).toBe("Isolated margin plan 1.1. Validate it to " +
    "replay it on recorded trades, marks and funding or borrow rates. Run cannot open it and Research cannot backtest it.");
  expect(screen.queryByText(/Spot plan 1\.1/)).toBeNull();
});
