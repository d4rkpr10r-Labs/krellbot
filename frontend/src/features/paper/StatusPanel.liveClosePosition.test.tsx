import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReleasePolicyScope, ReleasePolicyProvider, useReleasePolicy } from "../../release/ReleasePolicyProvider";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperStatus } from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function setup(paused = false) {
  const status: PaperStatus = {
    schema_version: "1", mode: "live", armed: true, entries_paused: paused,
    venue: "kraken", pair: "SUIUSD", pack_id: "trend-follow",
  };
  const client = { getStatus: vi.fn().mockResolvedValue(status) } as unknown as PaperClient;
  const post = vi.fn();
  vi.stubGlobal("fetch", post);
  const panel = (paperOnly = false, unverified = false) => (
    <ReleasePolicyScope paperOnly={paperOnly} unverified={unverified}>
      <StatusPanel client={client} />
    </ReleasePolicyScope>
  );
  return { post, panel, client };
}

async function controls() {
  const button = await screen.findByRole("button", { name: "Close position" }) as HTMLButtonElement;
  const input = screen.getByRole("textbox", { name: "Type SUIUSD to close the position" }) as HTMLInputElement;
  const type = (value: string) => fireEvent.change(input, { target: { value } });
  return { button, input, type };
}

it("shows the run and real-sale disclosure with Stop and without paper information", async () => {
  render(setup(true).panel());
  const { button } = await controls();
  const region = screen.getByRole("region", { name: "Live controls" });
  expect(screen.getByRole("heading", { name: "Live status" })).toBeDefined();
  expect(region.textContent).toContain("Next: close the position, or engage the kill switch in Operations");
  expect(region.textContent).toContain("trend-follow · kraken · SUIUSD");
  expect(region.textContent).toContain("New buys on this run are off.");
  expect(region.textContent).not.toMatch(/paper|daily loss|position age|size preview|profit|P&L|resting stop/i);
  expect(screen.getAllByRole("button")).toEqual([
    button,
    screen.getByRole("button", { name: "Stop live run" }),
    screen.getByRole("button", { name: /Synthetic paper rehearsal/ }),
    screen.getByRole("button", { name: /TradingView alert/ }),
  ]);
  expect(button.className).toContain("action--caution");
  const disclosure = document.getElementById(button.getAttribute("aria-describedby")!)!.textContent;
  expect(disclosure).toContain("Close position sells real coins at your exchange.");
  expect(disclosure).toContain("cancels this run's own stop, then sends a market sell for only the quantity this strategy owns on this pair, never other holdings of the same coin.");
  expect(disclosure).toContain("the position has no stop");
  expect(disclosure).toContain("tries to replace it");
  expect(disclosure).toContain("this run buys nothing more until it is stopped and armed again");
});

it("offers a separate Pause for this live run and keeps the global kill switch disclosure", async () => {
  const { client, panel, post } = setup();
  vi.mocked(client.getStatus).mockResolvedValue({
    schema_version: "1", mode: "live", armed: true, entries_paused: false,
    venue: "kraken", pair: "SUIUSD", pack_id: "trend-follow",
    live_arm_ref: "1".repeat(64), live_run_ref: "a".repeat(64), live_operator_held: false,
  });
  render(panel());
  expect(await screen.findByRole("button", { name: "Pause new buys" })).toBeDefined();
  expect(screen.getByText("The kill switch in Operations stops new buys on every live run.")).toBeDefined();
  expect(post).not.toHaveBeenCalled();
  expect(screen.queryByText("New buys on this run are off.")).toBeNull();
});

it("sends only Stop when both live controls are visible and blocks Close while Stop is pending", async () => {
  const { panel, post } = setup();
  const response = deferredResponse();
  post.mockReturnValue(response.promise);
  render(panel());
  const { button, type } = await controls();
  type("SUIUSD");
  expect(button.disabled).toBe(false);

  fireEvent.click(screen.getByRole("button", { name: "Stop live run" }));
  expect(button.disabled).toBe(true);
  fireEvent.click(button);
  expect(post).toHaveBeenCalledTimes(1);
  expect(JSON.parse(post.mock.calls[0][1].body)).toEqual({
    schema_version: "1", command: "live.disarm",
    payload: { venue: "kraken", pair: "SUIUSD" },
  });
  response.resolve(Response.json({ ok: false, code: "tick_running", effect: "refused", message: "Check running." }));
  expect((await screen.findByRole("alert")).textContent).toContain("Check running.");
  expect(button.disabled).toBe(false);
});

