import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {StatusPanel} from "./StatusPanel";
import {createHttpClient, type PaperClient} from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const STATUS = {
  schema_version: "1", armed: true, venue: "kraken", pair: "SUIUSD", mode: "paper", pack_id: "trend-follow",
};

it.each([
  {next: "9007199254740993", why: "a new arm number"},
  {next: null, why: "no arm number"},
])("drops the Close receipt on a same-pack re-arm read with $why, without a disarm read between", async ({next}) => {
  let arm: string | null = "9007199254740992";
  let closes = 0;
  const message =
    "Position closed: only this strategy's quantity was sold, after its stop was cancelled. New buys stay paused until you resume them, or stop the run and arm it again." +
    " The paper loss check then froze new entries everywhere. Review or release the freeze in Operations.";
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/v1/commands") {
      closes++;
      return Response.json({ok: true, code: "position_closed", effect: "changed", message});
    }
    return Response.json(
      {...STATUS, entries_paused: closes > 0},
      {headers: arm === null ? {} : {"X-Krellbot-Paper-Arm": arm}},
    );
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
  arm = next;
  view.rerender(<StatusPanel client={client} refreshKey={2} />);
  await waitFor(() => expect(screen.queryByTestId(receipt)).toBeNull());
  expect(getStatus).toHaveBeenCalledTimes(4);
  expect(closes).toBe(1);
});

it.each([
  {header: "01", mode: "paper"},
  {header: "12a", mode: "paper"},
  {header: "7", mode: "live"},
])("reads no paper arm from header $header on a $mode status", async ({header, mode}) => {
  vi.stubGlobal("fetch", vi.fn(async () =>
    Response.json({...STATUS, mode}, {headers: {"X-Krellbot-Paper-Arm": header}}),
  ));
  const status = await createHttpClient().getStatus();
  expect(status.armed).toBe(true);
  expect(status.paperArmId).toBeUndefined();
});
