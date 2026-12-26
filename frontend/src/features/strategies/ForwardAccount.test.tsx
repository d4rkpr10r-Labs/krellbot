import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForwardAccount } from "./ForwardAccount";
import examples from "./forwardPaperExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

// Real answers of the route for one account of each kind, from start to close (tests/test_forward_paper_screen_examples_match_the_route.py).
type Kind = "grid" | "basket" | "margin";
type Row = { revision_id: string; receipt: string; status: string; result: any; [key: string]: any };
const answers = examples as unknown as Record<Kind | "depth", {
  plan: Record<string, unknown>; answers: Record<string, Row>; refused?: Record<string, { status: number; answer: unknown }>;
}>;
const row = (kind: Kind | "depth", name: string): Row => structuredClone(answers[kind].answers[name]);
// The route's whole answer to a next bar it refused.
const refusal = (kind: Kind, name: string) => reply(answers[kind].refused![name].answer, answers[kind].refused![name].status);
// Each account's answers in the order the route gave them.
const order: Record<Kind, string[]> = {
  grid: ["start", "bought", "closing", "closed"],
  basket: ["start", "bought", "frozen", "closing", "closed"],
  margin: ["start", "opened", "held", "closing", "closed"],
};
const revision = (kind: Kind) => answers[kind].answers.start.revision_id;
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const refused = (code: string, status = 409) => reply({ error: { code, message: "The route's own words." } }, status);

function panel(kind: Kind) {
  return render(<ForwardAccount revision={revision(kind)} kind={kind} plan={answers[kind].plan} />);
}
const status = () => screen.getByRole("status").textContent ?? "";
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const sent = (http: ReturnType<typeof vi.fn>, call: number) => JSON.parse(http.mock.calls[call][1].body);
function bars(text: string) {
  fireEvent.change(screen.getByLabelText(/^(Starting bars|Next bar) JSON$/), { target: { value: text } });
}

