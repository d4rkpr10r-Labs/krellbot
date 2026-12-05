/**
 * Live panels that are already open follow the shell to a new session
 * (KRELL-SIGNAL-20261010).
 *
 * Deploy's live arm and Operations' live authorization are mounted beside the
 * shell. The shell recovers its session, and the engine it reaches may be
 * another build. Each panel drops what it read in the earlier session, ignores
 * replies still on their way from it, and keeps its controls disabled until
 * both the release and its own read have answered for the new session.
 *
 * The grant panel sits inside an Operations scope whose own read still says
 * live, as Operations' read would right after a reconnect.
 *
 * Fake clients only: no network, no keys, no orders.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import {
  LiveArmConfirm,
  type LiveArmConfirmAuthView,
  type LiveArmConfirmClient,
  type LiveArmConfirmResult,
} from "../features/deployments/LiveArmConfirm";
import { LiveAuthorizationPanel } from "../features/operations/LiveAuthorizationPanel";
import type {
  LiveAuthorizationCommandResult,
  LiveAuthorizationView,
  OperationsClient,
} from "../features/operations/client";
import type { LiveWizardHonesty } from "../features/onboarding/client";
import { recoverCsrf } from "../session";
import { WorkstationShell } from "../shell/WorkstationShell";
import { ReleasePolicyProvider, ReleasePolicyScope } from "./ReleasePolicyProvider";

vi.mock("../session", () => ({
  getCsrf: vi.fn(() => "csrf"),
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

const PAPER_MESSAGE =
  "v0.9.7 is a paper-only release: live order send is disabled regardless of environment, stored keys, or authorization.";
const LIVE_MESSAGE =
  "v0.9.7 allows live trading. Read the risks before your first live arm: https://krellbot.dev/risk";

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
    release_policy_message: paperOnly ? PAPER_MESSAGE : LIVE_MESSAGE,
    live_grant_active: false,
    live_grant: { active: false, expires_at: null, grants: [] },
    live_ready: false,
    live_arm_ui_allowed: false,
    trade_only_required: true,
    license_required_for_exchange: false,
    keys_leave_machine: false,
  };
}

function armAuth(paperOnly: boolean): LiveArmConfirmAuthView {
  return paperOnly
    ? {
        release_policy: "paper_only",
        release_policy_code: "live_disabled_paper_only_release",
        release_policy_message: PAPER_MESSAGE,
        confirmation_required: "LIVE",
      }
    : { release_policy: "live_allowed", release_policy_message: LIVE_MESSAGE, confirmation_required: "LIVE" };
}

function grantView(paperOnly: boolean): LiveAuthorizationView {
  return {
    schema_version: "1",
    authorization: paperOnly
      ? { active: false, expires_at: null, grants: [] }
      : { active: true, expires_at: 1_900_000_000, grants: [{ venue: "kraken", pair: "XXBTZUSD" }] },
    release_policy: paperOnly ? "paper_only" : "live_allowed",
    release_policy_code: paperOnly ? "live_disabled_paper_only_release" : "ok",
    release_policy_message: paperOnly ? PAPER_MESSAGE : LIVE_MESSAGE,
    confirmation_required: "LIVE",
  };
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

type Reads<T> = { mock: Mock<() => Promise<T>>; next: () => { resolve: (value: T) => void } };

/** A read that answers `first` once, then waits on a deferred reply for each later call. */
function reads<T>(first: T): Reads<T> {
  const mock = vi.fn<() => Promise<T>>().mockReturnValueOnce(Promise.resolve(first));
  return {
    mock,
    next: () => {
      const reply = deferred<T>();
      mock.mockReturnValueOnce(reply.promise);
      return reply;
    },
  };
}

function operationsClient(over: Partial<OperationsClient>): OperationsClient {
  return {
    getOperations: vi.fn(),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
    grantLiveAuthorization: vi.fn(),
    revokeLiveAuthorization: vi.fn(),
    ...over,
  };
}

function mount(
  getTrust: () => Promise<LiveWizardHonesty>,
  arm: LiveArmConfirmClient,
  grant: OperationsClient,
): void {
  render(
    <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
      <WorkstationShell />
      <LiveArmConfirm client={arm} />
      <ReleasePolicyScope paperOnly={false}>
        <LiveAuthorizationPanel client={grant} />
      </ReleasePolicyScope>
    </ReleasePolicyProvider>,
  );
}

function control(testId: string): HTMLInputElement | HTMLButtonElement | HTMLSelectElement {
  return screen.getByTestId(testId) as HTMLInputElement | HTMLButtonElement | HTMLSelectElement;
}