it("clears a pending Stop when its answer arrives after switching markets", async () => {
  const { client, post } = setup();
  const response = deferredResponse();
  post.mockReturnValue(response.promise);
  vi.mocked(client.getStatus).mockImplementation(async (select) => ({
    schema_version: "1", armed: true, mode: "live", venue: "kraken",
    pair: select?.pair ?? "SUIUSD", pack_id: "trend-follow",
  }));
  const panel = (pair: string) => (
    <ReleasePolicyScope paperOnly={false}>
      <StatusPanel client={client} select={{ venue: "kraken", pair }} />
    </ReleasePolicyScope>
  );
  const view = render(panel("SUIUSD"));
  fireEvent.click(await screen.findByRole("button", { name: "Stop live run" }));
  view.rerender(panel("ETHUSD"));
  await screen.findByRole("textbox", { name: "Type ETHUSD to close the position" });

  response.resolve(Response.json({ ok: false, code: "tick_running", effect: "refused", message: "Check running." }));
  await waitFor(() => {
    expect((screen.getByRole("button", { name: "Stop live run" }) as HTMLButtonElement).disabled).toBe(false);
  });
  expect(screen.queryByText("Check running.")).toBeNull();
  expect(post).toHaveBeenCalledTimes(1);
});

it.each([[true, false], [false, true]])("fails closed for paperOnly=%s unverified=%s and drops old confirmation", async (paper, unverified) => {
  const { panel, post } = setup();
  const view = render(panel());
  (await controls()).type("SUIUSD");
  view.rerender(panel(paper, unverified));
  expect(screen.getByText("Controls unavailable for a live run, except Stop live run.")).toBeDefined();
  expect(screen.getByText("Next: controls unavailable")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Close position" })).toBeNull();
  view.rerender(panel());
  expect((await controls()).button.disabled).toBe(true);
  expect(post).not.toHaveBeenCalled();
});

it.each([
  ["position_closed", true, ""],
  ["close_pending", true, ""],
  ["closed_by_stop", true, ""],
  ["close_unresolved", false, ""],
  ["venue_rejected", false, "Until then this position has no stop at the exchange."],
  ["close_held", false, "Until then this position has no stop at the exchange."],
  ["outcome_unknown", false, "Its stop was cancelled first, so if the sell did not go through, the position has no stop until the close is settled."],
] as const)("posts once and clears the typed pair after %s", async (code, ok, extra) => {
  const { panel, post } = setup();
  post.mockResolvedValue({ ok: true, json: async () => ({ ok, code, effect: "changed", message: "Engine answer." }) });
  render(panel());
  const { button, input, type } = await controls();
  type("suiusd");
  expect(button.disabled).toBe(true);
  type("SUIUSD");
  fireEvent.click(button);
  fireEvent.click(button);
  const answer = await screen.findByRole(ok ? "status" : "alert");
  expect(answer.textContent).toContain("Engine answer.");
  if (extra) expect(answer.textContent).toContain(extra);
  else expect(answer.textContent).toBe("Engine answer.");
  expect(post).toHaveBeenCalledTimes(1);
  expect(post.mock.calls[0][0]).toBe("/api/v1/commands");
  expect(post.mock.calls[0][1].method).toBe("POST");
  expect(JSON.parse(post.mock.calls[0][1].body)).toEqual({
    schema_version: "1", command: "positions.close",
    payload: { venue: "kraken", pair: "SUIUSD", confirmation: "SUIUSD" },
  });
  expect(input.value).toBe("");
  expect(button.disabled).toBe(true);
});

it.each([
  ["live_disabled", "Live orders are turned off where this Krellbot runs, so nothing was cancelled or sent. The live trading guide, linked from Deploy, explains this setting."],
  ["live_not_authorized", "This run's exchange and pair have no current live authorization, so nothing was cancelled or sent. Live authorization is in More → Operations."],
  ["restore_fence", "Engine answer."],
  ["stop_cancel_failed", "Engine answer. Stop coverage is unknown. Check the exchange."],
  ["stop_cancel_unreconciled", "Engine answer. Stop coverage is unknown. Check the exchange."],
])("keeps confirmation on a refusal and explains %s", async (code, expected) => {
  const { panel, post } = setup();
  post.mockResolvedValue({ ok: true, json: async () => ({ ok: false, code, effect: "refused", message: "Engine answer." }) });
  render(panel());
  const { button, input, type } = await controls();
  type("SUIUSD");
  fireEvent.click(button);
  expect((await screen.findByRole("alert")).textContent).toBe(expected);
  expect(input.value).toBe("SUIUSD");
  expect(button.disabled).toBe(false);
});

it.each(["network", "http", "malformed"])("never repeats a close after %s failure", async (failure) => {
  const { panel, post } = setup();
  if (failure === "network") post.mockRejectedValue(new Error("connection lost"));
  else post.mockResolvedValue({ ok: failure !== "http", status: 502, json: async () => ({}) });
  render(panel());
  const { button, input, type } = await controls();
  type("SUIUSD");
  fireEvent.click(button);
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("this run's stop may already be cancelled");
  expect(alert.textContent).toContain("refuses another Close on this exchange until then");
  expect(alert.textContent).toContain("More → Operations → Unresolved orders lists it.");
  expect(alert.textContent).not.toMatch(/HTTP|502|retry/i);
  expect(input.value).toBe("");
  expect(button.disabled).toBe(true);
  expect(post).toHaveBeenCalledTimes(1);
});

function deferredResponse() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((done) => { resolve = done; });
  return { promise, resolve };
}