it("reads nothing until asked, and a read that finds no account offers the start in plain words", async () => {
  const http = vi.fn().mockResolvedValue(refused("forward_account_not_found", 404));
  vi.stubGlobal("fetch", http);
  panel("grid");
  expect(http).not.toHaveBeenCalled();
  expect(screen.getByText(/Nothing advances by itself, and no order leaves this computer\./)).toBeTruthy();
  expect(screen.queryByLabelText("Starting bars JSON")).toBeNull();
  press("Read account");
  await waitFor(() => expect(status()).toBe("This revision has no forward paper account yet."));
  expect(http).toHaveBeenCalledWith("/api/v1/strategies/drafts/" + revision("grid") + "/forward-paper", expect.objectContaining({
    method: "POST", body: '{"action":"read"}', headers: expect.objectContaining({ "X-Krellbot-CSRF": "csrf" }),
  }));
  expect(screen.getByText("What to send to start")).toBeTruthy();
  expect(screen.getByLabelText("Starting bars file")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Start account" }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByRole("alert")).toBeNull();
});

it.each<Kind>(["grid", "basket", "margin"])(
  "starts a %s account, adds a bar and closes it, each step carrying the receipt last read",
  async (kind) => {
    const names = order[kind];
    const steps = names.map(name => row(kind, name));
    const http = vi.fn().mockResolvedValueOnce(refused("forward_account_not_found", 404));
    for (const step of steps) http.mockResolvedValueOnce(reply(step));
    vi.stubGlobal("fetch", http);
    panel(kind);
    press("Read account");
    await screen.findByText("What to send to start");
    bars('{"frames":[]}');
    press("Start account");
    await waitFor(() => expect(status()).toMatch(/^Account started · Active · /));
    // The bars go as typed, inside the command.
    expect(http.mock.calls[1][1].body).toBe('{"action":"start","observation":{"frames":[]}}');
    expect(screen.getByRole("heading", { name: "Account result" })).toBeTruthy();
    expect(screen.getByText(/Not market performance/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Download/ })).toBeNull();
    let call = 2;
    for (const [i, name] of names.entries()) {
      if (i === 0) continue;
      const before = steps[i - 1].receipt;
      if (name === "closing") {
        fireEvent.change(screen.getByLabelText(/^Type CLOSE to /), { target: { value: "close" } });
        expect((screen.getByRole("button", { name: "Request close" }) as HTMLButtonElement).disabled).toBe(true);
        fireEvent.change(screen.getByLabelText(/^Type CLOSE to /), { target: { value: "CLOSE" } });
        press("Request close");
        await waitFor(() => expect(status()).toMatch(/^Close requested · Closing · /));
        expect(sent(http, call)).toEqual({ action: "close", receipt: before });
        expect(screen.queryByLabelText(/^Type CLOSE to /)).toBeNull();
        expect(screen.getByText(/Keep sending bars until this reads closed/)).toBeTruthy();
        // A grid level waiting on the close says so, never that the pack's exit is pending.
        if (kind === "grid") expect(screen.getByText(/^Sells to close the account · Stop /)).toBeTruthy();
      } else {
        bars('{"frames":[{"ts_ms":1}]}');
        press("Add next bar");
        await waitFor(() => expect(status()).toMatch(/^Bar added · /));
        expect(sent(http, call)).toEqual({ action: "advance", receipt: before, observation: { frames: [{ ts_ms: 1 }] } });
      }
      call++;
    }
    // Closed: the close sold at the next open, and nothing more is offered but a read.
    expect(status()).toMatch(/^Bar added · Closed · /);
    expect(screen.getByText(/This account takes no more bars/)).toBeTruthy();
    expect(screen.getAllByText(/ · account close · /).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Add next bar" })).toBeNull();
    expect(screen.queryByLabelText(/^Type CLOSE to /)).toBeNull();
    expect(http).toHaveBeenCalledTimes(call);
  },
);

it("reads an account back after a restart with when to send its next bar", async () => {
  const bought = row("grid", "bought");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(bought)));
  panel("grid");
  press("Read account");
  await waitFor(() => expect(status()).toMatch(/^Active · 4 bars · 1 simulated fill · Remaining cash 360/));
  const opens = bought.next_close_ms - 3_600_000;
  expect(screen.getByText(new RegExp("Next bar: opens .*\\(ts_ms " + opens + "\\)\\. Send it after it closes at "))).toBeTruthy();
  expect(screen.getByText("What to send for each bar")).toBeTruthy();
  expect(screen.getByLabelText("Next bar JSON")).toBeTruthy();
  // Focus left on the read button moves to the result.
  expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Account result" }));
});

it("sends one step for a double press", async () => {
  let finish!: (response: Response) => void;
  const http = vi.fn().mockResolvedValueOnce(reply(row("grid", "start")))
    .mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve; }));
  vi.stubGlobal("fetch", http);
  panel("grid");
  press("Read account");
  await screen.findByText("What to send for each bar");
  bars("{}");
  press("Add next bar");
  press("Add next bar");
  press("Read account");
  expect(http).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("button", { name: "Add next bar" }).getAttribute("aria-disabled")).toBe("true");
  await act(async () => finish(reply(row("grid", "bought"))));
  await waitFor(() => expect(status()).toMatch(/^Bar added/));
  expect(http).toHaveBeenCalledTimes(2);
});

it.each<[string, () => Promise<Response>]>([
  ["a lost connection", () => Promise.reject(new TypeError("Failed to fetch"))],
  ["an answer this page cannot check", async () => reply({ ...row("grid", "bought"), receipt: "not a receipt" })],
  ["a fill changed after sealing", async () => {
    const body = row("grid", "bought");
    body.result.fills[0].price = "9";
    return reply(body);
  }],
  ["another revision's account", async () => reply({ ...row("grid", "bought"), revision_id: "f".repeat(64) })],
  ["a code the page does not know", async () => refused("teapot", 418)],
])("after %s the page says it can't tell, offers only a read and sends nothing again", async (_, answer) => {
  const http = vi.fn().mockResolvedValueOnce(reply(row("grid", "start"))).mockImplementationOnce(answer)
    .mockResolvedValueOnce(reply(row("grid", "bought")));
  vi.stubGlobal("fetch", http);
  panel("grid");
  press("Read account");
  await screen.findByText("What to send for each bar");
  bars("{}");
  press("Add next bar");
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe("No confirmed answer arrived, so this page can't tell whether the bar was added. Read the " +
    "account to see where it stands before you try again.");
  expect(screen.queryByRole("button", { name: "Add next bar" })).toBeNull();
  expect(screen.queryByRole("heading", { name: "Account result" })).toBeNull();
  expect(document.activeElement).toBe(alert);
  expect(http).toHaveBeenCalledTimes(2);
  press("Read account");
  await waitFor(() => expect(status()).toMatch(/^Active · 4 bars/));
  expect(sent(http, 2)).toEqual({ action: "read" });
});

