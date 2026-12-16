import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {StatusPanel} from "./StatusPanel";
import type {PaperClient, PaperStatus} from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([{pair: "ETHUSD"}, {pack_id: "other-pack"}])(
  "keeps the pending loss check with its completed close through a refresh but not a switch to %o",
  async change => {
    const status: PaperStatus = {
      schema_version: "1", armed: true, venue: "kraken", pair: "SUIUSD", mode: "paper",
      pack_id: "trend-follow", entries_paused: false,
    };
    const getStatus = vi.fn(async () => ({...status}));
    const client = {getStatus} as unknown as PaperClient;
    const message = "Position closed. Paper loss check pending. Check the workstation freeze before resuming buys.";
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
    expect(send).toHaveBeenCalledTimes(1);
  },
);