const ARM_CONTROLS = [
  "live-arm-confirm-venue",
  "live-arm-confirm-revision",
  "live-arm-confirm-live",
  "live-arm-confirm-submit",
];
const GRANT_CONTROLS = [
  "ops-live-auth-venue",
  "ops-live-auth-pair",
  "ops-live-auth-hours",
  "ops-live-auth-confirm",
  "ops-live-auth-grant",
  "ops-live-auth-revoke",
];

function expectAllDisabled(): void {
  for (const id of [...ARM_CONTROLS, ...GRANT_CONTROLS]) {
    expect(control(id).disabled, id).toBe(true);
  }
}

/** Before its read answers for the new session, the grant panel shows no form at all. */
function expectArmDisabledAndNoGrantForm(): void {
  for (const id of ARM_CONTROLS) {
    expect(control(id).disabled, id).toBe(true);
  }
  expect(screen.queryByTestId("ops-live-auth-form")).toBeNull();
}

function type(testId: string, value: string): void {
  fireEvent.change(screen.getByTestId(testId), { target: { value } });
}

/** Both panels on the live-capable engine, with both forms filled in. */
async function openOnLiveEngine(): Promise<void> {
  await screen.findByTestId("app-home-session-failure");
  await waitFor(() => expect(screen.queryByTestId("live-arm-confirm-live-risk")).not.toBeNull());
  await waitFor(() => expect(screen.queryByTestId("ops-live-auth-live-risk")).not.toBeNull());
  expect(screen.getByTestId("ops-live-auth-status").textContent).toMatch(/^Authorized: kraken XXBTZUSD/);
  type("live-arm-confirm-revision", "rev-1");
  type("live-arm-confirm-live", "LIVE");
  type("ops-live-auth-confirm", "LIVE");
  await waitFor(() => expect(control("live-arm-confirm-submit").disabled).toBe(false));
  expect(control("ops-live-auth-grant").disabled).toBe(false);
  expect(control("ops-live-auth-revoke").disabled).toBe(false);
}

async function reconnect(): Promise<void> {
  fireEvent.click(screen.getByTestId("app-home-recover-session"));
  await waitFor(() => expect(screen.queryByTestId("app-home-session-failure")).toBeNull());
}

function expectNoLiveAnswer(): void {
  expect(screen.queryByTestId("live-arm-confirm-live-risk")).toBeNull();
  expect(screen.queryByTestId("ops-live-auth-live-risk")).toBeNull();
  expect(screen.queryByText(/^Authorized:/)).toBeNull();
  expect(screen.queryByTestId("live-arm-confirm-result")).toBeNull();
  expect(screen.queryByTestId("ops-live-auth-feedback")).toBeNull();
}