it("waits up to two minutes for a long account, then offers only a read", async () => {
  const http = vi.fn().mockResolvedValueOnce(reply(row("grid", "start")))
    .mockImplementationOnce((_: string, init: RequestInit) => new Promise((_resolve, reject) => {
      init.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    }));
  vi.stubGlobal("fetch", http);
  panel("grid");
  press("Read account");
  await screen.findByText("What to send for each bar");
  bars("{}");
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  press("Add next bar");
  expect(status()).toBe("Adding the bar… A long account can take up to a minute.");
  await act(async () => { vi.advanceTimersByTime(119_000); });
  expect(screen.queryByRole("alert")).toBeNull();
  await act(async () => { vi.advanceTimersByTime(1_000); });
  expect(screen.getByRole("alert").textContent).toMatch(/can't tell whether the bar was added/);
});

it.each<[string, "advance" | "close", RegExp]>([
  ["forward_receipt_stale", "advance", /changed since you last read it, perhaps in another window/],
  ["forward_receipt_stale", "close", /changed since you last read it, perhaps in another window/],
  ["forward_close_requested", "close", /already requested/],
  ["forward_account_closed", "advance", /This account is closed/],
  ["forward_account_not_found", "advance", /no longer exists/],
  ["forward_account_not_found", "close", /no longer exists/],
  // Every later step would get these too: this version can't replay the account, or its file fails its checks.
  ["forward_replay_changed", "advance", /can't carry on in this version: retire it by hand/],
  ["forward_replay_changed", "close", /can't carry on in this version: retire it by hand/],
  ["forward_account_unreadable", "advance", /never repaired for you/],
  ["forward_account_unreadable", "close", /never repaired for you/],
])("after %s on %s the old account and every step are hidden until a read", async (code, action, words) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("grid", "bought"))).mockResolvedValueOnce(refused(code)));
  panel("grid");
  press("Read account");
  await screen.findByText("What to send for each bar");
  if (action === "close") {
    fireEvent.change(screen.getByLabelText(/^Type CLOSE to /), { target: { value: "CLOSE" } });
    press("Request close");
  } else {
    bars("{}");
    press("Add next bar");
  }
  expect((await screen.findByRole("alert")).textContent).toMatch(words);
  expect(screen.queryByRole("heading", { name: "Account result" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Add next bar" })).toBeNull();
  expect(screen.queryByLabelText(/^Type CLOSE to /)).toBeNull();
  expect(screen.getByRole("button", { name: "Read account" })).toBeTruthy();
});

it.each([
  ["forward_entries_frozen", "start", /An account that is already running can still take bars, reduce what it holds and close during a freeze\./],
  ["forward_account_exists", "start", /already has an account, perhaps started in another window/],
  ["invalid_forward_observation", "start", /nothing started\. Send 2 to 2,048 bars in a row/],
  ["forward_plan_refused", "start", /This basket can't run/],
  ["basket_not_validated", "start", /validate this exact basket revision/],
  ["invalid_forward_observation", "advance", /refused this bar, so nothing changed/],
  ["forward_history_full", "advance", /past its size limits/],
  ["forward_replay_changed", "advance", /replays the account's earlier bars differently/],
  ["forward_busy", "advance", /on Windows the account's file was open elsewhere or read-only, so nothing changed\. Wait a second and try again; a read-only file keeps refusing until you clear its read-only attribute\./],
  ["forward_account_unreadable", "advance", /never repaired for you/],
  ["recording_too_large", "advance", /at most 1 MiB/],
])("refuses with %s on %s in plain words", async (code, action, words) => {
  const http = vi.fn().mockResolvedValueOnce(action === "start" ? refused("forward_account_not_found", 404) : reply(row("grid", "bought")))
    .mockResolvedValueOnce(refused(code));
  vi.stubGlobal("fetch", http);
  panel("grid");
  press("Read account");
  await screen.findByLabelText(/^(Starting bars|Next bar) JSON$/);
  bars("{}");
  press(action === "start" ? "Start account" : "Add next bar");
  expect((await screen.findByRole("alert")).textContent).toMatch(words);
  expect(screen.getByRole("alert").textContent).not.toMatch(/route's own words/);
});

it("keeps a frozen account's close, and reads a frozen bar and the close of a basket in plain words", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("basket", "frozen"))).mockResolvedValueOnce(reply(row("basket", "closed"))));
  panel("basket");
  press("Read account");
  await screen.findByText(/^The last bar could not buy\. Its sales and stops still counted\. /);
  expect(screen.getByText(/^Bar 4 · Entry signal · This bar could not buy/)).toBeTruthy();
  expect(screen.getByLabelText("Type CLOSE to stop buying and sell every holding")).toBeTruthy();
  press("Read account");
  await waitFor(() => expect(status()).toMatch(/^Closed · /));
  expect(screen.getByText(/^Bar 5 · .* · Account close · Drift /)).toBeTruthy();
  expect(screen.getAllByText(/^Bar 5 · (BTC|ETH) · sell .* · account close · /)).toHaveLength(2);
});

it("shows a liquidated margin account's uncovered loss and keeps it open", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(row("margin", "liquidated"))));
  panel("margin");
  press("Read account");
  await waitFor(() => expect(status()).toMatch(/^Active · 6 bars · 2 simulated fills · .*Uncovered loss 95\.400000 USDT/));
  expect(screen.getByText(/^Uncovered loss 95\.400000 USDT/)).toBeTruthy();
  // Liquidated, it holds no position, so the close names none.
  expect(screen.getByLabelText("Type CLOSE to stop new positions and close any open one")).toBeTruthy();
  expect(screen.getByText(/How this account fills, pays and liquidates/)).toBeTruthy();
});

