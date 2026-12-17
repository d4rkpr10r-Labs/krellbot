import {act, cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {StatusPanel} from "./StatusPanel";
import type {PaperClient} from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const status = { schema_version: "1", venue: "kraken", pair: "SUIUSD", armed: true,
  pack_id: "trend-follow", mode: "paper", entries_paused: false };
const confirmed = "2026-12-13T05:10:00.000Z";
const retry = "2026-12-14T00:01:00.000Z";

it("dates the last confirmed status even without a details read and never advances on a failed refresh", async () => {
  const now = vi.spyOn(Date, "now").mockReturnValue(Date.parse(confirmed));
  const getStatus = vi.fn().mockResolvedValueOnce(status).mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({...status, pair:"ETHUSD"});
  let failDetails!: (reason: Error) => void;
  const pending = new Promise<never>((_, reject) => { failDetails = reject; });
  const getDetails = vi.fn().mockReturnValueOnce(pending).mockRejectedValue(new Error("offline"));
  const client = {getStatus, getDetails} as unknown as PaperClient;
  render(<StatusPanel client={client} />);
  const clock = await screen.findByTestId("paper-status-checked");
  expect(clock.textContent).toMatch(/status checked/i);
  expect(clock.textContent).toMatch(/, as of .+$/);
  expect(clock.lastElementChild?.tagName).toBe("TIME");
  expect(clock.querySelector("time")?.dateTime).toBe(confirmed);
  // Status and stop requests settle independently. Exercise both states
  // in order even on a machine fast enough to batch consecutive replies.
  await waitFor(() => expect(getDetails).toHaveBeenCalledWith({venue:"kraken",pair:"SUIUSD"}));
  expect(screen.getByTestId("paper-resting-stop").textContent).toMatch(/reading resting stop/i);
  now.mockReturnValue(Date.parse(confirmed) + 30000);
  await act(async () => { failDetails(new Error("offline")); });
  expect(clock.querySelector("time")?.dateTime).toBe(confirmed);
  expect(screen.getByTestId("paper-resting-stop").textContent).toMatch(/unavailable/i);
  now.mockReturnValue(Date.parse(retry));
  fireEvent.click(screen.getByRole("button",{name:"Refresh status"}));
  const alert = await screen.findByTestId("paper-status-unknown");
  expect(alert.textContent).toMatch(/last confirmed state/i);
  expect(clock.querySelector("time")?.dateTime).toBe(confirmed);
  expect(clock.textContent).toMatch(/stale/i);
  expect(clock.textContent?.split(", as of ")[0]).toMatch(/stale/i);
  fireEvent.click(screen.getByRole("button",{name:"Refresh status"}));
  await waitFor(() => expect(screen.getByTestId("paper-status-checked").querySelector("time")?.dateTime).toBe(retry));
  expect(screen.getByTestId("paper-status-checked").textContent).not.toMatch(/stale/i);
  expect(screen.getByTestId("paper-status-pack").textContent).toContain("ETHUSD");
  expect(getStatus).toHaveBeenCalledTimes(3);
});

it("never invents a successful check when the initial status is unavailable", async () => {
  const getStatus = vi.fn().mockRejectedValue(new Error("offline"));
  render(<StatusPanel client={{getStatus} as unknown as PaperClient} />);
  await screen.findByTestId("paper-status-unavailable");
  expect(screen.queryByTestId("paper-status-checked")).toBeNull();
});

it.each([false, true])("keeps the old check stale until reconciliation when entries_paused starts as %s", async (paused) => {
  const now = vi.spyOn(Date, "now").mockReturnValue(Date.parse(confirmed));
  let finish!: (value: typeof status) => void;
  const held = new Promise<typeof status>((resolve) => { finish = resolve; });
  const getStatus = vi.fn().mockResolvedValueOnce({...status, entries_paused:paused}).mockReturnValueOnce(held);
  const code = paused ? "entries_resumed" : "entries_paused";
  const command = vi.fn().mockResolvedValue({schema_version:"1", ok:true, code, message:code});
  render(<StatusPanel client={{getStatus, pauseEntries:command, resumeEntries:command} as unknown as PaperClient} />);
  const clock = await screen.findByTestId("paper-status-checked");
  expect(clock.textContent).not.toMatch(/stale/i);
  fireEvent.click(screen.getByRole("button", {name:paused ? /^Resume new buys$/ : /^Pause new buys/}));
  await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
  expect(screen.getByRole("button", {name:paused ? /^Pause new buys/ : /^Resume new buys$/})).toBeTruthy();
  expect(clock.querySelector("time")?.dateTime).toBe(confirmed);
  expect(clock.textContent).toMatch(/stale/i);
  now.mockReturnValue(Date.parse(retry));
  await act(async () => { finish({...status, entries_paused:!paused}); });
  expect(clock.querySelector("time")?.dateTime).toBe(retry);
  expect(clock.textContent).not.toMatch(/stale/i);
  expect(command).toHaveBeenCalledTimes(1);
  expect(getStatus).toHaveBeenCalledTimes(2);
});
