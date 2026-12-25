import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RiskControls } from "./RiskControls";

vi.mock("../../session", () => ({getCsrf: () => "local"}));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const ready = { schema_version: 1, revision: 4, limits: {}, usage: {}, frozen: false, max_age_seconds: 300 };
const noRuns = {schema_version: 1, runs: []};
const noFamilies = {
  schema_version: 1, revision: 0, families: [], usage: [], limits: [], unknown_units: [], unknown_markets: [],
};
type Reply = object | number | Error | Promise<Response>;
let view: ReturnType<typeof render>;
let calls: string[] = [];

/**
 * Serves each route from its own list of replies; the last reply repeats. A number is an empty error status, an
 * Error a request that got no answer, and a promise an answer that arrives when it resolves. A PUT takes the replies
 * of "PUT <route>", or 409.
 */
function serve(routes: Record<string, Reply[]>) {
  const submit = vi.fn();
  const seen: Record<string, number> = {};
  calls = [];
  vi.stubGlobal("fetch", async (path: string, options: RequestInit) => {
    const route = (options.method === "PUT" ? "PUT " : "") + path.split("/").pop()!;
    calls.push(route);
    if (options.method === "PUT") submit(options);
    const replies = routes[route] ?? [409];
    const reply = replies[Math.min(seen[route] = (seen[route] ?? -1) + 1, replies.length - 1)];
    if (reply instanceof Error) throw reply;
    if (reply instanceof Promise) return reply;
    return typeof reply === "number" ? new Response(null, {status: reply}) : Response.json(reply);
  });
  view = render(<RiskControls refreshKey={0} onChange={vi.fn()} />);
  return submit;
}

/** The live region of each section, in page order: protections, global loss, event families. */
const regions = () => screen.getAllByRole("status");

function mount(loss: Reply, protections: Reply = noRuns) {
  return serve({"global-loss": [loss], protections: [protections], "family-risk": [noFamilies]});
}

it("leaves independent risk checks usable when a limits response is incomplete", async () => {
  mount({schema_version: 1, revision:4});
  expect((await screen.findByText(/Could not confirm the current settings/)).getAttribute("role")).toBe("status");
  expect(screen.queryByText("Save loss limits")).toBeNull();
  expect(screen.getByText("Add event family")).toBeTruthy();
});

it("shows stale revision conflicts without retrying a write", async () => {
  const submit = mount(ready);
  fireEvent.click(await screen.findByText("Save loss limits"));
  expect(await screen.findByText(/Settings changed elsewhere/)).toBeTruthy();
  expect(submit).toHaveBeenCalledTimes(1);
  expect(submit.mock.calls[0][0].headers["X-Krellbot-CSRF"]).toBe("local");
  expect(JSON.parse(submit.mock.calls[0][0].body).revision).toBe(4);
});

const run = {venue: "kraken", pair: "SUIUSD", pack: "trend", reason: null, locks: [], bar_ms: null};

it("shows a lock on an unverified close and a check that could not run as held buys", async () => {
  mount(ready, {schema_version: 1, runs: [
    {...run, status: "locked", bar_ms: 10_800_000, reason: "closed_trade_unverified", locks: [
      {rule: "cooldown", resume_ms: 21_600_000, reason: "closed_trade_unverified"},
      {rule: "cooldown", resume_ms: 18_000_000},
    ]},
    {...run, pack: "drift", status: "unknown", bar_ms: 10_800_000, reason: "protection_state_unreadable"},
    {...run, pack: "idle", status: "unknown"},
  ]});
  const locked = await screen.findByText(/trend/);
  expect(locked.textContent).toContain("New buys held");
  expect(locked.textContent).toMatch(/Cooldown until .* closed trade not verified/);
  expect(locked.textContent?.match(/Cooldown until/g)).toHaveLength(2);
  const held = screen.getByText(/drift/);
  expect(held.textContent).toContain("Unknown");
  expect(held.textContent).toContain("New buys held");
  expect(held.textContent).not.toContain("Clear");
  expect(screen.getByText(/idle/).textContent).not.toContain("held");
});