describe("live panels open across a reconnect to a paper-only engine", () => {
  it("drop the live answer at once and keep every control disabled until the new engine answers", async () => {
    vi.mocked(recoverCsrf).mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const afterTrust = deferred<LiveWizardHonesty>();
    const getTrust = vi.fn().mockResolvedValueOnce(trust(false)).mockReturnValueOnce(afterTrust.promise);
    const armReads = reads(armAuth(false));
    const grantReads = reads(grantView(false));
    const armLive = vi.fn();
    const grant = operationsClient({ getLiveAuthorization: grantReads.mock });
    mount(getTrust, { getLiveAuthorization: armReads.mock, armLive }, grant);
    await openOnLiveEngine();
    const armAfter = armReads.next();
    const grantAfter = grantReads.next();

    await reconnect();

    // The old engine's disclosure, authorization and typed LIVE are gone.
    expectNoLiveAnswer();
    expect(screen.getByTestId("live-arm-confirm-unverified")).toBeDefined();
    expect(screen.getByTestId("ops-live-auth-unverified")).toBeDefined();
    expect(control("live-arm-confirm-live").value).toBe("");
    expectArmDisabledAndNoGrantForm();
    await waitFor(() => expect(armReads.mock).toHaveBeenCalledTimes(2));
    expect(grantReads.mock).toHaveBeenCalledTimes(2);

    // A submit that bypasses the disabled button is refused by the handler too.
    type("live-arm-confirm-live", "LIVE");
    fireEvent.submit(screen.getByTestId("live-arm-confirm-submit").closest("form")!);
    expect(armLive).not.toHaveBeenCalled();

    // The panels' own reads answer for the new session before the release does.
    await act(async () => {
      armAfter.resolve(armAuth(true));
      grantAfter.resolve(grantView(true));
    });
    expect(screen.getByTestId("live-arm-confirm-unverified")).toBeDefined();
    expect(screen.getByTestId("ops-live-auth-unverified")).toBeDefined();
    expect(screen.queryByTestId("live-arm-confirm-paper-only")).toBeNull();
    expect(screen.queryByTestId("ops-live-auth-paper-only")).toBeNull();
    // The grant form is back, with the typed LIVE gone and every control disabled.
    expect(control("ops-live-auth-confirm").value).toBe("");
    expectAllDisabled();

    await act(async () => {
      afterTrust.resolve(trust(true));
    });
    expect(screen.getByTestId("live-arm-confirm-paper-only-reason").textContent).toBe(PAPER_MESSAGE);
    expect(screen.getByTestId("ops-live-auth-paper-only-reason").textContent).toBe(PAPER_MESSAGE);
    expect(screen.queryByTestId("live-arm-confirm-unverified")).toBeNull();
    expect(screen.queryByTestId("ops-live-auth-unverified")).toBeNull();
    expectNoLiveAnswer();
    expectAllDisabled();
    expect(armLive).not.toHaveBeenCalled();
    expect(grant.grantLiveAuthorization).not.toHaveBeenCalled();
    expect(grant.revokeLiveAuthorization).not.toHaveBeenCalled();
  });

  it("ignore an arm and a grant from the earlier session that succeed after the reconnect", async () => {
    vi.mocked(recoverCsrf).mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const getTrust = vi.fn().mockResolvedValueOnce(trust(false)).mockResolvedValueOnce(trust(true));
    const armReads = reads(armAuth(false));
    const grantReads = reads(grantView(false));
    const oldArm = deferred<LiveArmConfirmResult>();
    const oldGrant = deferred<LiveAuthorizationCommandResult>();
    const armLive = vi.fn().mockReturnValueOnce(oldArm.promise);
    const grant = operationsClient({
      getLiveAuthorization: grantReads.mock,
      grantLiveAuthorization: vi.fn().mockReturnValueOnce(oldGrant.promise),
    });
    mount(getTrust, { getLiveAuthorization: armReads.mock, armLive }, grant);
    await openOnLiveEngine();

    fireEvent.click(screen.getByTestId("live-arm-confirm-submit"));
    fireEvent.click(screen.getByTestId("ops-live-auth-grant"));
    expect(armLive).toHaveBeenCalledTimes(1);
    expect(grant.grantLiveAuthorization).toHaveBeenCalledTimes(1);
    const armAfter = armReads.next();
    const grantAfter = grantReads.next();

    await reconnect();
    await act(async () => {
      armAfter.resolve(armAuth(true));
      grantAfter.resolve(grantView(true));
    });
    await waitFor(() => expect(screen.queryByTestId("live-arm-confirm-paper-only")).not.toBeNull());
    expect(screen.getByTestId("ops-live-auth-paper-only")).toBeDefined();

    // The earlier engine accepts both, after the shell has left it.
    await act(async () => {
      oldArm.resolve({ ok: true, code: "live_armed", message: "Armed live on kraken.", venue: "kraken" });
      oldGrant.resolve({ ok: true, code: "ok", message: "Live authorization granted." });
    });

    expectNoLiveAnswer();
    expect(screen.queryByText(/Armed live on kraken\./)).toBeNull();
    expect(screen.queryByText(/Live authorization granted\./)).toBeNull();
    expect(screen.getByTestId("live-arm-confirm-paper-only")).toBeDefined();
    expect(screen.getByTestId("ops-live-auth-paper-only")).toBeDefined();
    expectAllDisabled();
    // The late grant does not read the authorization again for the old session.
    expect(grantReads.mock).toHaveBeenCalledTimes(2);
    expect(armLive).toHaveBeenCalledTimes(1);
    expect(grant.grantLiveAuthorization).toHaveBeenCalledTimes(1);
    // Nothing is left pending: both panels can read again.
    expect(control("live-arm-confirm-refresh").disabled).toBe(false);
    expect(control("ops-live-auth-refresh").disabled).toBe(false);
  });

  it("ignore a live read from the earlier session that lands after the new engine answered", async () => {
    vi.mocked(recoverCsrf).mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const getTrust = vi.fn().mockResolvedValueOnce(trust(false)).mockResolvedValueOnce(trust(true));
    const armReads = reads(armAuth(false));
    const grantReads = reads(grantView(false));
    const grant = operationsClient({ getLiveAuthorization: grantReads.mock });
    mount(getTrust, { getLiveAuthorization: armReads.mock, armLive: vi.fn() }, grant);
    await openOnLiveEngine();

    // Each panel reads again on the earlier session; the answers are slow.
    const armOld = armReads.next();
    const grantOld = grantReads.next();
    fireEvent.click(screen.getByTestId("live-arm-confirm-refresh"));
    fireEvent.click(screen.getByTestId("ops-live-auth-refresh"));
    await waitFor(() => expect(armReads.mock).toHaveBeenCalledTimes(2));
    expect(grantReads.mock).toHaveBeenCalledTimes(2);
    const armAfter = armReads.next();
    const grantAfter = grantReads.next();

    await reconnect();
    await act(async () => {
      armAfter.resolve(armAuth(true));
      grantAfter.resolve(grantView(true));
    });
    await waitFor(() => expect(screen.queryByTestId("live-arm-confirm-paper-only")).not.toBeNull());

    await act(async () => {
      armOld.resolve(armAuth(false));
      grantOld.resolve(grantView(false));
    });

    expectNoLiveAnswer();
    expect(screen.getByTestId("live-arm-confirm-paper-only")).toBeDefined();
    expect(screen.getByTestId("ops-live-auth-paper-only")).toBeDefined();
    expectAllDisabled();
  });
});