it("changes nothing when an answer arrives after the person moved to another revision", async () => {
  let finish!: (response: Response) => void;
  const http = vi.fn().mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve; }));
  vi.stubGlobal("fetch", http);
  const view = panel("grid");
  press("Read account");
  const signal = http.mock.calls[0][1].signal as AbortSignal;
  view.rerender(<ForwardAccount key="other" revision={revision("basket")} kind="basket" plan={answers.basket.plan} />);
  expect(signal.aborted).toBe(true);
  await act(async () => finish(reply(row("grid", "bought"))));
  expect(screen.queryByRole("heading", { name: "Account result" })).toBeNull();
  expect(status()).toBe("");
});

it.each<[number, unknown, RegExp]>([
  [401, { detail: "Session expired" }, /Reload the page and log in again/],
  [403, { detail: "CSRF check failed" }, /This page's session has ended/],
  [403, { code: "remote_read_only", detail: "read-only" }, /Tailscale session is read-only/],
])("says plainly that a %s session refusal changed nothing", async (code, body, words) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(body, code)));
  panel("margin");
  press("Read account");
  expect((await screen.findByRole("alert")).textContent).toMatch(words);
});

it("refuses bars that aren't one JSON object, or that would pass 1 MiB, before sending anything", async () => {
  const http = vi.fn().mockResolvedValueOnce(refused("forward_account_not_found", 404));
  vi.stubGlobal("fetch", http);
  panel("basket");
  press("Read account");
  await screen.findByLabelText("Starting bars JSON");
  bars("[1]");
  press("Start account");
  expect(screen.getByRole("alert").textContent).toBe("Enter one JSON object.");
  bars('{"series":"' + "x".repeat(1024 * 1024) + '"}');
  press("Start account");
  expect(screen.getByRole("alert").textContent).toMatch(/at most 1 MiB/);
  expect(http).toHaveBeenCalledTimes(1);
  const what = within(screen.getByText("What to send to start").closest("details") as HTMLElement);
  expect(what.getByText(/series, with every market's bars at the same times/)).toBeTruthy();
});

it("shows the account's state once, while the live region still says what happened", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("grid", "start")))
    .mockResolvedValueOnce(reply(row("grid", "bought"))).mockResolvedValueOnce(refused("forward_busy")));
  panel("grid");
  const region = screen.getByRole("region", { name: "Forward paper account" });
  const times = (text: string) => (region.textContent ?? "").split(text).length - 1;
  press("Read account");
  await screen.findByText("What to send for each bar");
  bars("{}");
  press("Add next bar");
  await waitFor(() => expect(status()).toMatch(/^Bar added · Active · 4 bars · 1 simulated fill · Remaining cash 360/));
  expect(times("4 bars · 1 simulated fill")).toBe(1);
  // A refusal that keeps the account clears the live region, so the account's own line shows it instead.
  bars("{}");
  press("Add next bar");
  await screen.findByRole("alert");
  expect(status()).toBe("");
  expect(times("Active · 4 bars · 1 simulated fill")).toBe(1);
});

