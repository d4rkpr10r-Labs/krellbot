/**
 * Home's session-failure panel says what is wrong and offers only what can
 * work (KRELL-SIGNAL-20261010).
 *
 * - No session (Krellbot answers, this browser has none): this browser is
 *   not connected, strategies and paper runs are kept, and two routes:
 *   quit Krellbot first and start it again, or paste a reconnect token from a
 *   browser that is still connected. No retry, because none can work.
 * - Not answering: Krellbot may have been closed; one retry, and the route to
 *   quit it first if it is still open, then start it again. No token field,
 *   because nothing answers it.
 * - The routes hold however Krellbot runs (a launcher's window, or a tunnel
 *   to another machine): never "on this computer", never a promised new tab.
 * - While the session has failed, Home does not pitch starting a strategy
 *   as if nothing exists.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LoopbackSessionProblem } from "../loopbackSession";
import { AppHome } from "./AppHome";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderFailed(problem: LoopbackSessionProblem | undefined) {
  const recover = vi.fn(async () => ({ ok: false, error: "recovery refused" }));
  const redeem = vi.fn(async () => ({ ok: true }));
  render(
    <AppHome
      onNavigate={() => {}}
      sessionFailed
      sessionProblem={problem}
      onRecoverSession={recover}
      onRedeemReconnect={redeem}
      onReplaySetupTour={() => {}}
    />,
  );
  const panel = screen.getByTestId("app-home-session-failure");
  return { panel, recover, redeem };
}

describe("Home with no session for this browser", () => {
  it("says this browser is not connected and that strategies and paper runs are kept", () => {
    const { panel } = renderFailed("no_session");
    expect(panel.getAttribute("role")).toBe("alert");
    const text = panel.textContent ?? "";
    expect(text).toContain("This browser is not connected to Krellbot.");
    expect(text).toContain("Krellbot is running at this address, and your strategies and paper runs are kept.");
    expect(text).not.toMatch(/local session could not start/i);
  });

  it("names both routes back: quitting Krellbot and starting it again, and a reconnect token from Settings", () => {
    const { panel } = renderFailed("no_session");
    expect(within(panel).getByTestId("local-session-notice-relaunch").textContent).toBe(
      "Quit Krellbot first: press Ctrl+C in the window where it is running, or close that window. " +
        "Then start Krellbot again and use the page it opens or the address it prints.",
    );
    expect(panel.textContent).not.toMatch(/on this computer|new tab/i);
    expect(within(panel).getByTestId("local-session-notice-reconnect").textContent).toBe(
      "Or, in a browser that is still connected, open Settings → This computer, choose Show reconnect code, and paste the token here.",
    );
  });

  it("offers no retry that cannot work", () => {
    const { panel, recover } = renderFailed("no_session");
    expect(within(panel).queryByRole("button", { name: /recover the local session/i })).toBeNull();
    expect(screen.queryByTestId("app-home-recover-session")).toBeNull();
    expect(panel.textContent).not.toMatch(/again to retry/i);
    expect(recover).not.toHaveBeenCalled();
  });

  it("keeps the reconnect token field and redeems what is pasted", async () => {
    const { panel, redeem } = renderFailed("no_session");
    const paste = within(panel).getByTestId("app-home-reconnect-paste");
    expect(within(paste).getByLabelText("Reconnect token")).toBe(
      within(paste).getByTestId("app-home-reconnect-token-input"),
    );
    fireEvent.change(within(paste).getByTestId("app-home-reconnect-token-input"), {
      target: { value: "  tok-from-settings  " },
    });
    fireEvent.click(within(paste).getByRole("button", { name: "Join with reconnect token" }));
    await waitFor(() => expect(redeem).toHaveBeenCalledWith("tok-from-settings"));
  });

  it("shows why a pasted token was refused", async () => {
    const redeem = vi.fn(async () => ({ ok: false, error: "reconnect redeem failed: 403" }));
    render(<AppHome onNavigate={() => {}} sessionFailed sessionProblem="no_session" onRedeemReconnect={redeem} />);
    fireEvent.change(screen.getByTestId("app-home-reconnect-token-input"), { target: { value: "tok-old" } });
    fireEvent.click(screen.getByTestId("app-home-reconnect-redeem"));
    expect((await screen.findByTestId("app-home-reconnect-paste-error")).textContent).toBe(
      "reconnect redeem failed: 403",
    );
  });
});

describe("Home when Krellbot is not answering", () => {
  it("says Krellbot is not answering at this address and may have been closed", () => {
    const { panel } = renderFailed("unreachable");
    const text = panel.textContent ?? "";
    expect(text).toContain("Krellbot is not answering at this address.");
    expect(text).toContain("It may have been closed.");
    expect(within(panel).getByTestId("local-session-notice-relaunch").textContent).toBe(
      "If it is still open, quit it first: press Ctrl+C in the window where it is running, or close " +
        "that window. Then start Krellbot again and use the page it opens or the address it prints.",
    );
    expect(text).not.toMatch(/on this computer|new tab/i);
  });

  it("offers one retry, which calls the existing recovery", async () => {
    const { panel, recover } = renderFailed("unreachable");
    const retries = within(panel).getAllByRole("button", { name: /recover the local session/i });
    expect(retries).toHaveLength(1);
    expect(retries[0]).toBe(screen.getByTestId("app-home-recover-session"));
    fireEvent.click(retries[0]!);
    await waitFor(() => expect(recover).toHaveBeenCalledTimes(1));
    expect((await screen.findByTestId("apphome-recover-error")).textContent).toBe(
      "Recovery failed: recovery refused",
    );
  });

  it("offers no reconnect token field, which nothing could answer", () => {
    const { panel } = renderFailed("unreachable");
    expect(within(panel).queryByTestId("app-home-reconnect-paste")).toBeNull();
    expect(within(panel).queryByTestId("local-session-notice-reconnect")).toBeNull();
  });
});

describe("Home does not pitch a new strategy while the session has failed", () => {
  it.each<LoopbackSessionProblem | undefined>(["no_session", "unreachable", undefined])(
    "hides the start pitch and its controls (%s)",
    (problem) => {
      renderFailed(problem);
      const home = screen.getByTestId("app-home");
      expect(home.textContent).not.toMatch(/Start a free strategy with pretend money/i);
      expect(screen.queryByTestId("app-home-cta-paper")).toBeNull();
      expect(screen.queryByText("Start with a free paper strategy")).toBeNull();
      expect(screen.queryByTestId("app-home-cta-try-another")).toBeNull();
      expect(screen.queryByTestId("app-home-cta-packs")).toBeNull();
      expect(screen.queryByTestId("workspace-setup-tour-replay")).toBeNull();
      expect(screen.getByRole("heading", { level: 1, name: /paper trading on this computer/i })).toBeDefined();
    },
  );

  it("keeps the pitch while the session is only starting or is up", () => {
    const { rerender } = render(<AppHome onNavigate={() => {}} sessionPending />);
    expect(screen.getByTestId("app-home-cta-paper").textContent).toBe("Start with a free paper strategy");
    expect(screen.getByText(/Start a free strategy with pretend money/i)).toBeDefined();
    rerender(<AppHome onNavigate={() => {}} />);
    expect(screen.getByTestId("app-home-cta-paper").textContent).toBe("Start with a free paper strategy");
  });
});
