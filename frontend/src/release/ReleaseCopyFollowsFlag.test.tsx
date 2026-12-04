/**
 * Release copy follows the engine's live flag (KRELL-SIGNAL-20261010).
 *
 * While the engine says paper-only (and wherever it has not said yet) the
 * screens keep today's copy. Once an engine answer says the release allows
 * live trading, no screen says paper-only, and the live risk disclosure with
 * the link to the site's risk page shows before the first live arm.
 *
 * Fake clients only: no network, no keys, no orders.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { JSX, ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LiveArmConfirm, type LiveArmConfirmClient } from "../features/deployments/LiveArmConfirm";
import { LiveGuardrails, type LiveGuardrailsView } from "../features/deployments/LiveGuardrails";
import { LivePreflight } from "../features/deployments/LivePreflight";
import type { KeysClient, KeysStatus } from "../features/keys/client";
import { KeysOnboardingPanel } from "../features/keys/KeysOnboardingPanel";
import {
  honestWizardStatusSentence,
  type WizardStatusPhase,
} from "../features/onboarding/FirstRunWizard";
import type { LiveWizardHonesty, TrustClient } from "../features/onboarding/client";
import { LiveWizardPanel } from "../features/onboarding/LiveWizardPanel";
import type {
  LiveAuthorizationView,
  OperationsClient,
  OperationsViewModel,
} from "../features/operations/client";
import { DeploymentHistory } from "../features/operations/DeploymentHistory";
import { HomeRestorePanel } from "../features/operations/HomeRestorePanel";
import { LiveAuthorizationPanel } from "../features/operations/LiveAuthorizationPanel";
import { OperationsView } from "../features/operations/OperationsView";
import { SchedulerPanel } from "../features/operations/SchedulerPanel";
import { AgentsSection } from "../features/settings/AgentsSection";
import { AboutPanel } from "../shell/AboutPanel";
import { ReleasePolicyProvider, ReleasePolicyScope, useReleaseCopy } from "./ReleasePolicyProvider";
import { LIVE_RISK_URL } from "./releaseCopy";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

const PAPER_ONLY = /(?<![\w-])paper[- ]only(?![\w-])/i;

/** Facts about one venue or one run, true in any release. */
const KEPT_FACTS = [
  "Binance is paper-only",
  "Paper only: not qualified for live trading",
  "Spot paper only",
];

const ENGINE_LIVE_MESSAGE =
  "v0.9.7 allows live trading. A live arm places real orders on your own exchange account with your own trade-only key, and it can lose money. Krellbot never holds your funds or a key that can withdraw. Read the risks before your first live arm: https://krellbot.dev/risk";

const ENGINE_PAPER_MESSAGE =
  "v0.9.7 is a paper-only release: live order send is disabled regardless of environment, stored keys, or authorization.";

function claims(element: Element): string {
  let text = element.textContent ?? "";
  for (const fact of KEPT_FACTS) text = text.split(fact).join(" ");
  return text;
}

function expectNoPaperOnly(element: Element): void {
  const text = claims(element);
  expect(text, text).not.toMatch(PAPER_ONLY);
  expect(text).not.toMatch(/live trading unavailable/i);
  expect(text).not.toMatch(/\bthis release\b(?! allows live trading)/i);
}

function Live({ children }: { children: ReactNode }): JSX.Element {
  return <ReleasePolicyScope paperOnly={false}>{children}</ReleasePolicyScope>;
}

function keysClient(): KeysClient {
  const status: KeysStatus = {
    schema_version: "1",
    venue: "kraken",
    present: false,
    corrupt: false,
    message: "no key stored",
    backend_label: null,
    balances: null,
    balances_available: false,
  };
  return {
    getStatus: vi.fn().mockResolvedValue(status),
    probeAndStore: vi.fn(),
    remove: vi.fn(),
  };
}

