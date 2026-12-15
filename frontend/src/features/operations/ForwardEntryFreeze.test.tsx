import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForwardQuotes } from "../paper/ForwardQuotes";
import { ForwardAccount } from "../strategies/ForwardAccount";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const market = { venue: "coinbase", pair: "ETH-USD" };
const revision = "a".repeat(64);
const receipt = "b".repeat(64);
const next = "c".repeat(64);
const stamp = 1_700_000_000_000;
const quotes = {
  market, status: "active", sequence: 5, observed_ms: stamp, receipt,
  cash: "500", reserved_cash: "0", inventory: "1", reserved_units: "0", fee_bps: 30, bid: "99",
  settings: { cash: "500", quantity: "1", max_inventory: "2", lifetime: 3, reprice_bps: 40 },
  orders: [], events: [], fills: [],
};
const grid = {
  revision_id: revision, receipt, status: "active", next_close_ms: stamp, blocked: true,
  result: {
    version: 1, mode: "forward_paper", cash: "400", fills: [], levels: [],
    model: { id: "grid_cross", assumptions: "No touch fills" },
    sha256: { pack: revision, recording: revision, cash: receipt, decisions: receipt },
  },
};
const button = (name: string) => screen.getByRole<HTMLButtonElement>("button", { name });
const observation = () => fireEvent.change(screen.getByLabelText("Forward observation JSON"), { target: { value: "{}" } });

async function open(kind: "maker" | "grid" | "basket" | "margin") {
  const commands = vi.fn();
  let state = { engaged: true, generation: 3 };
  vi.stubGlobal("fetch", async (path: string, options: RequestInit) => {
    if (path === "/api/v1/operations/entry-freeze") return Response.json(state);
    return commands(JSON.parse(String(options.body)));
  });
  render(
    <EntryFreezeProvider sessionReady={Promise.resolve(true)}>
      <EntryFreezeBanner />
      {kind === "maker" ? <ForwardQuotes {...market} /> :
        <ForwardAccount revision={revision} kind={kind} render={() => null} />}
    </EntryFreezeProvider>,
  );
  await screen.findByText("New entries frozen");
  fireEvent.click(screen.getByText(kind === "maker" ? /Forward quotes for/ : "Forward paper account"));
  if (kind !== "maker") observation();
  return {
    commands,
    async change(engaged: boolean) {
      state = { engaged, generation: state.generation + 1 };
      await act(async () => { window.dispatchEvent(new Event("focus")); });
    },
  };
}

it.each(["maker", "grid", "basket", "margin"] as const)("blocks only new %s starts as the freeze changes", async kind => {
  const { commands, change } = await open(kind);
  const start = button(kind === "maker" ? "Start paper quotes" : "Start forward paper");
  const read = button(kind === "maker" ? "Read quote account" : "Read account");
  expect(start.disabled).toBe(true);
  fireEvent.click(start);
  expect(read.disabled).toBe(false);
  await change(false);
  expect(start.disabled).toBe(false);
  await change(true);
  expect(start.disabled).toBe(true);
  fireEvent.click(start);
  expect(commands).not.toHaveBeenCalled();
});

it.each(["maker", "grid"] as const)("preserves %s reads, protective steps and confirmed closure while frozen", async kind => {
  const { commands } = await open(kind);
  const maker = kind === "maker";
  const row = maker ? quotes : grid;
  commands.mockResolvedValueOnce(Response.json(row));
  fireEvent.click(button(maker ? "Read quote account" : "Read account"));
  await screen.findByText(/Account active/);
  commands.mockResolvedValueOnce(Response.json({ ...row, receipt: next, sequence: 6 }));
  fireEvent.click(button(maker ? "Check newest book" : "Process next close"));
  await screen.findByText(maker ? /Book #6/ : /Receipt cccccccccccc/);
  const close = button(maker ? "Cancel quotes and exit" : "Request closure");
  expect(close.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText(/Type CLOSE/), { target: { value: "CLOSE" } });
  commands.mockResolvedValueOnce(Response.json({ ...row, status: "closing" }));
  fireEvent.click(close);
  await screen.findByText(/Account closing/);
  expect(commands.mock.calls.map(([{ action, receipt }]) => [action, receipt])).toEqual([
    ["read", undefined], ["advance", receipt], ["close", next],
  ]);
});