it("refuses a protection report of a status it does not know and keeps the other checks", async () => {
  mount(ready, {schema_version: 1, runs: [{...run, status: "fine"}]});
  expect(await screen.findByText(/Protection checks unavailable/)).toBeTruthy();
  expect(screen.queryByText(/trend/)).toBeNull();
  expect(await screen.findByText("Save loss limits")).toBeTruthy();
});

it("names each loss state in words", async () => {
  mount({...ready, limits: {USD: "15.75", pUSD: "4"}, usage: {
    USD: {state: "clear", loss: "2.5"}, pUSD: {state: "stale", loss: null},
  }});
  expect(await screen.findByText("USD · loss 2.5 · limit 15.75 · Within limit")).toBeTruthy();
  expect(screen.getByText("pUSD · loss unknown · limit 4 · Prices out of date")).toBeTruthy();
});

it("checks loss amounts as decimal text and sends them unchanged", async () => {
  const submit = mount(ready);
  fireEvent.click(await screen.findByText("Add loss limit"));
  const amount = screen.getByLabelText("Loss amount 1");
  for (const bad of ["0.000", "007", "1e3"]) {
    fireEvent.change(amount, {target: {value: bad}});
    fireEvent.click(screen.getByText("Save loss limits"));
    expect(submit).not.toHaveBeenCalled();
  }
  fireEvent.change(amount, {target: {value: "0.000000000001"}});
  fireEvent.click(screen.getByText("Save loss limits"));
  expect(JSON.parse(submit.mock.calls[0][0].body).limits).toEqual({USD: "0.000000000001"});
});

it("keeps unsaved edits when a refresh cannot read the saved limits", async () => {
  serve({"global-loss": [ready, 503], protections: [noRuns], "family-risk": [noFamilies]});
  fireEvent.click(await screen.findByText("Add loss limit"));
  fireEvent.change(screen.getByLabelText("Loss amount 1"), {target: {value: "12.5"}});
  await act(async () => { fireEvent.click(screen.getByText("Refresh risk checks")); });
  expect(await screen.findByText(/Status unavailable/)).toBeTruthy();
  expect((screen.getByLabelText("Loss amount 1") as HTMLInputElement).value).toBe("12.5");
  expect(screen.queryByText("No freeze at last check")).toBeNull();
  expect(within(screen.getByRole("group", {name: "Currency limits"})).getByText("Save loss limits")).toBeTruthy();
});

const saved = {...ready, revision: 5, limits: {USD: "12.5"}, usage: {USD: {state: "clear", loss: "0"}}};

async function addLimit(amount = "12.5") {
  fireEvent.click(await screen.findByText("Add loss limit"));
  fireEvent.change(screen.getByLabelText("Loss amount 1"), {target: {value: amount}});
}

it("announces a save in the live region and keeps focus and the form in place", async () => {
  serve({"global-loss": [ready], protections: [noRuns], "family-risk": [noFamilies], "PUT global-loss": [saved]});
  await addLimit();
  const [, live] = regions();
  const field = screen.getByLabelText("Loss amount 1");
  const save = screen.getByText("Save loss limits");
  save.focus();
  fireEvent.click(save);
  await waitFor(() => expect(live.textContent).toBe("Loss limits saved"));
  expect(live.isConnected).toBe(true);
  expect(document.activeElement).toBe(save);
  expect(screen.getByLabelText("Loss amount 1")).toBe(field);
  expect((field as HTMLInputElement).value).toBe("12.5");
  expect(screen.getByText("USD · loss 0 · limit 12.5 · Within limit")).toBeTruthy();
  const refresh = screen.getByText("Refresh risk checks") as HTMLButtonElement;
  refresh.focus();
  fireEvent.click(refresh);
  expect(refresh.disabled).toBe(false);
  expect(document.activeElement).toBe(refresh);
});

it.each([
  ["a server error", 500],
  ["no answer", new Error("offline")],
  ["an answer it cannot read", {schema_version: 1}],
])("stops showing the old status as current after %s to a save, and keeps the edits", async (_name, reply) => {
  serve({"global-loss": [ready], protections: [noRuns], "family-risk": [noFamilies], "PUT global-loss": [reply]});
  await addLimit();
  expect(await screen.findByText("No freeze at last check")).toBeTruthy();
  fireEvent.click(screen.getByText("Save loss limits"));
  await waitFor(() => expect(regions()[1].textContent).toMatch(/Could not confirm the save/));
  expect(screen.queryByText("No freeze at last check")).toBeNull();
  expect((screen.getByLabelText("Loss amount 1") as HTMLInputElement).value).toBe("12.5");
  expect(screen.getByText("Reload")).toBeTruthy();
});