function trust(over: Partial<LiveWizardHonesty> = {}): LiveWizardHonesty {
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
    paper_only_release: false,
    release_policy: "live_allowed",
    release_policy_code: "ok",
    release_policy_message: ENGINE_LIVE_MESSAGE,
    live_grant_active: false,
    live_grant: { active: false, expires_at: null, grants: [] },
    live_ready: false,
    live_arm_ui_allowed: false,
    trade_only_required: true,
    license_required_for_exchange: false,
    keys_leave_machine: false,
    ...over,
  };
}

function liveAuthorization(over: Partial<LiveAuthorizationView> = {}): LiveAuthorizationView {
  return {
    schema_version: "1",
    authorization: { active: false, expires_at: null, grants: [] },
    release_policy: "live_allowed",
    release_policy_code: "ok",
    release_policy_message: ENGINE_LIVE_MESSAGE,
    confirmation_required: "LIVE",
    ...over,
  };
}

function operationsView(releasePolicy: "paper_only" | "live_allowed"): OperationsViewModel {
  return {
    schema_version: "1",
    live: {
      schema_version: "1",
      live_enabled: false,
      authorized: [],
      release_policy: releasePolicy,
      kill_switch: { engaged: false, reason: null, engaged_at: null },
      promotion_available: false,
      promotion_code: "live_promotion_owner_deferred",
    },
    deployments: [],
    alerts: [],
  };
}

const SCHEDULER = { schema_version: "1", installed: false, enabled: false, last_error: null };

function operationsClient(view: OperationsViewModel, over: Partial<OperationsClient> = {}): OperationsClient {
  return {
    getOperations: vi.fn().mockResolvedValue(view),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
    listDeploymentRecords: vi.fn().mockResolvedValue([]),
    getLiveAuthorization: vi.fn().mockResolvedValue(
      liveAuthorization(
        view.live.release_policy === "paper_only"
          ? {
              release_policy: "paper_only",
              release_policy_code: "live_disabled_paper_only_release",
              release_policy_message: ENGINE_PAPER_MESSAGE,
            }
          : {},
      ),
    ),
    getScheduler: vi.fn().mockResolvedValue(SCHEDULER),
    installScheduler: vi.fn().mockResolvedValue(SCHEDULER),
    enableScheduler: vi.fn().mockResolvedValue(SCHEDULER),
    ...over,
  } as OperationsClient;
}

function liveGuardrails(paperOnlyRailActive: boolean): LiveGuardrailsView {
  return {
    schema_version: "1",
    venue: "kraken",
    ok: false,
    blocking_codes: paperOnlyRailActive ? ["live_disabled_paper_only_release"] : [],
    rails: [
      {
        id: "paper_only_rail",
        active: paperOnlyRailActive,
        blocking: paperOnlyRailActive,
        code: paperOnlyRailActive ? "live_disabled_paper_only_release" : null,
        message: paperOnlyRailActive ? ENGINE_PAPER_MESSAGE : "release allows live",
        detail: { release_policy: paperOnlyRailActive ? "paper_only" : "live_allowed" },
      },
    ],
  };
}

/** A live arm the wizard did not start: armed, not a paper run. */
const LIVE_ARM_PHASE = {
  kind: "ready",
  status: { armed: true, mode: "live" },
} as unknown as WizardStatusPhase;

function expectRiskLink(container: Element): void {
  // Inside a collapsed Operations section the link is still in the page.
  const link = within(container as HTMLElement).getByRole("link", { name: /risk/i, hidden: true });
  expect(link.getAttribute("href")).toBe(LIVE_RISK_URL);
  expect(LIVE_RISK_URL).toBe("https://krellbot.dev/risk");
}

describe("with no engine answer yet, screens keep today's paper-only copy", () => {
  it("Keys, Operations panels and Deploy read as they do today", async () => {
    render(
      <>
        <KeysOnboardingPanel client={keysClient()} venue="kraken" />
        <HomeRestorePanel client={{ restoreHome: vi.fn() }} />
        <LivePreflight />
      </>,
    );
    expect((await screen.findByTestId("keys-paper-only-kraken")).textContent).toBe(
      "Paper trading needs no exchange key. Storing a key does not enable live trading in this paper-only release.",
    );
    expect(document.body.textContent).toContain(
      "While this paper-only release is active, restore never makes the workstation live-ready.",
    );
    expect(document.body.textContent).toContain(
      "Live orders still pass every live gate, and stay off while this release is paper-only.",
    );
  });

  it("the first-run wizard still says live trading is unavailable", () => {
    expect(honestWizardStatusSentence(LIVE_ARM_PHASE)).toBe("Live trading unavailable.");
    expect(honestWizardStatusSentence(LIVE_ARM_PHASE, true)).toBe("Live trading unavailable.");
  });
});

