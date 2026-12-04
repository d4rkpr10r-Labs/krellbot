import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";

const market = "123";
const pack = {
  schema_version: 2, asset_class: "event_contract", id: "rearm-demo",
  market: { provider: "polymarket", market_id: market },
  forecast: { probability_yes: "0.61", source: "unit forecast", input_version: "manual-v1", as_of_ms: 1796256000000, expires_at_ms: 1796342400000 },
  minimum_edge: "0.04", leg_policy: "best_edge",
  risk: { per_order_contracts: "2.5", per_market_capital: "12", per_run_capital: "12", max_loss: "12", max_open_markets: 1 },
};
const run = {
  run_id: pack.id, provider: "polymarket", market_id: market, state: "armed", capital: "12",
  probability_yes: "0.61", minimum_edge: "0.04", source: "unit forecast",
  as_of_ms: pack.forecast.as_of_ms, expires_at_ms: pack.forecast.expires_at_ms, last_check_ms: 0, last_decision: null,
  account: { cash: "12", available: "12", reserved: "0", fees: "0", realized_pnl: "0", positions: [], orders: [] },
};
const snapshot = { origin: "Polymarket public data", observed_at_ms: 1730000000000, stale: false };

afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.sessionStorage.clear(); window.history.replaceState({}, "", "/"); });

/**
 * A workstation that holds the run's lock while an arm is in flight, as `TickLock` does.
 * With `deferTick`, a check's reply waits until the test delivers it: the server has
 * released the run's lock, but the reply has not reached the card yet.
 */
function workstation({ deferTick = false } = {}) {
  const lock = { release: null as null | (() => void) };
  const ticks: string[] = [];
  const arms: string[] = [];
  const tickReply = { deliver: null as null | (() => void) };
  let current: Record<string, unknown> = run;
  const fetch = vi.fn(async (path: string) => {
    if (path.startsWith("/api/v1/markets/prediction/" + market + "/book?")) {
      return Response.json({ ...snapshot, yes_bids: [], yes_asks: [], no_bids: [], no_asks: [] });
    }
    if (path.startsWith("/api/v1/markets/prediction/" + market + "?")) {
      return Response.json({ ...snapshot, provider: "polymarket", market_id: market, title: "Fixture contract", status: "open", close_time: null, rules: "" });
    }
    if (path === "/api/v1/prediction-paper/runs") return Response.json({ runs: [current] });
    if (path === "/api/v1/prediction-paper/arm") {
      arms.push("arm");
      return new Promise<Response>(resolve => { lock.release = () => { lock.release = null; resolve(Response.json(current)); }; });
    }
    if (path === "/api/v1/prediction-paper/tick" && deferTick && !tickReply.deliver && ticks.length === 0) {
      ticks.push("refused");
      return new Promise<Response>(resolve => {
        tickReply.deliver = () => {
          tickReply.deliver = null;
          resolve(Response.json({ error: { code: "prediction_paper_refused", message: "The market's book is empty." } }, { status: 400 }));
        };
      });
    }
    if (path === "/api/v1/prediction-paper/tick") {
      if (lock.release) {
        ticks.push("busy");
        return Response.json({ error: { code: "prediction_paper_refused", message: "Another prediction command is still running." } }, { status: 400 });
      }
      ticks.push("filled");
      current = { ...current, last_check_ms: 1730000060000, last_decision: { status: "filled" } };
      return Response.json(current);
    }
    throw new Error("Unexpected route " + path);
  });
  return { fetch, ticks, arms, finishArm: () => lock.release?.(), deliverTick: () => tickReply.deliver?.() };
}

async function openContractWithRun(station: ReturnType<typeof workstation>) {
  vi.stubGlobal("fetch", station.fetch);
  window.history.replaceState({}, "", "/?view=markets&provider=polymarket&market=" + market);
  render(<MarketsView />);
  fireEvent.click(screen.getByRole("button", { name: "Prediction paper runs" }));
  const card = await screen.findByRole("article", { name: run.run_id });
  fireEvent.click(await screen.findByRole("button", { name: "Paper trade this market" }));
  return card;
}

/** Press Check market now during the arm, finish the arm, then check again on the refreshed card. */
async function checkDuringAndAfterArm(station: ReturnType<typeof workstation>, card: HTMLElement) {
  const check = within(card).getByRole("button", { name: "Check market now" }) as HTMLButtonElement;
  await waitFor(() => expect(check.disabled).toBe(true));
  expect(within(card).getByRole("status").textContent).toBe("Waiting for the paper run to start…");
  fireEvent.click(check);
  expect(station.ticks).toEqual([]);

  // The old card must not re-enable between the arm's reply and the panel's remount.
  const flips: MutationRecord[] = [];
  const watch = new MutationObserver(records => flips.push(...records));
  watch.observe(check, { attributeFilter: ["disabled"] });
  station.finishArm();
  await waitFor(() => expect(screen.getByRole("article", { name: run.run_id })).not.toBe(card));
  flips.push(...watch.takeRecords());
  watch.disconnect();
  expect(flips).toEqual([]);
  const refreshed = screen.getByRole("article", { name: run.run_id });
  const again = within(refreshed).getByRole("button", { name: "Check market now" }) as HTMLButtonElement;
  expect(again.disabled).toBe(false);
  expect(within(refreshed).queryByRole("status")).toBeNull();
  fireEvent.click(again);
  await waitFor(() => expect(screen.getByRole("article", { name: run.run_id }).textContent).toContain("Last decision · filled"));
  expect(station.ticks).toEqual(["filled"]);
}

