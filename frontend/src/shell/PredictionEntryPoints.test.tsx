import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppHome } from "./AppHome";
import { CommandPalette } from "./CommandPalette";
import { Navigation } from "./Navigation";
import { WorkstationShell } from "./WorkstationShell";

vi.mock("../session", () => ({
  redeemBootstrap: async () => undefined,
  recoverCsrf: async () => true,
  getCsrf: () => "test-csrf",
}));

afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Prediction markets entry points", () => {
  it("keeps a route to the prediction browser beside the crypto starter", () => {
    const navigate = vi.fn();
    render(<AppHome onNavigate={navigate} />);
    expect(screen.getByTestId("app-home-cta-paper")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Browse prediction markets" }));
    expect(navigate).toHaveBeenCalledExactlyOnceWith("markets");
  });

  it("opens the market browser from the header without opening More", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 503 })));
    render(<WorkstationShell paperClient={{
      getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
      pauseEntries: vi.fn(),
      resumeEntries: vi.fn(),
      disarm: vi.fn(),
    }} />);
    const shortcut = screen.getByTestId("kbot-shell-markets");
    fireEvent.click(shortcut);
    expect(window.location.search).toBe("?view=markets");
    expect(shortcut.getAttribute("aria-current")).toBe("page");
    expect(screen.getByTestId("kbot-nav-more").hidden).toBe(true);
    // The market view waits for the loopback session before fetching quotes.
    expect(await screen.findByRole("heading", { level: 1, name: "Markets" })).toBeTruthy();
  });

  it.each(["Kalshi YES/NO", "Polymarket forecast"])("finds the browser for %s", (query) => {
    const onNavigate = vi.fn();
    const onClose = vi.fn();
    render(<CommandPalette open onNavigate={onNavigate} onClose={onClose} />);
    const input = screen.getByLabelText("Command input");
    fireEvent.change(input, { target: { value: query } });
    expect(screen.getByRole("option").textContent).toContain("Browse prediction markets");
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onNavigate).toHaveBeenCalledExactlyOnceWith("markets");
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("lets arrow keys explore the More menu without loading a view", () => {
    const onChange = vi.fn();
    render(<Navigation active="home" onChange={onChange} />);
    const toggle = screen.getByTestId("kbot-nav-more-toggle");
    fireEvent.keyDown(toggle, { key: "ArrowDown" });
    const research = screen.getByRole("button", { name: "Research" });
    expect(document.activeElement).toBe(research);
    fireEvent.keyDown(research, { key: "ArrowDown" });
    const markets = screen.getByRole("button", { name: "Markets" });
    expect(document.activeElement).toBe(markets);
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.click(markets);
    expect(onChange).toHaveBeenCalledExactlyOnceWith("markets");
    expect(document.activeElement).toBe(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });
});