describe("once the engine says the release allows live trading", () => {
  it("Keys, About, Agents, Deploy preflight, Home restore, Scheduler and history say nothing paper-only", async () => {
    const ops = operationsClient(operationsView("live_allowed"));
    const { container } = render(
      <Live>
        <KeysOnboardingPanel client={keysClient()} venue="kraken" />
        <AboutPanel enabled={false} />
        <AgentsSection enabled={false} />
        <LivePreflight />
        <HomeRestorePanel client={{ restoreHome: vi.fn() }} />
        <SchedulerPanel client={ops} />
        <DeploymentHistory client={ops} />
      </Live>,
    );
    expect((await screen.findByTestId("keys-paper-only-kraken")).textContent).toContain(
      "a live arm still needs a grant and your typed confirmation in Deploy",
    );
    await waitFor(() => {
      expect(ops.getScheduler).toHaveBeenCalled();
      expect(ops.listDeploymentRecords).toHaveBeenCalled();
    });
    expectNoPaperOnly(container);
  });

  it("the first-run wizard names the paper run, not the release", () => {
    expect(honestWizardStatusSentence(LIVE_ARM_PHASE, false)).toBe(
      "A live arm is on this computer. This wizard only starts paper runs.",
    );
  });

  it("Deploy shows the risk disclosure and the risk page before the live arm form", async () => {
    const client: LiveArmConfirmClient = {
      getLiveAuthorization: vi.fn().mockResolvedValue({
        release_policy: "live_allowed",
        release_policy_code: "ok",
        release_policy_message: ENGINE_LIVE_MESSAGE,
        confirmation_required: "LIVE",
      }),
      armLive: vi.fn(),
    };
    const { container } = render(
      <Live>
        <LiveArmConfirm client={client} />
      </Live>,
    );
    const disclosure = await screen.findByTestId("live-arm-confirm-live-risk");
    expect(disclosure.textContent).toContain("real orders");
    expect(disclosure.textContent).toContain("can lose money");
    expectRiskLink(disclosure);
    const form = screen.getByTestId("live-arm-confirm-submit");
    expect(disclosure.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByTestId("live-arm-confirm-paper-only")).toBeNull();
    expectNoPaperOnly(container);
  });

  it("Deploy keeps its own disclosure when the engine sent no words", async () => {
    const client: LiveArmConfirmClient = {
      getLiveAuthorization: vi.fn().mockResolvedValue({
        release_policy: "live_allowed",
        release_policy_code: "ok",
        confirmation_required: "LIVE",
      }),
      armLive: vi.fn(),
    };
    render(
      <Live>
        <LiveArmConfirm client={client} />
      </Live>,
    );
    const disclosure = await screen.findByTestId("live-arm-confirm-live-risk");
    expect(disclosure.textContent).toContain("can lose money");
    expectRiskLink(disclosure);
  });

  it("Deploy guardrails name the release lock, not a paper-only rail", async () => {
    const { container } = render(
      <Live>
        <LiveGuardrails
          client={{ getLiveGuardrails: vi.fn().mockResolvedValue(liveGuardrails(false)) }}
        />
      </Live>,
    );
    const row = await screen.findByTestId("live-guardrails-rail-paper_only_rail");
    expect(row.textContent).toContain("Release lock");
    expect(row.textContent).toContain("This release allows live trading.");
    expectNoPaperOnly(within(container).getByTestId("live-guardrails-rails"));
  });

  it("Settings → Live state shows the engine's disclosure with the risk link", async () => {
    const trustClient: TrustClient = { getTrust: vi.fn().mockResolvedValue(trust()) };
    const { container } = render(
      <LiveWizardPanel trustClient={trustClient} keysClient={keysClient()} />,
    );
    fireEvent.click(screen.getByTestId("live-wizard-step-live"));
    const disclosure = await screen.findByTestId("live-wizard-live-risk");
    expect(disclosure.textContent).toBe(ENGINE_LIVE_MESSAGE);
    expectRiskLink(disclosure);
    expect(screen.queryByTestId("live-wizard-paper-only")).toBeNull();
    expectNoPaperOnly(container);
  });

  it("Operations follows its own engine read, panels included", async () => {
    const client = operationsClient(operationsView("live_allowed"));
    const { container } = render(<OperationsView client={client} />);
    await screen.findByTestId("ops-status-banner");
    const disclosure = await screen.findByTestId("ops-live-auth-live-risk");
    expectRiskLink(disclosure);
    expect(screen.queryByTestId("ops-live-auth-paper-only")).toBeNull();
    await waitFor(() => {
      expect(client.getScheduler).toHaveBeenCalled();
    });
    expect(screen.getByTestId("ops-live-status").textContent).toContain(
      "Live trading is not turned on for this workstation.",
    );
    expectNoPaperOnly(container);
  });

  it("Operations live authorization alone shows the disclosure", async () => {
    const client = operationsClient(operationsView("live_allowed"));
    const { container } = render(
      <Live>
        <LiveAuthorizationPanel client={client} />
      </Live>,
    );
    expectRiskLink(await screen.findByTestId("ops-live-auth-live-risk"));
    expectNoPaperOnly(container);
  });
});

