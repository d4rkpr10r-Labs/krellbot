/** Live run controls use only local synthetic replies. No application transport or credentials. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReleasePolicyScope } from "../../release/ReleasePolicyProvider";
import { StatusPanel } from "./StatusPanel";
import { createHttpClient, type PaperClient } from "./client";

vi.mock("../../session", () => ({ getCsrf: () => "test-csrf" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const run = {
  schema_version: "1", armed: true, mode: "live", venue: "kraken", pair: "SUIUSD", pack_id: "trend-follow",
  entries_paused: false, live_run_ref: "b".repeat(64), live_arm_ref: "1".repeat(64), live_operator_held: false,
};
const held = { ...run, entries_paused: true, live_run_ref: "e".repeat(64), live_operator_held: true };
const accepted = (code: string, effect = "changed") =>
  Response.json({ ok: true, code, effect, message: "Operator request confirmed." });

function statusResponse(row: Record<string, unknown>) {
  const { live_arm_ref, live_run_ref, live_operator_held, ...body } = row;
  const headers = new Headers();
  if (typeof live_arm_ref === "string") headers.set("X-Krellbot-Live-Arm", live_arm_ref);
  if (typeof live_run_ref === "string") headers.set("X-Krellbot-Live-Run", live_run_ref);
  if (live_operator_held !== undefined) {
    headers.set("X-Krellbot-Live-Operator-Held",
      typeof live_operator_held === "boolean" ? (live_operator_held ? "1" : "0") : String(live_operator_held));
  }
  return Response.json(body, { headers });
}

function fixture(initial: Record<string, unknown> = run) {
  const read = vi.fn().mockImplementation(async () => statusResponse(initial));
  const post = vi.fn();
  vi.stubGlobal("fetch", (url: string, init: RequestInit) =>
    url.startsWith("/api/v1/paper/status") ? read(url, init) : post(url, init));
  const client = { getStatus: createHttpClient().getStatus, pauseEntries: vi.fn(), resumeEntries: vi.fn() } as unknown as PaperClient;
  const changed = vi.fn();
  const panel = (refreshKey = 0, paperOnly = false, unverified = false) =>
    <ReleasePolicyScope paperOnly={paperOnly} unverified={unverified}>
      <StatusPanel client={client} onStatusMutated={changed} refreshKey={refreshKey} />
    </ReleasePolicyScope>;
  return { read, post, changed, panel, client };
}

const button = (name: string) => screen.findByRole<HTMLButtonElement>("button", { name });
const closeInput = () => screen.getByRole<HTMLInputElement>("textbox", { name: "Type SUIUSD to close the position" });

it("posts exactly one run-bound command per explicit action and reads the hold after each change", async () => {
  const { client, post, read, panel, changed } = fixture();
  render(panel());
  const pause = await button("Pause new buys");
  expect(post).not.toHaveBeenCalled();
  expect(document.getElementById(pause.getAttribute("aria-describedby")!)!.textContent).toMatch(/exits.*stop repair/i);
  expect(screen.queryByRole("button", { name: "Resume new buys" })).toBeNull();
  read.mockResolvedValueOnce(statusResponse(held));
  post.mockResolvedValueOnce(accepted("entries_paused"));
  fireEvent.click(pause);
  fireEvent.click(pause);
  const resume = await button("Resume new buys");
  expect(screen.getByText("New buys on this run are off.")).toBeDefined();
  expect(document.getElementById(resume.getAttribute("aria-describedby")!)!.textContent).toMatch(/real coins/i);
  expect(screen.getByText(/After a close, new buys stay off until you choose Resume new buys/)).toBeDefined();
  expect(post).toHaveBeenCalledTimes(1);
  post.mockResolvedValueOnce(accepted("entries_resumed"));
  fireEvent.click(resume);
  fireEvent.click(resume);
  await button("Pause new buys");
  expect(screen.queryByText("New buys on this run are off.")).toBeNull();
  expect(read).toHaveBeenCalledTimes(3);
  expect(changed).toHaveBeenCalledTimes(2);
  expect(post).toHaveBeenCalledTimes(2);
  for (const [i, command] of ["live.pause_entries", "live.resume_entries"].entries()) {
    const [url, init] = post.mock.calls[i];
    expect(url).toBe("/api/v1/commands");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
    expect(init.headers).toEqual({ "Content-Type": "application/json", "X-Krellbot-CSRF": "test-csrf" });
    expect(JSON.parse(init.body)).toEqual({
      schema_version: "1", command, payload: { venue: "kraken", pair: "SUIUSD", live_run_ref: i === 0 ? run.live_run_ref : held.live_run_ref },
    });
  }
  expect(client.pauseEntries).not.toHaveBeenCalled();
  expect(client.resumeEntries).not.toHaveBeenCalled();
});

it.each([
  { ...run, entries_paused: true },
  { ...held, live_operator_held: undefined },
  { ...held, live_operator_held: "true" },
  { ...held, live_run_ref: undefined },
  { ...held, live_run_ref: "A".repeat(64) },
  { ...run, live_run_ref: "b".repeat(63) },
  { ...run, live_operator_held: true },
  { ...run, entries_paused: undefined },
])("withholds ambiguous controls while keeping Stop and Close, case %#", async (status) => {
  const { post, panel } = fixture(status);
  render(panel());
  await button("Stop live run");
  await button("Close position");
  expect(screen.queryByRole("button", { name: /^(pause|resume) new buys/i })).toBeNull();
  expect(post).not.toHaveBeenCalled();
});

it("never projects the live reference or hold onto paper or an unarmed status", async () => {
  const { read, client } = fixture();
  for (const row of [{ ...held, mode: "paper" }, { ...held, armed: false }]) {
    read.mockResolvedValueOnce(statusResponse(row));
    const status = await client.getStatus();
    expect(status).not.toHaveProperty("live_run_ref");
    expect(status).not.toHaveProperty("live_arm_ref");
    expect(status).not.toHaveProperty("live_operator_held");
  }
});

it.each([[true, false], [false, true]])("keeps entry controls gated with paperOnly=%s unverified=%s", async (paper, unverified) => {
  const { post, panel } = fixture(held);
  const view = render(panel());
  await button("Resume new buys");
  view.rerender(panel(0, paper, unverified));
  await button("Stop live run");
  expect(screen.queryByRole("button", { name: /^(pause|resume) new buys/i })).toBeNull();
  expect(post).not.toHaveBeenCalled();
});

it("keeps a refused Resume off and reports the backend gate without retry", async () => {
  const { post, panel, changed } = fixture(held);
  post.mockResolvedValueOnce(Response.json({ ok: false, code: "kill_engaged", effect: "refused", message: "Kill switch engaged." }));
  render(panel());
  fireEvent.click(await button("Resume new buys"));
  expect((await screen.findByRole("alert")).textContent).toBe("Kill switch engaged.");
  expect(screen.getByText("New buys on this run are off.")).toBeDefined();
  expect(changed).not.toHaveBeenCalled();
  expect(post).toHaveBeenCalledTimes(1);
});

it.each(["http", "network", "mismatch"])("keeps %s uncertainty explicit and refreshes by read only", async (failure) => {
  const { post, panel, read, changed } = fixture(held);
  if (failure === "network") post.mockRejectedValueOnce(new Error("network"));
  else post.mockResolvedValueOnce(failure === "http" ? new Response(null, { status: 403 }) : accepted("entries_paused"));
  render(panel());
  fireEvent.click(await button("Resume new buys"));
  expect((await screen.findByRole("alert")).textContent).toMatch(/outcome unknown/i);
  expect((await button("Resume new buys")).disabled).toBe(true);
  expect(changed).not.toHaveBeenCalled();
  expect(read).toHaveBeenCalledTimes(1);
  read.mockResolvedValueOnce(statusResponse(run));
  fireEvent.click(await button("Refresh status"));
  await button("Pause new buys");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(read).toHaveBeenCalledTimes(2);
  expect(post).toHaveBeenCalledTimes(1);
});

it.each([["already_paused", "Pause new buys"], ["already_resumed", "Resume new buys"]])(
  "reconciles %s from status without assuming a change", async (code, action) => {
    const { post, read, panel, changed } = fixture(code === "already_paused" ? run : held);
    render(panel());
    post.mockResolvedValueOnce(accepted(code, "unchanged"));
    fireEvent.click(await button(action));
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    expect((await screen.findByRole("status")).textContent).toBe("Operator request confirmed.");
    expect(post).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
  },
);

it("guards Close and Stop while changing entries and drops a late answer on same-market rearm", async () => {
  const { post, panel, read, changed } = fixture();
  let answer!: (response: Response) => void;
  post.mockReturnValueOnce(new Promise<Response>((resolve) => { answer = resolve; }));
  const view = render(panel());
  const pause = await button("Pause new buys");
  fireEvent.change(closeInput(), { target: { value: "SUIUSD" } });
  fireEvent.click(pause);
  for (const label of ["Close position", "Stop live run"]) {
    const control = await button(label);
    expect(control.disabled).toBe(true);
    fireEvent.click(control);
  }
  read.mockResolvedValueOnce(statusResponse({ ...held, live_run_ref: "c".repeat(64), live_arm_ref: "2".repeat(64) }));
  view.rerender(panel(1));
  await button("Resume new buys");
  expect(closeInput().value).toBe("");
  await act(async () => { answer(accepted("entries_paused")); });
  expect(screen.queryByText("Operator request confirmed.")).toBeNull();
  expect(changed).not.toHaveBeenCalled();
  expect(post).toHaveBeenCalledTimes(1);
});

it("checks again after a status read started before Pause was confirmed", async () => {
  const { post, panel, read, changed } = fixture();
  const view = render(panel());
  let answer!: (r: Response) => void;
  let old!: (r: Response) => void;
  post.mockReturnValueOnce(new Promise<Response>((resolve) => { answer = resolve; }));
  fireEvent.click(await button("Pause new buys"));
  read.mockReturnValueOnce(new Promise<Response>((resolve) => { old = resolve; }))
    .mockResolvedValueOnce(statusResponse(held));
  view.rerender(panel(1));
  await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
  answer(accepted("entries_paused"));
  await waitFor(() => expect(changed).toHaveBeenCalledTimes(1));
  old(statusResponse(run));
  await button("Resume new buys");
  expect(read).toHaveBeenCalledTimes(3);
  expect(post).toHaveBeenCalledTimes(1);
});

it.each(["Stop live run", "Close position"])("cannot start Pause during %s", async (control) => {
  const { panel, post } = fixture();
  let answer!: (r: Response) => void;
  post.mockReturnValueOnce(new Promise<Response>((resolve) => { answer = resolve; }));
  render(panel());
  const pause = await button("Pause new buys");
  if (control === "Close position") fireEvent.change(closeInput(), { target: { value: "SUIUSD" } });
  fireEvent.click(await button(control));
  expect(pause.disabled).toBe(true);
  fireEvent.click(pause);
  expect(post).toHaveBeenCalledTimes(1);
  answer(Response.json({ ok: false, code: "tick_running", message: "A check is running.", effect: "refused" }));
  await waitFor(() => expect(pause.disabled).toBe(false));
});

it("keeps an interrupted request locked across a release posture change and requires a fresh read", async () => {
  const { panel, post, read } = fixture();
  const view = render(panel());
  let answer!: (r: Response) => void;
  post.mockReturnValueOnce(new Promise<Response>((resolve) => { answer = resolve; }));
  fireEvent.click(await button("Pause new buys"));
  view.rerender(panel(0, true));
  expect(screen.queryByRole("button", { name: "Pause new buys" })).toBeNull();
  view.rerender(panel());
  expect((await button("Pause new buys")).disabled).toBe(true);
  answer(accepted("entries_paused"));
  const refresh = await button("Refresh status");
  expect((await button("Pause new buys")).disabled).toBe(true);
  read.mockResolvedValueOnce(statusResponse(held));
  fireEvent.click(refresh);
  await button("Resume new buys");
  expect(post).toHaveBeenCalledTimes(1);
});

it("does not claim the old hold still applies after Resume loses its reply", async () => {
  const { post, panel } = fixture(held);
  post.mockRejectedValueOnce(new Error("private local failure"));
  render(panel());
  fireEvent.click(await button("Resume new buys"));
  await button("Refresh status");
  expect(screen.queryByText("New buys on this run are off.")).toBeNull();
  expect(screen.queryByText(/private local failure/)).toBeNull();
});

it("withdraws a previous Resume message when a later Close holds new buys", async () => {
  const { post, read, panel } = fixture({ ...held, live_arm_ref: "d".repeat(64) });
  render(panel());
  read.mockResolvedValueOnce(statusResponse({ ...run, live_arm_ref: "d".repeat(64) }))
    .mockResolvedValueOnce(statusResponse({ ...held, live_arm_ref: "d".repeat(64) }));
  post.mockResolvedValueOnce(accepted("entries_resumed")).mockResolvedValueOnce(Response.json({
    code: "position_closed", effect: "changed", ok: true, message: "Position closed.",
  }));
  fireEvent.click(await button("Resume new buys"));
  await screen.findByText("Operator request confirmed.");
  fireEvent.change(closeInput(), { target: { value: "SUIUSD" } });
  fireEvent.click(await button("Close position"));
  await button("Resume new buys");
  expect(screen.getByText("Position closed.")).toBeDefined();
  expect(screen.queryByText("Operator request confirmed.")).toBeNull();
  expect(post).toHaveBeenCalledTimes(2);
});

it("keeps controls locked across a hold revision and scopes the answer to the stable arm", async () => {
  const arm = "3".repeat(64);
  const { post, read, panel } = fixture({ ...run, live_arm_ref: arm });
  const view = render(panel());
  let answer!: (r: Response) => void;
  post.mockReturnValueOnce(new Promise<Response>((resolve) => { answer = resolve; }));
  fireEvent.click(await button("Pause new buys"));
  read.mockResolvedValueOnce(statusResponse({ ...held, live_arm_ref: arm }));
  view.rerender(panel(1));
  expect((await button("Resume new buys")).disabled).toBe(true);
  expect((await button("Stop live run")).disabled).toBe(true);
  // The post-command read still shows the held arm until the rearm arrives.
  read.mockResolvedValueOnce(statusResponse({ ...held, live_arm_ref: arm }));
  await act(async () => { answer(accepted("entries_paused")); });
  expect(post).toHaveBeenCalledTimes(1);
  read.mockResolvedValueOnce(statusResponse({ ...run, live_arm_ref: "4".repeat(64) }));
  view.rerender(panel(2));
  await button("Pause new buys");
  expect(screen.queryByText("Operator request confirmed.")).toBeNull();
});

it("drops the previous Close receipt and typed confirmation on same-market rearm", async () => {
  const { post, read, panel } = fixture({ ...held, live_arm_ref: "5".repeat(64) });
  const view = render(panel());
  await button("Close position");
  fireEvent.change(closeInput(), { target: { value: "SUIUSD" } });
  post.mockResolvedValueOnce(Response.json({
    code: "tick_running", ok: false, effect: "refused", message: "Checking the old arm.",
  }));
  fireEvent.click(await button("Close position"));
  await screen.findByText("Checking the old arm.");
  read.mockResolvedValueOnce(statusResponse({ ...held, live_arm_ref: "6".repeat(64) }));
  view.rerender(panel(1));
  await waitFor(() => expect(closeInput().value).toBe(""));
  expect(screen.queryByText("Checking the old arm.")).toBeNull();
});