it.each<[Kind, string, string]>([
  ["grid", "bought", "How this account fills"],
  ["basket", "bought", "How this account fills and rebalances"],
  ["margin", "opened", "How this account fills, pays and liquidates"],
])("keeps a %s account's fill rules in a closed section below its result", async (kind, name, title) => {
  const answer = row(kind, name);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(answer)));
  panel(kind);
  press("Read account");
  const rules = (await screen.findByText(answer.result.model.assumptions)).closest("details") as HTMLDetailsElement;
  expect(rules.open).toBe(false);
  expect(within(rules).getByText(title).tagName).toBe("SUMMARY");
  // Below every bar and fill, just above the digests.
  const last = screen.getAllByRole("listitem").at(-1)!;
  expect(last.compareDocumentPosition(rules) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(rules.nextElementSibling?.querySelector("summary")?.textContent).toBe("SHA-256 digests");
});

it("says a closed basket sold everything, never which drift band it is in", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(row("basket", "closed"))));
  panel("basket");
  press("Read account");
  await waitFor(() => expect(status()).toBe("Closed · 6 bars · 5 simulated fills · Everything sold · Cash 1490.03189785920 USD"));
  expect(screen.getByText("Everything sold.")).toBeTruthy();
  expect(screen.getByRole("region", { name: "Forward paper account" }).textContent).not.toMatch(/drift band/);
});

const HISTORY_FULL = "This bar would take the account past its size limits, so nothing changed. Until it takes a bar, " +
  "nothing it holds can sell and its holdings go stale: retire it by hand, as the forward paper guide says, then " +
  "release any freeze in Operations.";

it.each(["bought", "closing"])(
  "after a bar past the size limits, a %s account says how to retire it and still takes a smaller bar",
  async (name) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("grid", name))).mockResolvedValueOnce(refused("forward_history_full")));
    panel("grid");
    press("Read account");
    await screen.findByText("What to send for each bar");
    bars("{}");
    press("Add next bar");
    expect((await screen.findByRole("alert")).textContent).toBe(HISTORY_FULL);
    // Nothing changed, and a bar with fewer book rows may still fit, so the account and its next step stay.
    expect(screen.getByRole("heading", { name: "Account result" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add next bar" })).toBeTruthy();
    expect(screen.queryByText(/takes no more bars/)).toBeNull();
  },
);

it("after a build that replays the account differently, says to retire it, never to go back a version", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("grid", "bought"))).mockResolvedValueOnce(refused("forward_replay_changed")));
  panel("grid");
  press("Read account");
  await screen.findByText("What to send for each bar");
  bars("{}");
  press("Add next bar");
  expect((await screen.findByRole("alert")).textContent).toBe("This version of Krellbot replays the account's earlier bars " +
    "differently, so nothing changed. The account can't carry on in this version: retire it by hand, as the forward " +
    "paper guide says.");
});

