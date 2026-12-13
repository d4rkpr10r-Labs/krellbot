import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {StatusPanel} from "./StatusPanel";
import {createHttpClient, type PaperClient} from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("drops the Close receipt on a same-pack re-arm without an intermediate disarm read", async () => {
  let arm = "9007199254740992";
  let closes = 0;
  const message = "Position closed. Paper loss check pending.";
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/v1/commands") {
      closes++;
      return Response.json({ok: true, code: "position_closed", effect: "changed", message});
    }
    return Response.json({
      schema_version: "1", armed: true, venue: "kraken", pair: "SUIUSD",
      mode: "paper", pack_id: "trend-follow", entries_paused: closes > 0,
    }, {headers: {"X-Krellbot-Paper-Arm": arm}});
  }));
  const getStatus = vi.fn(createHttpClient().getStatus);
  const client = {getStatus} as unknown as PaperClient;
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
  arm = "9007199254740993";
  view.rerender(<StatusPanel client={client} refreshKey={2} />);
  await waitFor(() => expect(screen.queryByTestId(receipt)).toBeNull());
  expect(getStatus).toHaveBeenCalledTimes(4);
  expect(closes).toBe(1);
});
