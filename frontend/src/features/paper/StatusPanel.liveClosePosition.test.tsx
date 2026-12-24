import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReleasePolicyScope } from "../../release/ReleasePolicyProvider";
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

it("shows the run and real-sale disclosure without paper information or other actions", async () => {
  render(setup(true).panel());
  const { button } = await controls();
  const region = screen.getByRole("region", { name: "Live controls" });
  expect(screen.getByRole("heading", { name: "Live status" })).toBeDefined();
  expect(region.textContent).toContain("Next: close the position, or engage the kill switch in Operations");
  expect(region.textContent).toContain("trend-follow · kraken · SUIUSD");
  expect(region.textContent).toContain("New buys on this run are off.");
  expect(region.textContent).not.toMatch(/paper|daily loss|position age|size preview|profit|P&L|resting stop/i);
  expect(screen.getAllByRole("button")).toEqual([button]);
  expect(button.className).toContain("action--caution");
  const disclosure = document.getElementById(button.getAttribute("aria-describedby")!)!.textContent;
  expect(disclosure).toContain("Close position sells real coins at your exchange.");
  expect(disclosure).toContain("cancels this run's own stop, then sends a market sell for only the quantity this strategy owns on this pair, never other holdings of the same coin.");
  expect(disclosure).toContain("the position has no stop");
  expect(disclosure).toContain("tries to replace it");
  expect(disclosure).toContain("this run buys nothing more until it is stopped and armed again");
});

it("says Krellbot cannot pause, resume or stop a live run yet", async () => {
  render(setup().panel());
  expect(await screen.findByText("Krellbot cannot pause, resume or stop a live run yet. The kill switch in Operations stops new buys on every live run.")).toBeDefined();
  expect(screen.queryByText("New buys on this run are off.")).toBeNull();
});

it.each([[true, false], [false, true]])("fails closed for paperOnly=%s unverified=%s and drops old confirmation", async (paper, unverified) => {
  const { panel, post } = setup();
  const view = render(panel());
  (await controls()).type("SUIUSD");
  view.rerender(panel(paper, unverified));
  expect(screen.getByText("Controls unavailable")).toBeDefined();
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
