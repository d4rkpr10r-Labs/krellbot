/**
 * The new-stop field shows its validation only after input (M41 "Run's
 * controls where a person looks"). An untouched, empty field is not an
 * error: Apply new stop stays disabled and no error shows. Once the person
 * types, an invalid value shows the plain-decimal error, including a field
 * they have emptied again, and a valid one clears it.
 *
 * Every client here is an in-memory vi.fn() fake; no engine state is touched.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperStatus } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const ARMED: PaperStatus = {
  schema_version: "1",
  armed: true,
  venue: "kraken",
  pair: "SUIUSD",
  entries_paused: false,
  mode: "paper",
  pack_id: "trend-follow",
};

function client(): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue(ARMED),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  } as PaperClient;
}

const PLAIN_DECIMAL = "Enter the new stop as a plain decimal, e.g. 1050 or 250.50";

describe("the new-stop field's validation", () => {
  it("shows no error before any input, while Apply new stop stays disabled", async () => {
    render(<StatusPanel client={client()} />);
    const input = await screen.findByTestId("paper-raise-stop-input");
    expect((input as HTMLInputElement).value).toBe("");
    expect(screen.getByTestId("paper-raise-stop-apply").hasAttribute("disabled")).toBe(true);
    expect(screen.queryByTestId("paper-raise-stop-error")).toBeNull();
    expect(screen.queryByText(PLAIN_DECIMAL)).toBeNull();
    // The always-on note about a stop at or above the price still shows.
    expect(screen.getByTestId("paper-raise-stop-warning")).toBeTruthy();
  });

  it("shows the error once something invalid is typed, and clears it for a valid stop", async () => {
    render(<StatusPanel client={client()} />);
    const input = await screen.findByTestId("paper-raise-stop-input");

    fireEvent.change(input, { target: { value: "abc" } });
    expect(screen.getByTestId("paper-raise-stop-error").textContent).toBe(PLAIN_DECIMAL);
    expect(screen.getByTestId("paper-raise-stop-apply").hasAttribute("disabled")).toBe(true);

    fireEvent.change(input, { target: { value: "1050.25" } });
    expect(screen.queryByTestId("paper-raise-stop-error")).toBeNull();
    expect(screen.getByTestId("paper-raise-stop-apply").hasAttribute("disabled")).toBe(false);
  });

  it("shows the error for a field emptied after input", async () => {
    render(<StatusPanel client={client()} />);
    const input = await screen.findByTestId("paper-raise-stop-input");
    fireEvent.change(input, { target: { value: "1050" } });
    expect(screen.queryByTestId("paper-raise-stop-error")).toBeNull();

    fireEvent.change(input, { target: { value: "" } });
    expect(screen.getByTestId("paper-raise-stop-error").textContent).toBe(PLAIN_DECIMAL);
    expect(screen.getByTestId("paper-raise-stop-apply").hasAttribute("disabled")).toBe(true);
  });
});