it.each([[400, /Check the age/], [409, /Settings changed elsewhere/]])(
  "keeps the status after a save refused with %s, which changed nothing", async (status, text) => {
    serve({"global-loss": [ready], protections: [noRuns], "family-risk": [noFamilies], "PUT global-loss": [status]});
    await addLimit();
    fireEvent.click(await screen.findByText("Save loss limits"));
    await waitFor(() => expect(regions()[1].textContent).toMatch(text));
    expect(screen.getByText("No freeze at last check")).toBeTruthy();
  });

it("keeps unsaved edits when a refresh brings settings saved elsewhere, until Reload", async () => {
  const elsewhere = {...ready, revision: 5, limits: {USDT: "9"}, usage: {USDT: {state: "clear", loss: "1"}}};
  const submit = serve({"global-loss": [ready, elsewhere], protections: [noRuns], "family-risk": [noFamilies]});
  await addLimit();
  view.rerender(<RiskControls refreshKey={1} onChange={vi.fn()} />);
  await waitFor(() => expect(regions()[1].textContent).toMatch(/The saved settings changed since these edits began. Your edits are kept/));
  expect(screen.getByText("USDT · loss 1 · limit 9 · Within limit")).toBeTruthy();
  expect((screen.getByLabelText("Currency 1") as HTMLInputElement).value).toBe("USD");
  expect((screen.getByLabelText("Loss amount 1") as HTMLInputElement).value).toBe("12.5");
  // The edits began from revision 4, so the save cannot overwrite revision 5.
  fireEvent.click(screen.getByText("Save loss limits"));
  await waitFor(() => expect(regions()[1].textContent).toMatch(/Settings changed elsewhere. Reload before saving/));
  expect(JSON.parse(submit.mock.calls[0][0].body).revision).toBe(4);
  const reload = screen.getByText("Reload");
  reload.focus();
  fireEvent.click(reload);
  await waitFor(() => expect((screen.getByLabelText("Currency 1") as HTMLInputElement).value).toBe("USDT"));
  expect((screen.getByLabelText("Loss amount 1") as HTMLInputElement).value).toBe("9");
  expect(regions()[1].textContent).toBe("Reloaded.");
  expect(document.activeElement).toBe(reload);
});

it("lets a refresh asked for during a save wait for it instead of aborting it", async () => {
  let answer!: (response: Response) => void;
  const submit = serve({
    "global-loss": [ready], protections: [noRuns], "family-risk": [noFamilies],
    "PUT global-loss": [new Promise<Response>(resolve => { answer = resolve; })],
  });
  await addLimit();
  fireEvent.click(screen.getByText("Save loss limits"));
  await waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
  view.rerender(<RiskControls refreshKey={1} onChange={vi.fn()} />);
  await waitFor(() => expect(calls.filter(route => route === "family-risk")).toHaveLength(2));
  expect(calls.filter(route => route === "global-loss")).toHaveLength(1);
  expect(submit.mock.calls[0][0].signal.aborted).toBe(false);
  await act(async () => { answer(Response.json(saved)); });
  await waitFor(() => expect(regions()[1].textContent).toBe("Loss limits saved"));
  await waitFor(() => expect(calls.filter(route => route === "global-loss")).toHaveLength(2));
});

it("removes only the limit pressed, once, and moves focus to the row that takes its place", async () => {
  mount({...ready, limits: {USD: "1", USDT: "2", pUSD: "3"}, usage: {}});
  const first = await screen.findByText("Remove limit 1");
  fireEvent.click(first);
  fireEvent.click(first);
  const currency = (n: number) => screen.getByLabelText("Currency " + n) as HTMLInputElement;
  expect([currency(1).value, currency(2).value]).toEqual(["USDT", "pUSD"]);
  expect(screen.queryByLabelText("Currency 3")).toBeNull();
  expect(document.activeElement).toBe(currency(1));
  // The second click of a double click lands on the button that moved into place.
  fireEvent.click(screen.getByText("Remove limit 1"), {detail: 2});
  expect(currency(2).value).toBe("pUSD");
  fireEvent.click(screen.getByText("Remove limit 2"));
  expect(document.activeElement).toBe(currency(1));
  fireEvent.click(screen.getByText("Remove limit 1"));
  expect(screen.queryByLabelText("Currency 1")).toBeNull();
  expect(document.activeElement).toBe(screen.getByText("Add loss limit"));
});

