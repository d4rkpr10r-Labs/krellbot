import {act, cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {StatusPanel} from "./StatusPanel";
import type {PaperClient, PaperStatus} from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([
  {change: {pair: "ETHUSD"}, back: {pair: "SUIUSD"}},
  {change: {pack_id: "other-pack"}, back: {pack_id: "trend-follow"}},
  {change: {armed: false}, back: {armed: true}},
])(
  "keeps a Close receipt and its loss check through a refresh, and drops it for good on $change",
  async ({change, back}) => {
    const status: PaperStatus = {
      schema_version: "1", armed: true, venue: "kraken", pair: "SUIUSD", mode: "paper",
      pack_id: "trend-follow", entries_paused: false,
    };
    const getStatus = vi.fn(async () => ({...status}));
    const client = {getStatus} as unknown as PaperClient;
    const message =
      "Position closed: only this strategy's quantity was sold, after its stop was cancelled. New buys stay paused until you resume them, or stop the run and arm it again." +
      " The paper loss check did not finish. Every new buy still checks the paper loss limits first.";
    const send = vi.fn(async () => {
      status.entries_paused = true;
      return Response.json({ok: true, code: "position_closed", effect: "changed", message});
    });
    vi.stubGlobal("fetch", send);
    const view = render(<StatusPanel client={client} />);
    fireEvent.click(await screen.findByRole("radio", {name: "Close position now"}));
    fireEvent.change(screen.getByTestId("paper-close-position-confirm"), {target: {value: "SUIUSD"}});
    fireEvent.click(screen.getByRole("button", {name: "Close position"}));
    const receipt = "paper-close-position-ok";
    expect((await screen.findByTestId(receipt)).textContent).toBe(message);
    await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
    view.rerender(<StatusPanel client={client} refreshKey={1} />);
    await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(3));
    expect(screen.getByTestId(receipt).textContent).toBe(message);
    expect((screen.getByRole("button", {name: "Close position"}) as HTMLButtonElement).disabled).toBe(true);
    Object.assign(status, change);
    view.rerender(<StatusPanel client={client} refreshKey={2} />);
    await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(4));
    expect(screen.queryByTestId(receipt)).toBeNull();
    // Back on the same market, pack and run, the old receipt does not return.
    Object.assign(status, back);
    view.rerender(<StatusPanel client={client} refreshKey={3} />);
    // An armed read after an unarmed one can read the run once more.
    await waitFor(() => expect(getStatus.mock.calls.length).toBeGreaterThanOrEqual(5));
    await act(async () => {});
    expect(await screen.findByRole("button", {name: "Close position"})).toBeTruthy();
    expect(screen.queryByTestId(receipt)).toBeNull();
    expect(send).toHaveBeenCalledTimes(1);
  },
);