describe("live panels open across a reconnect to a live-capable engine", () => {
  it("keep their controls disabled while the release has answered but their own reads have not", async () => {
    vi.mocked(recoverCsrf).mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const getTrust = vi.fn().mockResolvedValueOnce(trust(false)).mockResolvedValueOnce(trust(false));
    const armReads = reads(armAuth(false));
    const grantReads = reads(grantView(false));
    const grant = operationsClient({ getLiveAuthorization: grantReads.mock });
    mount(getTrust, { getLiveAuthorization: armReads.mock, armLive: vi.fn() }, grant);
    await openOnLiveEngine();
    const armAfter = armReads.next();
    const grantAfter = grantReads.next();

    // The release answers for the new session first; the panels' reads have not.
    await reconnect();
    await waitFor(() => expect(getTrust).toHaveBeenCalledTimes(2));
    await act(async () => undefined);
    expect(screen.queryByTestId("live-arm-confirm-unverified")).toBeNull();
    expectNoLiveAnswer();
    expectArmDisabledAndNoGrantForm();

    await act(async () => {
      armAfter.resolve(armAuth(false));
      grantAfter.resolve(grantView(false));
    });
    expect(screen.getByTestId("live-arm-confirm-live-risk")).toBeDefined();
    expect(screen.getByTestId("ops-live-auth-live-risk")).toBeDefined();
    // The typed LIVE went with the old session; typed again, it counts.
    expect(control("live-arm-confirm-live").value).toBe("");
    expect(control("ops-live-auth-confirm").value).toBe("");
    expect(control("live-arm-confirm-submit").disabled).toBe(true);
    expect(control("ops-live-auth-grant").disabled).toBe(true);
    type("live-arm-confirm-live", "LIVE");
    type("ops-live-auth-confirm", "LIVE");
    expect(control("live-arm-confirm-submit").disabled).toBe(false);
    expect(control("ops-live-auth-grant").disabled).toBe(false);
    expect(control("ops-live-auth-revoke").disabled).toBe(false);
  });

  it("keep their controls disabled while their own reads say live but the release has not answered", async () => {
    vi.mocked(recoverCsrf).mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const afterTrust = deferred<LiveWizardHonesty>();
    const getTrust = vi.fn().mockResolvedValueOnce(trust(false)).mockReturnValueOnce(afterTrust.promise);
    const armReads = reads(armAuth(false));
    const grantReads = reads(grantView(false));
    const grant = operationsClient({ getLiveAuthorization: grantReads.mock });
    mount(getTrust, { getLiveAuthorization: armReads.mock, armLive: vi.fn() }, grant);
    await openOnLiveEngine();
    const armAfter = armReads.next();
    const grantAfter = grantReads.next();

    // The panels' own reads answer live for the new session; the release read has not.
    await reconnect();
    await act(async () => {
      armAfter.resolve(armAuth(false));
      grantAfter.resolve(grantView(false));
    });
    expect(screen.getByTestId("live-arm-confirm-unverified")).toBeDefined();
    expect(screen.getByTestId("ops-live-auth-unverified")).toBeDefined();
    expect(screen.queryByTestId("live-arm-confirm-live-risk")).toBeNull();
    expect(screen.queryByTestId("ops-live-auth-live-risk")).toBeNull();
    expectAllDisabled();

    await act(async () => {
      afterTrust.resolve(trust(false));
    });
    expect(screen.queryByTestId("live-arm-confirm-unverified")).toBeNull();
    expect(screen.getByTestId("live-arm-confirm-live-risk")).toBeDefined();
    expect(screen.getByTestId("ops-live-auth-live-risk")).toBeDefined();
    type("live-arm-confirm-live", "LIVE");
    type("ops-live-auth-confirm", "LIVE");
    expect(control("live-arm-confirm-submit").disabled).toBe(false);
    expect(control("ops-live-auth-grant").disabled).toBe(false);
  });
});
