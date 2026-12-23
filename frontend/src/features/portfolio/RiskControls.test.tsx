import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RiskControls } from "./RiskControls";

vi.mock("../../session", () => ({getCsrf: () => "local"}));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const ready = { schema_version: 1, revision: 4, limits: {}, usage: {}, frozen: false, max_age_seconds: 300 };
const noRuns = {schema_version: 1, runs: []};
const noFamilies = {schema_version: 1, revision: 0, families: [], usage: [], limits: [], unknown_units: []};
type Reply = object | number;

/** Serves each route from its own list of replies; the last reply repeats. A number is an empty error status. */
function serve(routes: Record<string, Reply[]>) {
  const submit = vi.fn();
  const seen: Record<string, number> = {};
  vi.stubGlobal("fetch", async (path: string, options: RequestInit) => {
    const route = path.split("/").pop()!;
    if (options.method === "PUT") {
      submit(options);
      return new Response(null, {status: 409});
    }
    const replies = routes[route];
    const reply = replies[Math.min(seen[route] = (seen[route] ?? -1) + 1, replies.length - 1)];
    return typeof reply === "number" ? new Response(null, {status: reply}) : Response.json(reply);
  });
  render(<RiskControls refreshKey={0} onChange={vi.fn()} />);
  return submit;
}

function mount(loss: Reply, protections: Reply = noRuns) {
  return serve({"global-loss": [loss], protections: [protections], "family-risk": [noFamilies]});
}

it("leaves independent risk checks usable when a limits response is incomplete", async () => {
  mount({schema_version: 1, revision:4});
  expect(await screen.findByRole("alert")).toBeTruthy();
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
