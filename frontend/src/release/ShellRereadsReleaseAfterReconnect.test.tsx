/**
 * A mounted shell that recovers its session reads the release flag again
 * (KRELL-SIGNAL-20261010).
 *
 * The engine it reaches after the recovery may be another build. The shell
 * drops the earlier read, ignores an answer still on its way from the earlier
 * session, and until the new engine answers claims neither posture.
 *
 * Fake clients only: no network, no keys, no orders.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { JSX } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LiveWizardHonesty } from "../features/onboarding/client";
import { recoverCsrf } from "../session";
import { WorkstationShell } from "../shell/WorkstationShell";
import { ReleasePolicyProvider, useReleaseCopy, useReleasePolicy } from "./ReleasePolicyProvider";

vi.mock("../session", () => ({
  recoverCsrf: vi.fn(),
  issueReconnectToken: vi.fn(),
  redeemReconnectToken: vi.fn(),
  redeemBootstrap: vi.fn(),
}));

afterEach(() => {
  cleanup();
  document.head.innerHTML = "";
  window.localStorage.clear();
  vi.resetAllMocks();
  vi.restoreAllMocks();
});

const PAPER_ONLY = /(?<![\w-])paper[- ]only(?![\w-])/i;
const UNVERIFIED = /until Krellbot confirms what this release allows/;
const LIVE_DEPLOY_SUB = "Live readiness preflight, active guardrails, and typed LIVE arm confirmation.";

function trust(paperOnly: boolean): LiveWizardHonesty {
  return {
    schema_version: "1",
    trust: {
      home: "/tmp/krellbot-home",
      home_mode: "0o700",
      home_mode_ok: true,
      keychain_backend: "FakeKeyring",
      keychain_ok: true,
      posture_ok: true,
      posture_warning: null,
      bind: "127.0.0.1",
      live_arm_ui_allowed: false,
      trade_only_required: true,
    },
    paper_only_release: paperOnly,
    release_policy: paperOnly ? "paper_only" : "live_allowed",
    release_policy_code: paperOnly ? "live_disabled_paper_only_release" : "ok",
    release_policy_message: paperOnly
      ? "v0.9.7 is a paper-only release: live order send is disabled regardless of environment, stored keys, or authorization."
      : "v0.9.7 allows live trading. Read the risks before your first live arm: https://krellbot.dev/risk",
    live_grant_active: false,
    live_grant: { active: false, expires_at: null, grants: [] },
    live_ready: false,
    live_arm_ui_allowed: false,
    trade_only_required: true,
    license_required_for_exchange: false,
    keys_leave_machine: false,
  };
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

/** The release-wide copy and the fail-closed flag, as every screen gets them. */
function Probe(): JSX.Element {
  const { paperOnly } = useReleasePolicy();
  return (
    <>
      <p data-testid="release-probe">{useReleaseCopy().deployPageSub}</p>
      <p data-testid="release-probe-paper-only">{String(paperOnly)}</p>
    </>
  );
}

function probe(): string {
  return screen.getByTestId("release-probe").textContent ?? "";
}

function mountShell(getTrust: () => Promise<LiveWizardHonesty>): void {
  render(
    <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
      <WorkstationShell />
      <Probe />
    </ReleasePolicyProvider>,
  );
}

describe("a mounted shell that recovers its session", () => {
  it("follows the release flag of the engine it reconnected to", async () => {
    // The shell's own session fails at mount, then recovers.
    vi.mocked(recoverCsrf).mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const afterReconnect = deferred<LiveWizardHonesty>();
    const getTrust = vi
      .fn()
      .mockResolvedValueOnce(trust(true))
      .mockReturnValueOnce(afterReconnect.promise);
    mountShell(getTrust);
    await screen.findByTestId("app-home-session-failure");
    await waitFor(() => expect(getTrust).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(probe()).toMatch(PAPER_ONLY));

    fireEvent.click(screen.getByTestId("app-home-recover-session"));

    await waitFor(() => expect(screen.queryByTestId("app-home-session-failure")).toBeNull());
    expect(getTrust).toHaveBeenCalledTimes(2);
    expect(probe()).toMatch(UNVERIFIED);
    expect(probe()).not.toMatch(PAPER_ONLY);
    expect(screen.getByTestId("release-probe-paper-only").textContent).toBe("true");

    await act(async () => {
      afterReconnect.resolve(trust(false));
    });
    expect(probe()).toBe(LIVE_DEPLOY_SUB);
    expect(screen.getByTestId("release-probe-paper-only").textContent).toBe("false");
    expect(document.querySelector(".app-home__purpose")?.textContent).toBe(
      "Start a free strategy with pretend money.",
    );
  });

  it("ignores an answer from the earlier session that lands after the recovery", async () => {
    vi.mocked(recoverCsrf).mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const earlier = deferred<LiveWizardHonesty>();
    const afterReconnect = deferred<LiveWizardHonesty>();
    const getTrust = vi
      .fn()
      .mockReturnValueOnce(earlier.promise)
      .mockReturnValueOnce(afterReconnect.promise);
    mountShell(getTrust);
    await screen.findByTestId("app-home-session-failure");
    await waitFor(() => expect(getTrust).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByTestId("app-home-recover-session"));
    await waitFor(() => expect(getTrust).toHaveBeenCalledTimes(2));

    // The earlier engine said live; that answer no longer counts.
    await act(async () => {
      earlier.resolve(trust(false));
    });
    expect(probe()).toMatch(UNVERIFIED);
    expect(screen.getByTestId("release-probe-paper-only").textContent).toBe("true");

    await act(async () => {
      afterReconnect.resolve(trust(true));
    });
    expect(probe()).toMatch(PAPER_ONLY);
    expect(document.querySelector(".app-home__purpose")?.textContent).toBe(
      "Start a free strategy with pretend money. Live trading stays off in this release.",
    );
  });
});