it("clears exact confirmation on renewal and keeps the same market locked until the answer", async () => {
  const { client, post } = setup();
  const trust = { getTrust: vi.fn().mockResolvedValue({ paper_only_release: false }) };
  function Renew() {
    const { renewSession } = useReleasePolicy();
    return <button onClick={renewSession}>Renew</button>;
  }
  const response = deferredResponse();
  post.mockReturnValue(response.promise);
  render(<ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={trust}><Renew /><StatusPanel client={client} /></ReleasePolicyProvider>);
  const first = await controls();
  first.type(" SUIUSD ");
  expect(first.button.disabled).toBe(true);
  first.type("SUIUSD");
  fireEvent.click(first.button);
  fireEvent.click(screen.getByText("Renew"));
  const pending = await screen.findByRole<HTMLButtonElement>("button", { name: "Closing…" });
  expect(pending.disabled).toBe(true);
  expect(screen.getByRole<HTMLInputElement>("textbox").value).toBe("");
  fireEvent.click(pending);
  response.resolve(Response.json({ ok: false, code: "venue_rejected", message: "Rejected.", effect: "changed" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Rejected. Until then this position has no stop");
  expect(post).toHaveBeenCalledTimes(1);
});

it("keeps the answer through navigation and hides controls for a mismatched selection", async () => {
  const { client, panel, post } = setup();
  const response = deferredResponse();
  post.mockReturnValue(response.promise);
  const view = render(panel());
  const first = await controls();
  first.type("SUIUSD");
  fireEvent.click(first.button);
  view.rerender(<ReleasePolicyScope paperOnly={false}>
    <StatusPanel client={client} select={{ venue: "kraken", pair: "ETHUSD" }} />
  </ReleasePolicyScope>);
  expect(await screen.findByText("Controls unavailable")).toBeDefined();
  expect(screen.queryByRole("textbox")).toBeNull();
  view.unmount();
  response.resolve(Response.json({ ok: false, code: "outcome_unknown", message: "Lost reply.", effect: "changed" }));
  render(panel());
  expect((await screen.findByRole("alert")).textContent).toContain("Lost reply.");
  expect((await controls()).input.value).toBe("");
  expect(post).toHaveBeenCalledTimes(1);
});

it("does not transfer confirmation or a pending answer to another run", async () => {
  const { client, panel, post } = setup();
  const other = { getStatus: vi.fn().mockResolvedValue({
    schema_version: "1", mode: "live", armed: true, venue: "coinbase",
    pair: "SUIUSD", pack_id: "other",
  }) } as unknown as PaperClient;
  const alternate = <ReleasePolicyScope paperOnly={false}><StatusPanel client={other} /></ReleasePolicyScope>;
  const view = render(panel());
  (await controls()).type("SUIUSD");
  view.rerender(alternate);
  await screen.findByText("other · coinbase · SUIUSD");
  expect((await controls()).input.value).toBe("");
  const response = deferredResponse();
  post.mockReturnValue(response.promise);
  const second = await controls();
  second.type("SUIUSD");
  fireEvent.click(second.button);
  view.rerender(panel());
  await screen.findByText("trend-follow · kraken · SUIUSD");
  expect((await controls()).input.disabled).toBe(false);
  response.resolve(Response.json({ ok: false, code: "close_held", message: "Coinbase held.", effect: "changed" }));
  await response.promise;
  expect(screen.queryByText(/Coinbase held/)).toBeNull();
  view.rerender(alternate);
  expect(await screen.findByText(/Coinbase held/)).toBeDefined();
  expect(post).toHaveBeenCalledTimes(1);
  expect(client.getStatus).toHaveBeenCalled();
});