it("says up front that a paper loss limit's default price age freezes every entry for most of each hour, and the cure", () => {
  panel("grid");
  expect(screen.getByText("With a paper loss limit in its currency and the default price age, an account that holds " +
    "anything goes stale 5 minutes after each bar closes, so for most of every hour on hourly bars. The next loss check " +
    "then freezes every new entry in this home until you send the next bar and release the freeze. A longer price age " +
    "avoids this, as the forward paper guide says.")).toBeTruthy();
});

it.each<[Kind, string, string]>([
  ["basket", "frozen", "buy"],
  ["margin", "start", "open a position"],
])("after a %s start says starting bars never buy, and after a bar that could not buy says when a bar can't", async (kind, later, buy) => {
  const http = vi.fn().mockResolvedValueOnce(refused("forward_account_not_found", 404)).mockResolvedValueOnce(reply(row(kind, "start")))
    .mockResolvedValueOnce(reply(row(kind, later)));
  vi.stubGlobal("fetch", http);
  panel(kind);
  press("Read account");
  await screen.findByText("What to send to start");
  bars("{}");
  press("Start account");
  await waitFor(() => expect(status()).toMatch(/^Account started · /));
  expect(screen.getByText("Starting bars never " + buy + ", and the bar open at the start usually can't either.")).toBeTruthy();
  expect(screen.queryByText(/^The last bar could not/)).toBeNull();
  // Read back, the account no longer says it just started, so it says when any bar can't.
  press("Read account");
  await waitFor(() => expect(status()).toMatch(/^Active · /));
  expect(screen.getByText(new RegExp("^The last bar could not " + buy + "\\. .* Starting bars never can, the bar open at the " +
    "start usually can't, and no bar can when sent late, during a freeze or past a paper loss limit\\.$"))).toBeTruthy();
  expect(screen.queryByText(/^Starting bars never/)).toBeNull();
});

it("forgets a typed CLOSE with the account a refusal hides, so the close waits for the word again", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("grid", "bought"))).mockResolvedValueOnce(refused("forward_receipt_stale"))
    .mockResolvedValueOnce(reply(row("grid", "bought"))));
  panel("grid");
  press("Read account");
  await screen.findByText("What to send for each bar");
  fireEvent.change(screen.getByLabelText(/^Type CLOSE to /), { target: { value: "CLOSE" } });
  bars("{}");
  press("Add next bar");
  await screen.findByRole("alert");
  press("Read account");
  await waitFor(() => expect(status()).toMatch(/^Active · 4 bars/));
  expect((screen.getByLabelText(/^Type CLOSE to /) as HTMLInputElement).value).toBe("");
  expect((screen.getByRole("button", { name: "Request close" }) as HTMLButtonElement).disabled).toBe(true);
});

it("says a late bar can't buy, and a flat margin account's close closes any open position", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("grid", "bought"))).mockResolvedValueOnce(reply(row("margin", "closing"))));
  panel("grid");
  press("Read account");
  const what = within((await screen.findByText("What to send for each bar")).closest("details") as HTMLElement);
  expect(what.getByText("Send each bar once it has closed. A bar sent after the next bar has closed can't buy.")).toBeTruthy();
  cleanup();
  panel("margin");
  press("Read account");
  await waitFor(() => expect(status()).toMatch(/^Closing · /));
  expect(screen.getByText(/^Any open position closes at the first bar that opens after the account began closing\. An account also closes itself near its limits on bars or fills\. Keep sending bars until this reads closed/)).toBeTruthy();
});

it("tells a margin account how to work out whether the next bar needs a carry rate", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(row("margin", "opened"))));
  panel("margin");
  press("Read account");
  const what = within((await screen.findByText("What to send for each bar")).closest("details") as HTMLElement);
  expect(what.getByText("A rate is due when the bar opens at first_rate_ms, or a whole number of rate_period_bars bars " +
    "after it, as the instrument in your starting bars set them. This page can't tell you: the account's answer doesn't " +
    "hold those terms.")).toBeTruthy();
});