describe("Operations under a paper-only engine answer", () => {
  it("keeps today's banner and panel copy", async () => {
    const client = operationsClient(operationsView("paper_only"));
    render(<OperationsView client={client} />);
    const banner = await screen.findByTestId("ops-live-status");
    expect(banner.textContent).toContain("Live trading is disabled in this paper-only release.");
    expect(
      (await screen.findByTestId("ops-live-auth-paper-only-heading")).textContent,
    ).toBe("Live authorization is disabled in this paper-only release.");
    expect(screen.queryByTestId("ops-live-auth-live-risk")).toBeNull();
  });
});

function KeysNote(): JSX.Element {
  return <p data-testid="probe">{useReleaseCopy().keysNote}</p>;
}

describe("ReleasePolicyProvider", () => {
  it("reads the release from trust once the session is up", async () => {
    const getTrust = vi.fn().mockResolvedValue(trust());
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <KeysNote />
      </ReleasePolicyProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId("probe").textContent).not.toMatch(PAPER_ONLY);
    });
    expect(getTrust).toHaveBeenCalledTimes(1);
  });

  it("stays paper-only before the session, on a failed read, and on a paper-only answer", async () => {
    const pending = vi.fn().mockResolvedValue(trust());
    const { unmount } = render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(false)} client={{ getTrust: pending }}>
        <KeysNote />
      </ReleasePolicyProvider>,
    );
    await Promise.resolve();
    expect(pending).not.toHaveBeenCalled();
    expect(screen.getByTestId("probe").textContent).toMatch(PAPER_ONLY);
    unmount();

    const failing = vi.fn().mockRejectedValue(new Error("trust failed: 403"));
    const second = render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust: failing }}>
        <KeysNote />
      </ReleasePolicyProvider>,
    );
    await waitFor(() => {
      expect(failing).toHaveBeenCalled();
    });
    expect(screen.getByTestId("probe").textContent).toMatch(PAPER_ONLY);
    second.unmount();

    const paper = vi.fn().mockResolvedValue(
      trust({ paper_only_release: true, release_policy: "paper_only" }),
    );
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust: paper }}>
        <KeysNote />
      </ReleasePolicyProvider>,
    );
    await waitFor(() => {
      expect(paper).toHaveBeenCalled();
    });
    expect(screen.getByTestId("probe").textContent).toMatch(PAPER_ONLY);
  });
});
