/**
 * Close position names the paper run the status showed: the arm number from
 * the `X-Krellbot-Paper-Arm` header goes back as `arm_id`, so the backend
 * never closes another run. When the run was stopped or armed again, the
 * panel shows the backend's refusal, reads the run as it is now and asks for
 * the pair again before the new run can be closed.
 *
 * `fetch` is an in-memory vi.fn() fake; the status goes through the real HTTP
 * client so the header is read as the workstation reads it.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import { createHttpClient, type PaperClient } from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const STATUS = {
  schema_version: "1",
  armed: true,
  venue: "kraken",
  pair: "SUIUSD",
  mode: "paper",
  pack_id: "trend-follow",
  entries_paused: false,
};

const CHANGED =
  "The paper run you reviewed was stopped or armed again, so nothing was cancelled or sold. Review the new run, then confirm the close again.";
const CLOSED =
  "Position closed: only this strategy's quantity was sold, after its stop was cancelled. New buys stay paused until you resume them, or stop the run and arm it again.";

function workstation(answers: Array<Record<string, unknown>>) {
  const server = { armed: true, arm: "7" as string | null, sent: [] as Array<Record<string, unknown>> };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/v1/commands") {
        server.sent.push(JSON.parse(String(init?.body)).payload);
        return Response.json(answers.shift());
      }
      if (!server.armed) {
        return Response.json({ schema_version: "1", armed: false });
      }
      return Response.json(STATUS, {
        headers: server.arm === null ? {} : { "X-Krellbot-Paper-Arm": server.arm },
      });
    }),
  );
  const getStatus = vi.fn(createHttpClient().getStatus);
  const client = { getStatus } as unknown as PaperClient;
  return { server, getStatus, client };
}

async function confirmClose(): Promise<void> {
  fireEvent.click(await screen.findByRole("radio", { name: "Close position now" }));
  fireEvent.change(screen.getByTestId("paper-close-position-confirm"), { target: { value: "SUIUSD" } });
  fireEvent.click(screen.getByRole("button", { name: "Close position" }));
}

it("sends the arm number shown, and after the run changed asks for the pair again before closing the new run", async () => {
  const { server, getStatus, client } = workstation([
    { ok: false, code: "paper_run_changed", effect: "refused", message: CHANGED },
    { ok: true, code: "position_closed", effect: "changed", message: CLOSED },
  ]);
  render(<StatusPanel client={client} />);
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(1));
  server.arm = "8"; // the run is stopped and armed again while the pair is typed

  await confirmClose();

  expect((await screen.findByTestId("paper-status-error")).textContent).toBe(CHANGED);
  expect(server.sent).toEqual([{ venue: "kraken", pair: "SUIUSD", confirmation: "SUIUSD", arm_id: "7" }]);
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  const confirm = screen.getByTestId("paper-close-position-confirm") as HTMLInputElement;
  await waitFor(() => expect(confirm.value).toBe(""));
  // The new run shows with the refusal's words beside it, until the pair is typed for it.
  expect(screen.getByTestId("paper-status-error").textContent).toBe(CHANGED);
  expect((screen.getByRole("button", { name: "Close position" }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("radio", { name: "Keep managed exits (default)" }) as HTMLInputElement).checked).toBe(true);
  expect(screen.queryByTestId("paper-close-position-ok")).toBeNull();

  await confirmClose();

  expect((await screen.findByTestId("paper-close-position-ok")).textContent).toBe(CLOSED);
  expect(server.sent[1]).toEqual({ venue: "kraken", pair: "SUIUSD", confirmation: "SUIUSD", arm_id: "8" });
  expect(server.sent).toHaveLength(2);
});

it("says the run was stopped when the refused close finds no run there any more", async () => {
  const { server, getStatus, client } = workstation([
    { ok: false, code: "paper_run_changed", effect: "refused", message: CHANGED },
  ]);
  render(<StatusPanel client={client} />);
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(1));
  server.armed = false; // the run is stopped while the pair is typed

  await confirmClose();

  expect((await screen.findByTestId("paper-status-stopped-note")).textContent).toBe(
    "Stopped trend-follow on kraken SUIUSD.",
  );
  expect(server.sent).toEqual([{ venue: "kraken", pair: "SUIUSD", confirmation: "SUIUSD", arm_id: "7" }]);
  expect(screen.queryByTestId("paper-close-position")).toBeNull();
  expect(screen.queryByTestId("paper-close-position-ok")).toBeNull();
});

it("clears a typed pair when a status read shows another run of the same strategy", async () => {
  const { server, getStatus, client } = workstation([]);
  const view = render(<StatusPanel client={client} />);
  fireEvent.click(await screen.findByRole("radio", { name: "Close position now" }));
  const confirm = screen.getByTestId("paper-close-position-confirm") as HTMLInputElement;
  fireEvent.change(confirm, { target: { value: "SUIUSD" } });
  expect((screen.getByRole("button", { name: "Close position" }) as HTMLButtonElement).disabled).toBe(false);

  server.arm = "8";
  view.rerender(<StatusPanel client={client} refreshKey={1} />);

  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(confirm.value).toBe(""));
  expect((screen.getByRole("button", { name: "Close position" }) as HTMLButtonElement).disabled).toBe(true);
  expect(server.sent).toEqual([]);
});

it("names no arm when the status shows none", async () => {
  const { server, client } = workstation([{ ok: true, code: "position_closed", effect: "changed", message: CLOSED }]);
  server.arm = null;
  render(<StatusPanel client={client} />);

  await confirmClose();

  expect((await screen.findByTestId("paper-close-position-ok")).textContent).toBe(CLOSED);
  expect(server.sent).toEqual([{ venue: "kraken", pair: "SUIUSD", confirmation: "SUIUSD" }]);
});