it.each<[string, (body: Row) => void]>([
  ["a status the route never answers", body => { body.status = "paused"; }],
  ["no time for the next close", body => { body.next_close_ms = 0; }],
  ["a next close that is not a whole number", body => { body.next_close_ms = 1.5; }],
  ["a blocked flag that is not true or false", body => { body.blocked = "no"; }],
  ["a field the route never sends", body => { body.note = "extra"; }],
])("a read answer with %s hides the account read before and offers only a read", async (_, change) => {
  const bad = row("grid", "bought");
  change(bad);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("grid", "bought"))).mockResolvedValueOnce(reply(bad)));
  panel("grid");
  press("Read account");
  await screen.findByRole("heading", { name: "Account result" });
  press("Read account");
  expect((await screen.findByRole("alert")).textContent).toBe("This page could not check the account's answer, so it shows " +
    "nothing. Read the account again.");
  expect(screen.queryByRole("heading", { name: "Account result" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Add next bar" })).toBeNull();
  expect(screen.queryByLabelText(/^Type CLOSE to /)).toBeNull();
});

it("hides the account a refused read can no longer vouch for", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("grid", "bought")))
    .mockResolvedValueOnce(refused("forward_account_unreadable", 500)));
  panel("grid");
  press("Read account");
  await screen.findByRole("heading", { name: "Account result" });
  press("Read account");
  expect((await screen.findByRole("alert")).textContent).toMatch(/never repaired for you/);
  expect(screen.queryByRole("heading", { name: "Account result" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Add next bar" })).toBeNull();
});

it("hides the account after a read refused for a reason that names no fault of the account", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row("grid", "bought")))
    .mockResolvedValueOnce(refused("invalid_request", 400)));
  panel("grid");
  press("Read account");
  await screen.findByRole("heading", { name: "Account result" });
  press("Read account");
  expect((await screen.findByRole("alert")).textContent).toMatch(/could not read the request/);
  expect(screen.queryByRole("heading", { name: "Account result" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Add next bar" })).toBeNull();
});

it.each<Kind>(["grid", "basket", "margin"])(
  "words a closing %s account the same whether it was asked to close or closed itself near its limits",
  async (kind) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row(kind, "closing"))).mockResolvedValueOnce(reply(row(kind, "closed"))));
    panel(kind);
    const region = screen.getByRole("region", { name: "Forward paper account" });
    const asked = /your close|your request|close requested|close request|after the request/i;
    press("Read account");
    await waitFor(() => expect(status()).toMatch(/^Closing · /));
    expect(region.textContent).not.toMatch(asked);
    expect((region.textContent ?? "").split("An account also closes itself near its limits on ").length - 1).toBe(1);
    // Only a depth-limited grid records book rows.
    expect(region.textContent).toContain("near its limits on bars or fills.");
    press("Read account");
    await waitFor(() => expect(status()).toMatch(/^Closed · /));
    expect(region.textContent).not.toMatch(asked);
  },
);

it("says a depth-limited grid's close sells only into recorded bids and waits for more", async () => {
  // Closing, with three units still held and no bid yet to sell them into.
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(row("depth", "waiting"))));
  render(<ForwardAccount revision={answers.depth.answers.start.revision_id} kind="grid" plan={answers.depth.plan} />);
  press("Read account");
  await waitFor(() => expect(status()).toMatch(/^Closing · 5 bars · /));
  expect(screen.getByText(/^From the first bar that opens after the account began closing, every holding sells as far as recorded bids reach, and the rest waits for later bids\. /)).toBeTruthy();
  expect(screen.getByText(/^Sells into recorded bids to close the account · Stop 7\.0$/)).toBeTruthy();
  expect(screen.queryByText(/at the next open|every holding sells at/i)).toBeNull();
  expect(screen.getByText(/ An account also closes itself near its limits on bars, book rows or fills\. /)).toBeTruthy();
});

