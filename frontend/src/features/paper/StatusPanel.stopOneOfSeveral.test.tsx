import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperStatus } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const armed = (pair: string): PaperStatus => ({
  schema_version: "1",
  armed: true,
  venue: "coinbase",
  pair,
  mode: "paper",
  pack_id: `pack-${pair}`,
});
const none: PaperStatus = { schema_version: "1", armed: false };

/** Two runs (ETH, BTC) or one (ETH); stopping ETH removes it. */
function makeClient(running: string[]): PaperClient {
  return {
    getStatus: vi.fn((select?: { venue: string; pair: string }) => {
      const pair = select?.pair ?? running[0];
      return Promise.resolve(pair !== undefined && running.includes(pair) ? armed(pair) : none);
    }),
    disarm: vi.fn(async (_venue: string, pair: string) => {
      running.splice(running.indexOf(pair), 1);
      return {
        schema_version: "1",
        code: "disarmed",
        ok: true,
        message: "disarmed",
        effect: "changed",
        revision_before: "a",
        revision_after: "b",
      };
    }),
  } as unknown as PaperClient;
}

describe("StatusPanel after stopping one of several runs", () => {
  it("selects another running strategy instead of the start form", async () => {
    const client = makeClient(["ETH-USD", "BTC-USD"]);
    render(<StatusPanel client={client} select={{ venue: "coinbase", pair: "ETH-USD" }} />);
    fireEvent.click(await screen.findByRole("button", { name: /^stop paper run$/i }));
    await waitFor(() => {
      expect(screen.getByTestId("paper-status-pack").textContent).toContain("BTC-USD");
    });
    expect(screen.queryByTestId("paper-arm-form")).toBeNull();
  });

  it("says what stopped and what still runs, and holds focus on that note", async () => {
    const client = makeClient(["ETH-USD", "BTC-USD"]);
    render(<StatusPanel client={client} select={{ venue: "coinbase", pair: "ETH-USD" }} />);
    fireEvent.click(await screen.findByRole("button", { name: /^stop paper run$/i }));
    const note = await screen.findByRole("status");
    expect(note.getAttribute("data-testid")).toBe("paper-status-stopped-note");
    expect(note.textContent).toBe(
      "Stopped pack-ETH-USD on coinbase ETH-USD. Showing pack-BTC-USD on coinbase BTC-USD, still running.",
    );
    expect(document.activeElement).toBe(note);
    expect(document.activeElement?.textContent).not.toMatch(/stop paper run/i);
  });

  it("says what stopped when nothing else runs, and holds focus on that note", async () => {
    const client = makeClient(["ETH-USD"]);
    render(<StatusPanel client={client} select={{ venue: "coinbase", pair: "ETH-USD" }} />);
    fireEvent.click(await screen.findByRole("button", { name: /^stop paper run$/i }));
    const note = await screen.findByRole("status");
    expect(note.textContent).toBe("Stopped pack-ETH-USD on coinbase ETH-USD.");
    expect(document.activeElement).toBe(note);
  });

  it("clears the note on a manual refresh and on the next command", async () => {
    const client = makeClient(["ETH-USD", "BTC-USD", "SOL-USD"]);
    (client as unknown as { pauseEntries: unknown }).pauseEntries = vi.fn().mockResolvedValue({
      schema_version: "1",
      code: "entries_paused",
      ok: true,
      message: "paused",
      effect: "changed",
    });
    render(<StatusPanel client={client} select={{ venue: "coinbase", pair: "ETH-USD" }} />);
    fireEvent.click(await screen.findByRole("button", { name: /^stop paper run$/i }));
    await screen.findByRole("status");
    fireEvent.click(screen.getByRole("button", { name: /refresh status/i }));
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: /^stop paper run$/i }));
    await screen.findByRole("status");
    fireEvent.click(screen.getByRole("button", { name: /pause new buys/i }));
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  });

  it("shows the start form when nothing else is running", async () => {
    const client = makeClient(["ETH-USD"]);
    render(<StatusPanel client={client} select={{ venue: "coinbase", pair: "ETH-USD" }} />);
    fireEvent.click(await screen.findByRole("button", { name: /^stop paper run$/i }));
    await waitFor(() => {
      expect(screen.getByTestId("paper-status-next-action").textContent).toMatch(/start your paper run/i);
    });
  });
});