it("Check market now waits while a strategy pack re-arms its run, so no busy refusal is lost to the arm's refresh", async () => {
  const station = workstation();
  const card = await openContractWithRun(station);
  fireEvent.change(screen.getByLabelText("Strategy setup"), { target: { value: "pack" } });
  const contents = JSON.stringify(pack);
  // Provide the browser File.text() method in jsdom.
  const file = Object.assign(new File([contents], "strategy.json"), { text: async () => contents });
  fireEvent.change(screen.getByLabelText("Strategy pack JSON"), { target: { files: [file] } });
  fireEvent.click(await screen.findByRole("button", { name: "Start paper run from pack" }));
  await checkDuringAndAfterArm(station, card);
});

it("Check market now waits while the forecast form re-arms the same run ID", async () => {
  const station = workstation();
  const card = await openContractWithRun(station);
  const local = (ms: number) => new Date(ms - new Date(ms).getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  const now = Date.now();
  for (const [label, value] of [
    ["Run ID", run.run_id], ["Paper capital (maximum run loss)", "12"], ["Maximum contracts per order", "2.5"],
    ["YES probability (0 to 1)", "0.61"], ["Minimum edge (0 to below 1)", "0.04"], ["Estimate source", "unit forecast"],
    ["Estimate observed (local time)", local(now - 3_600_000)], ["Estimate expires (local time)", local(now + 3_600_000)],
  ]) fireEvent.change(screen.getByLabelText(label), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "Start paper run" }));
  await checkDuringAndAfterArm(station, card);
});

/** Check market now first; the re-arm waits for that check's reply instead of erasing it. */
async function armDuringAndAfterCheck(station: ReturnType<typeof workstation>, card: HTMLElement, start: () => void, refusal: () => Promise<HTMLElement>) {
  fireEvent.click(within(card).getByRole("button", { name: "Check market now" }));
  expect(within(card).getByRole("status").textContent).toBe("Waiting for the workstation…");
  expect(station.ticks).toEqual(["refused"]);

  start();
  expect((await refusal()).textContent).toBe(
    "A command on this run is still waiting for the workstation. Start the run again once its card shows the reply.",
  );
  expect(station.arms).toEqual([]);

  // The check's reply reaches the same card, and stays there.
  station.deliverTick();
  await waitFor(() => expect(within(card).getByRole("alert").textContent).toBe("The market's book is empty."));
  expect(screen.getByRole("article", { name: run.run_id })).toBe(card);
  expect((within(card).getByRole("button", { name: "Check market now" }) as HTMLButtonElement).disabled).toBe(false);

  // Once the card has its reply, the same run arms as before.
  start();
  await waitFor(() => expect(station.arms).toEqual(["arm"]));
  station.finishArm();
  await waitFor(() => expect(screen.getByRole("article", { name: run.run_id })).not.toBe(card));
}

it("a pack re-arm waits for a check already on its run's card, so the check's refusal is not lost", async () => {
  const station = workstation({ deferTick: true });
  const card = await openContractWithRun(station);
  fireEvent.change(screen.getByLabelText("Strategy setup"), { target: { value: "pack" } });
  const contents = JSON.stringify(pack);
  const file = Object.assign(new File([contents], "strategy.json"), { text: async () => contents });
  fireEvent.change(screen.getByLabelText("Strategy pack JSON"), { target: { files: [file] } });
  const startButton = await screen.findByRole("button", { name: "Start paper run from pack" });
  await armDuringAndAfterCheck(
    station, card,
    () => fireEvent.click(startButton),
    () => screen.findByText(/^A command on this run is still waiting/),
  );
});

it("a forecast-form re-arm of the same run ID waits for a check already on its card", async () => {
  const station = workstation({ deferTick: true });
  const card = await openContractWithRun(station);
  const local = (ms: number) => new Date(ms - new Date(ms).getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  const now = Date.now();
  for (const [label, value] of [
    ["Run ID", run.run_id], ["Paper capital (maximum run loss)", "12"], ["Maximum contracts per order", "2.5"],
    ["YES probability (0 to 1)", "0.61"], ["Minimum edge (0 to below 1)", "0.04"], ["Estimate source", "unit forecast"],
    ["Estimate observed (local time)", local(now - 3_600_000)], ["Estimate expires (local time)", local(now + 3_600_000)],
  ]) fireEvent.change(screen.getByLabelText(label), { target: { value } });
  await armDuringAndAfterCheck(
    station, card,
    () => fireEvent.click(screen.getByRole("button", { name: "Start paper run" })),
    () => screen.findByText(/^A command on this run is still waiting/),
  );
});
