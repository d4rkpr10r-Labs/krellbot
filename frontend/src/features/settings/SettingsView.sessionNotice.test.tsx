/**
 * Settings → This computer says why the session failed, the way Home and the
 * first screen do (KRELL-SIGNAL-20261010).
 *
 * - No session for this browser: the shared notice, with no retry, since
 *   none can work, and both routes back: quit Krellbot first and start it
 *   again, or paste a reconnect token from a browser that is still connected.
 * - Krellbot not answering: the shared notice with its one retry.
 * - Unclassified (no probe answer, or a page off loopback): the card
 *   Settings always showed, with its Recover and its token field.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { VersionClient } from "../../api/version";
import type { LoopbackSessionProblem } from "../../loopbackSession";
import type { KeysClient } from "../keys/client";
import type { TrustClient } from "../onboarding/client";
import type { PacksClient } from "../packs/client";
import type { ReferralClient } from "../referral/client";
import { SettingsView } from "./SettingsView";

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

const QUIT_THEN_START =
  "Quit Krellbot first: press Ctrl+C in the window where it is running, or close that window. " +
  "Then start Krellbot again and use the page it opens or the address it prints.";

function renderComputer(problem: LoopbackSessionProblem | undefined) {
  const recover = vi.fn(async () => ({ ok: false, error: "recovery refused" }));
  const redeem = vi.fn(async () => ({ ok: true }));
  const keysClient = {
    getStatus: vi.fn(() => new Promise(() => undefined)),
    probeAndStore: vi.fn(),
    remove: vi.fn(),
  } as unknown as KeysClient;
  const trustClient = { getTrust: vi.fn(() => new Promise(() => undefined)) } as unknown as TrustClient;
  const referralClient = {
    getStatus: vi.fn(() => new Promise(() => undefined)),
    attribute: vi.fn(),
  } as unknown as ReferralClient;
  const versionClient = { getVersion: vi.fn(() => new Promise(() => undefined)) } as unknown as VersionClient;
  const packsClient = {
    getTelemetryConsent: vi.fn(() => new Promise(() => undefined)),
    setTelemetryConsent: vi.fn(),
  } as unknown as Pick<PacksClient, "getTelemetryConsent" | "setTelemetryConsent">;
  render(
    <SettingsView
      section="computer"
      onSectionChange={() => {}}
      onNavigate={() => {}}
      sessionFailed
      sessionProblem={problem}
      onRecoverSession={recover}
      onRedeemReconnect={redeem}
      keysClient={keysClient}
      trustClient={trustClient}
      referralClient={referralClient}
      versionClient={versionClient}
      packsClient={packsClient}
    />,
  );
  const card = screen.getByTestId("settings-session-failure");
  return { card, recover, redeem };
}

describe("Settings → This computer with no session for this browser", () => {
  it("shows the shared notice with both routes back and no retry", () => {
    const { card, recover } = renderComputer("no_session");

    expect(card.getAttribute("role")).toBe("alert");
    const notice = within(card).getByTestId("local-session-notice");
    expect(notice.getAttribute("data-session-problem")).toBe("no_session");
    expect(notice.textContent).toContain("This browser is not connected to Krellbot.");
    expect(notice.textContent).toContain(
      "Krellbot is running at this address, and your strategies and paper runs are kept.",
    );
    expect(within(card).getByTestId("local-session-notice-relaunch").textContent).toBe(QUIT_THEN_START);
    expect(within(card).getByTestId("local-session-notice-reconnect").textContent).toBe(
      "Or, in a browser that is still connected, open Settings → This computer, choose Show reconnect code, and paste the token here.",
    );

    expect(within(card).queryByRole("button", { name: /recover the local session/i })).toBeNull();
    expect(screen.queryByTestId("settings-recover-session")).toBeNull();
    expect(screen.queryByTestId("app-home-recover-session")).toBeNull();
    expect(card.textContent).not.toMatch(/local session could not start/i);
    expect(recover).not.toHaveBeenCalled();
  });

  it("keeps a reconnect token field that redeems what is pasted", async () => {
    const { card, redeem } = renderComputer("no_session");

    const paste = within(card).getByTestId("app-home-reconnect-paste");
    fireEvent.change(within(paste).getByLabelText("Reconnect token"), {
      target: { value: "  tok-from-other-browser  " },
    });
    fireEvent.click(within(paste).getByRole("button", { name: "Join with reconnect token" }));

    await waitFor(() => expect(redeem).toHaveBeenCalledWith("tok-from-other-browser"));
    expect(screen.queryByTestId("settings-reconnect-paste")).toBeNull();
  });
});

describe("Settings → This computer when Krellbot is not answering", () => {
  it("shows the shared notice with its one retry and no token field", async () => {
    const { card, recover } = renderComputer("unreachable");

    expect(within(card).getByTestId("local-session-notice").getAttribute("data-session-problem")).toBe(
      "unreachable",
    );
    expect(within(card).getByTestId("local-session-notice-relaunch").textContent).toBe(
      "If it is still open, quit it first: press Ctrl+C in the window where it is running, or close " +
        "that window. Then start Krellbot again and use the page it opens or the address it prints.",
    );
    expect(within(card).queryByTestId("app-home-reconnect-paste")).toBeNull();
    const retries = within(card).getAllByRole("button", { name: /recover the local session/i });
    expect(retries).toHaveLength(1);
    fireEvent.click(retries[0]!);
    await waitFor(() => expect(recover).toHaveBeenCalledTimes(1));
  });
});

describe("Settings → This computer with an unclassified failure", () => {
  it("keeps the card it always showed, with Recover and the token field", async () => {
    const { card, recover } = renderComputer(undefined);

    expect(within(card).queryByTestId("local-session-notice")).toBeNull();
    expect(card.textContent).toContain(
      "The local session could not start. Recover the existing session or paste a reconnect token from an active browser on this computer.",
    );
    expect(within(card).getByTestId("settings-reconnect-paste")).toBeDefined();
    fireEvent.click(within(card).getByTestId("settings-recover-session"));
    await waitFor(() => expect(recover).toHaveBeenCalledTimes(1));
  });
});
