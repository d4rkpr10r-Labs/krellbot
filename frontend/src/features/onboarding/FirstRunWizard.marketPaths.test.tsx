import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import type { PaperClient } from "../paper/client";
import {
  FirstRunWizard,
  readFirstRunWizardState,
  writeFirstRunWizardState,
} from "./FirstRunWizard";
import { isFirstWinCelebrateShown } from "./firstWinCelebratePersistence";
import { readWorkspaceSetupTourState } from "./workspaceSetupTourPersistence";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  window.history.replaceState({}, "", "/");
  vi.unstubAllGlobals();
});

describe("Choosing a market on first launch", () => {
  it.each([
    ["/", "?view=markets"],
    ["/?view=markets&provider=polymarket&market=123", "?view=markets&provider=polymarket&market=123"],
  ])("opens prediction markets from %s without saving, arming, starting a tour or claiming a win", async (start, expected) => {
    window.history.replaceState({}, "", start);
    const writes: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") writes.push(url);
      if (url.endsWith("/session/csrf")) {
        return Response.json({ schema_version: "1", csrf_token: "test-csrf" });
      }
      return Response.json({ detail: "offline" }, { status: 503 });
    }));
    vi.stubGlobal("ResizeObserver", class {
      observe() {}
      unobserve() {}
      disconnect() {}
    });
    const app = render(<App />);
    expect(screen.getByRole("heading", { name: "Crypto strategies" })).toBeDefined();
    expect(screen.getByRole("heading", { name: "Prediction markets" })).toBeDefined();
    expect(screen.getByText(/YES\/NO prices on Kalshi or Polymarket/)).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Browse markets" }));

    await screen.findByTestId("kbot-shell");
    expect(window.location.search).toBe(expected);
    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
    expect(readFirstRunWizardState()).toEqual({
      status: "completed", stepId: "welcome", selectedStarterId: null,
    });
    expect(isFirstWinCelebrateShown()).toBe(false);
    expect(readWorkspaceSetupTourState().status).not.toBe("active");
    expect(writes).toEqual([]);
    app.unmount();
    render(<App />);
    expect(screen.queryByTestId("first-run-wizard")).toBeNull();
  });

  it("lets someone leave the crypto picker and go straight to prediction markets", () => {
    const browse = vi.fn();
    render(<FirstRunWizard onBrowseMarkets={browse} />);
    fireEvent.click(screen.getByRole("button", { name: "Let’s go" }));
    expect(screen.getByText("Step 2 of 5")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Back to welcome" }));
    fireEvent.click(screen.getByRole("button", { name: "Browse markets" }));
    expect(browse).toHaveBeenCalledOnce();
    expect(readFirstRunWizardState().selectedStarterId).toBeNull();
  });

  it("shows the selected market's status if an older run is the default", async () => {
    writeFirstRunWizardState({
      status: "active", stepId: "status", marketVenue: "coinbase",
      selectedStarterId: "starter-dual-ma-crossover",
    });
    const market = { venue: "coinbase", pair: "BTC-USD" };
    const getStatus = vi.fn().mockResolvedValue({ ...market, armed: true, mode: "paper" });
    const getHealth = vi.fn()
      .mockResolvedValueOnce({ venue: "kraken", pair: "XXBTZUSD", armed: true, state: "filled" })
      .mockResolvedValue({ ...market, armed: true, state: "waiting" });
    render(
      <FirstRunWizard
        paperClient={{ getStatus, getHealth } as unknown as PaperClient}
        loadPaperAssumptions={vi.fn().mockRejectedValue(new Error("offline"))}
      />,
    );
    await waitFor(() => expect(getHealth).toHaveBeenCalledWith(market));
    expect(getStatus).toHaveBeenCalledWith(market);
    expect(await screen.findByText("Waiting for the first market check.")).toBeDefined();
    expect(screen.queryByText(/A simulated trade was made/)).toBeNull();
  });
});