it("says a basket closed before it held anything held nothing, never that everything sold", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(row("basket", "nothing_held"))));
  panel("basket");
  press("Read account");
  await waitFor(() => expect(status()).toMatch(/^Closed · 3 bars · 0 simulated fills · Nothing was held · Cash /));
  expect(screen.getByText("Nothing was held.")).toBeTruthy();
  expect(screen.queryByText(/Everything sold/)).toBeNull();
});

const REFUSED = "The workstation refused this bar, so nothing changed. Send only the next bar shown above, once it has closed, ";
const DIGITS = (only: string) => " If that is what you sent, its amounts may need more digits than the account's exact " +
  "ledger holds: send it again after the next bar has closed, when it can only " + only + ". If it is still refused, " +
  "retire the account by hand, as the forward paper guide says.";

// The route's own refusals: a grid bar of another pair, a basket bar missing a market, a margin bar without its rate.
it.each<[Kind, string, string]>([
  ["grid", "another_pair", REFUSED + "for this plan's market and timeframe."],
  ["basket", "missing_market", REFUSED + "for this plan's timeframe, with that bar of every market in the plan and no " +
    "other market." + DIGITS("sell")],
  ["margin", "no_rate", REFUSED + "for this plan's market and timeframe, with its mark and any rate due at its open." +
    DIGITS("reduce the position")],
])("after the route refuses a %s bar (%s), names what it most likely lacks first and retiring the account last",
  async (kind, name, words) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(row(kind, "start"))).mockResolvedValueOnce(refusal(kind, name)));
    panel(kind);
    press("Read account");
    await screen.findByText("What to send for each bar");
    bars("{}");
    press("Add next bar");
    expect((await screen.findByRole("alert")).textContent).toBe(words);
  },
);

it("keeps bars typed while a step was being sent, and clears the bars it sent", async () => {
  let finish!: (response: Response) => void;
  const http = vi.fn().mockResolvedValueOnce(reply(row("grid", "start")))
    .mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve; }))
    .mockResolvedValueOnce(reply(row("grid", "bought")));
  vi.stubGlobal("fetch", http);
  panel("grid");
  press("Read account");
  await screen.findByText("What to send for each bar");
  const box = () => screen.getByLabelText("Next bar JSON") as HTMLTextAreaElement;
  bars('{"frames":[1]}');
  press("Add next bar");
  bars('{"frames":[2]}');
  await act(async () => finish(reply(row("grid", "bought"))));
  await waitFor(() => expect(status()).toMatch(/^Bar added · /));
  expect(sent(http, 1).observation).toEqual({ frames: [1] });
  expect(box().value).toBe('{"frames":[2]}');
  press("Add next bar");
  await waitFor(() => expect(box().value).toBe(""));
  expect(sent(http, 2).observation).toEqual({ frames: [2] });
});

it("after a start refused because the revision already has an account, offers only a read", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(refused("forward_account_not_found", 404))
    .mockResolvedValueOnce(refused("forward_account_exists")));
  panel("grid");
  press("Read account");
  await screen.findByText("What to send to start");
  bars("{}");
  press("Start account");
  expect((await screen.findByRole("alert")).textContent).toMatch(/already has an account, perhaps started in another window/);
  expect(screen.queryByRole("button", { name: "Start account" })).toBeNull();
  expect(screen.queryByText("What to send to start")).toBeNull();
  expect(screen.getByRole("button", { name: "Read account" })).toBeTruthy();
});

it("sends pasted bars that start with a byte order mark without it", async () => {
  const http = vi.fn().mockResolvedValueOnce(reply(row("grid", "start"))).mockResolvedValueOnce(reply(row("grid", "bought")));
  vi.stubGlobal("fetch", http);
  panel("grid");
  press("Read account");
  await screen.findByText("What to send for each bar");
  bars('\uFEFF{"frames":[]}');
  press("Add next bar");
  await waitFor(() => expect(status()).toMatch(/^Bar added · /));
  expect(http.mock.calls[1][1].body).toBe('{"action":"advance","receipt":"' + row("grid", "start").receipt
    + '","observation":{"frames":[]}}');
});
