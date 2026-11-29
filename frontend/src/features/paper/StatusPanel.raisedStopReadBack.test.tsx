import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperCommandResult, PaperDetails, PaperStatus } from "./client";
import type { RehearsalClient } from "./rehearsalClient";

// A raised stop now moves the stop the paper wallet rests for the run. The
// backend reads it back from the wallet and says so; Paper status then
// re-reads the resting stop. Numbers are fixture values, not market data.

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function armedStatus(): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    entries_paused: false,
    mode: "paper",
    pack_id: "sol-breakout",
  };
}

function details(restingStop: string): PaperDetails {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SOLUSD",
    pack_id: "sol-breakout",
    starting_cash: "1000",
    risk_cap_pct: "33",
    resting_stop: restingStop,
  };
}

function rehearsalIdle(): RehearsalClient {
  return {
    getStatus: vi.fn().mockResolvedValue({
      schema_version: "1",
      label: "SYNTHETIC PAPER REHEARSAL — simulated fixture, not market data",
      status: "idle",
      cursor: 0,
      total_bars: 20,
      balances: { USD: "1000" },
      position: "0",
      resting_stop: null,
      recent_fills: [],
    }),
    start: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
    exit: vi.fn(),
    stop: vi.fn(),
  } as RehearsalClient;
}

function makeClient(getDetails: PaperClient["getDetails"]): PaperClient {
  return {
    // Each read is a fresh body, as the wire gives.
    getStatus: vi.fn().mockImplementation(async () => armedStatus()),
    getDetails,
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    createRehearsalClient: () => rehearsalIdle(),
  } as PaperClient;
}

function commandResponse(body: Partial<PaperCommandResult>): Response {
  return {
    ok: true,
    status: 200,
    json: async () => ({
      schema_version: "1",
      revision_before: "same",
      revision_after: "same",
      ...body,
    }),
  } as Response;
}

async function applyStop(value: string): Promise<void> {
  fireEvent.change(await screen.findByTestId("paper-raise-stop-input"), {
    target: { value },
  });
  await waitFor(() => {
    expect(screen.getByTestId("paper-raise-stop-apply").getAttribute("disabled")).toBeNull();
  });
  fireEvent.click(screen.getByTestId("paper-raise-stop-apply"));
}

describe("StatusPanel warns what a stop above the price does", () => {
  it("always says, next to the new-stop input, that a stop at or above the price sells on the next check", async () => {
    render(<StatusPanel client={makeClient(vi.fn().mockResolvedValue(details("165.67")))} />);

    const warning = await screen.findByTestId("paper-raise-stop-warning");
    expect(warning.textContent).toBe("A stop at or above the current price sells on the next check.");
    // Beside the input, inside the raise-stop control, before anything is typed.
    expect(screen.getByTestId("paper-raise-stop").contains(warning)).toBe(true);
    expect((screen.getByTestId("paper-raise-stop-input") as HTMLInputElement).value).toBe("");
    // The input names it, so a screen reader hears it with the field.
    const describedBy = screen.getByTestId("paper-raise-stop-input").getAttribute("aria-describedby") ?? "";
    expect(describedBy.split(" ")).toContain(warning.id);

    // It stays while a value is typed.
    fireEvent.change(screen.getByTestId("paper-raise-stop-input"), { target: { value: "170" } });
    expect(screen.getByTestId("paper-raise-stop-warning").textContent).toBe(
      "A stop at or above the current price sells on the next check.",
    );
  });
});

describe("StatusPanel shows a raised stop as the wallet holds it", () => {
  it("echoes the wallet's new stop and what it was, then re-reads the resting stop", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        commandResponse({
          code: "stop_raised",
          ok: true,
          effect: "changed",
          message: "Stop raised to 170.00 (was 165.67)",
        }),
      ),
    );
    // Paper details serves its own trimmed decimal ("170" for the wallet's "170.00").
    const getDetails = vi
      .fn()
      .mockResolvedValueOnce(details("165.67"))
      .mockResolvedValue(details("170"));
    render(<StatusPanel client={makeClient(getDetails)} />);
    await waitFor(() => {
      expect(screen.getByTestId("paper-resting-stop").textContent).toMatch(/^Resting stop 165\.67 USD, as of /);
    });

    await applyStop("170");

    expect((await screen.findByTestId("paper-raise-stop-ok")).textContent).toBe(
      "Stop raised to 170.00 (was 165.67)",
    );
    // The follow-up read shows the stop the wallet now rests, not the number typed.
    await waitFor(() => {
      expect(screen.getByTestId("paper-resting-stop").textContent).toMatch(/^Resting stop 170 USD, as of /);
    });
    expect(getDetails).toHaveBeenCalledTimes(2);
    expect(getDetails).toHaveBeenLastCalledWith({ venue: "kraken", pair: "SOLUSD" });
  });

  it.each([
    ["no_resting_stop", "No resting stop to raise: this run holds nothing."],
    ["invalid_stop", "The new stop must be above the current stop, 5.56."],
    ["invalid_stop", "A stop at or above the price would sell at once. To sell now, use Close position."],
  ])("a refused raise (%s) shows its plain sentence and no raised echo", async (code, message) => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(commandResponse({ code, ok: false, effect: "refused", message })),
    );
    const getDetails = vi.fn().mockResolvedValue(details("5.56"));
    const client = makeClient(getDetails);
    render(<StatusPanel client={client} />);
    await waitFor(() => {
      expect(screen.getByTestId("paper-resting-stop").textContent).toMatch(/^Resting stop 5\.56 USD, as of /);
    });

    await applyStop("5.80");

    expect((await screen.findByTestId("paper-status-error")).textContent).toBe(message);
    expect(screen.queryByTestId("paper-raise-stop-ok")).toBeNull();
    // A refusal changes nothing, so the stop is not read again.
    expect(screen.getByTestId("paper-resting-stop").textContent).toMatch(/^Resting stop 5\.56 USD, as of /);
    expect(getDetails).toHaveBeenCalledTimes(1);
  });
});