const rain = {events: ["kalshi:RAIN", "polymarket:234"], max_markets: 3, max_loss: {USD: "11.50", pUSD: "6.20"}};
const snow = {events: ["kalshi:SNOW"], max_markets: 1, max_loss: {USD: "4"}};
const unused = {markets: 0, loss: {USD: "0", pUSD: "0"}, breach: null};

it("edits one of two event families and sends the other exactly as saved", async () => {
  const submit = serve({"global-loss": [ready], protections: [noRuns], "family-risk": [{
    ...noFamilies, revision: 7, limits: [rain, snow], usage: [unused, {...unused, loss: {USD: "0"}}],
  }]});
  fireEvent.change(await screen.findByLabelText("Market cap 2"), {target: {value: "2"}});
  fireEvent.change(screen.getByLabelText("USD cap 2", {exact: true}), {target: {value: "5.5"}});
  fireEvent.click(screen.getByText("Save event families"));
  await waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
  expect(JSON.parse(submit.mock.calls[0][0].body)).toEqual({
    revision: 7, limits: [rain, {events: ["kalshi:SNOW"], max_markets: 2, max_loss: {USD: "5.5"}}],
  });
});

const market = (n: number, reason = "no_event_identity") =>
  ({provider: "kalshi", market: "KXRAIN-T" + n, run: "run-" + n, reason});

it("names each market without a usable event identity with its step and folds the rest away", async () => {
  serve({"global-loss": [ready], protections: [noRuns], "family-risk": [{
    ...noFamilies, unknown_units: ["USD", "pUSD"], unknown_markets: [
      market(1), {provider: "polymarket", market: "0xabc", run: "run-2", reason: "invalid_event_identity"},
      market(3), market(4), market(5),
    ],
  }]});
  const first = await screen.findByText(/KXRAIN-T1/);
  expect(first.textContent).toBe("Kalshi market KXRAIN-T1 in run run-1 has no event identity. Expand Prediction " +
    "paper runs under Prediction markets or Run, find run run-1 and select Check market now.");
  expect(screen.getByText(/0xabc/).textContent).toBe(
    "Polymarket market 0xabc in run run-2 has an invalid event identity. It needs a manual repair.");
  expect(screen.getByText("USD exposure unknown")).toBeTruthy();
  expect(first.closest("details")).toBeNull();
  expect(screen.getByText(/KXRAIN-T3/).closest("details")).toBeNull();
  const more = screen.getByText(/KXRAIN-T5/).closest("details")!;
  expect(more.open).toBe(false);
  expect(within(more).getByText("2 more markets without a usable event identity").tagName).toBe("SUMMARY");
  expect(within(more).getByText(/KXRAIN-T4/)).toBeTruthy();
});

it("refuses a family report naming a market for a reason it cannot explain", async () => {
  serve({"global-loss": [ready], protections: [noRuns], "family-risk": [{
    ...noFamilies, unknown_units: ["USD"], unknown_markets: [market(1, "provider_moved")],
  }]});
  await waitFor(() => expect(regions()[2].textContent).toMatch(/Could not confirm the current settings/));
  expect(screen.queryByText(/KXRAIN-T1/)).toBeNull();
  expect(screen.queryByText("Add event family")).toBeNull();
  expect(screen.getByText("Save loss limits")).toBeTruthy();
});

it("says a save is in progress instead of dropping a second one, and never calls edits made during it saved", async () => {
  let answer!: (response: Response) => void;
  const submit = serve({
    "global-loss": [ready], protections: [noRuns], "family-risk": [noFamilies],
    "PUT global-loss": [new Promise<Response>(resolve => { answer = resolve; }), {...saved, revision: 6, limits: {USD: "99"}}],
  });
  await addLimit("12.5");
  const field = screen.getByLabelText("Loss amount 1") as HTMLInputElement;
  const save = screen.getByText("Save loss limits") as HTMLButtonElement;
  save.focus();
  fireEvent.click(save);
  await waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
  // Unavailable while the save runs, yet still focusable, so focus stays on it.
  expect(save.getAttribute("aria-disabled")).toBe("true");
  expect(save.disabled).toBe(false);
  expect(document.activeElement).toBe(save);
  fireEvent.change(field, {target: {value: "99"}});
  // Enter in a field submits the form.
  fireEvent.submit(field.form!);
  expect(regions()[1].textContent).toBe("A save is in progress. Wait for it to finish before saving again.");
  fireEvent.click(save);
  expect(submit).toHaveBeenCalledTimes(1);
  await act(async () => { answer(Response.json(saved)); });
  await waitFor(() => expect(regions()[1].textContent).toBe(
    "Loss limits saved. Edits made during the save are not saved yet."));
  expect(field.value).toBe("99");
  expect(save.getAttribute("aria-disabled")).toBe("false");
  fireEvent.submit(field.form!);
  await waitFor(() => expect(regions()[1].textContent).toBe("Loss limits saved"));
  expect(JSON.parse(submit.mock.calls[1][0].body)).toEqual({revision: 5, max_age_seconds: 300, limits: {USD: "99"}});
});

it.each([["brings unchanged settings", ready], ["brings newer settings", saved], ["fails", 503]])(
  "keeps the note of a save it could not confirm when a refresh queued behind it %s, until Reload", async (_name, reply) => {
    let answer!: (response: Response) => void;
    serve({
      "global-loss": [ready, reply, saved], protections: [noRuns], "family-risk": [noFamilies],
      "PUT global-loss": [new Promise<Response>(resolve => { answer = resolve; })],
    });
    await addLimit();
    fireEvent.click(screen.getByText("Save loss limits"));
    await waitFor(() => expect(calls).toContain("PUT global-loss"));
    view.rerender(<RiskControls refreshKey={1} onChange={vi.fn()} />);
    await act(async () => { answer(new Response(null, {status: 500})); });
    await waitFor(() => expect(calls.filter(route => route === "global-loss")).toHaveLength(2));
    await waitFor(() => expect(screen.queryAllByText(/^(Checking|Saving)…$/)).toHaveLength(0));
    expect(regions()[1].textContent).toBe("Could not confirm the save. Reload to check the saved settings.");
    expect((screen.getByLabelText("Loss amount 1") as HTMLInputElement).value).toBe("12.5");
    const reload = screen.getByRole("button", {name: "Reload global paper loss"});
    expect(reload.textContent).toBe("Reload");
    fireEvent.click(reload);
    await waitFor(() => expect(regions()[1].textContent).toBe("Reloaded."));
  });

it("says event families were saved when their usage could not be read, and saves next from the saved revision", async () => {
  const submit = serve({
    "global-loss": [ready], protections: [noRuns], "family-risk": [{...noFamilies, revision: 7, limits: [rain], usage: [unused]}],
    "PUT family-risk": [
      Promise.resolve(Response.json({code: "family_policy_saved_usage_unknown", revision: 8}, {status: 503})),
      {...noFamilies, revision: 9, limits: [{...rain, max_markets: 4}], usage: [unused]},
    ],
  });
  expect(await screen.findByText(/0 of 3 markets/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Market cap 1"), {target: {value: "2"}});
  fireEvent.click(screen.getByText("Save event families"));
  await waitFor(() => expect(regions()[2].textContent).toBe(
    "Event families saved, but their usage could not be read. Reload to check it."));
  expect(screen.queryByText(/of 3 markets/)).toBeNull();
  expect((screen.getByLabelText("Market cap 1") as HTMLInputElement).value).toBe("2");
  fireEvent.change(screen.getByLabelText("Market cap 1"), {target: {value: "4"}});
  fireEvent.click(screen.getByText("Save event families"));
  await waitFor(() => expect(regions()[2].textContent).toBe("Event families saved"));
  expect(JSON.parse(submit.mock.calls[1][0].body).revision).toBe(8);
});
