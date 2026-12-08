/**
 * The live section follows the release flag (KRELL-SIGNAL-20261010).
 *
 * While the engine says the release is paper-only, Operations groups its
 * live-only controls (Promote to live candidate, Live authorization and the
 * live preflight link) in one collapsed section headed "Live trading is not
 * in this build", and Deploy puts its live preflight form in the same kind
 * of section. Opening a section shows today's controls with today's
 * reasons: the grouping moves them, it enables nothing and sends nothing.
 *
 * Once the engine says the release allows live trading, the same controls
 * sit in their normal place and no section is drawn. Before the engine's
 * first answer, and when that read fails, the section is headed as
 * paper-only, as the rest of the page is: that is what this build ships, and
 * it fails closed. From a reconnect until the engine answers again, the
 * controls stay grouped and collapsed under a heading that claims neither
 * posture.
 *
 * A Promote error forces the section open, so it is seen and announced.
 *
 * Fake clients only: no network, no keys, no orders.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { JSX } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import { LiveGuardrails, type LiveGuardrailsView } from "../deployments/LiveGuardrails";
import { LivePreflight } from "../deployments/LivePreflight";
import type { LiveWizardHonesty } from "../onboarding/client";
import {
  ReleasePolicyProvider,
  ReleasePolicyScope,
  useReleasePolicy,
} from "../../release/ReleasePolicyProvider";
import type { AgentActivityClient } from "./agentActivityClient";
import type {
  CommandResult,
  DeploymentRow,
  LiveAuthorizationView,
  OperationsClient,
  OperationsViewModel,
} from "./client";
import { liveSectionPosture, type LiveSectionPosture } from "./LiveSection";
import type { NotificationsClient } from "./notificationsClient";
import { OperationsView } from "./OperationsView";

const HEADING = "Live trading is not in this build";
const UNCONFIRMED_HEADING = "Krellbot is checking whether this build has live trading";

/** What each section says it holds, under its heading. */
const OPS_CONTENTS = "Promote to live candidate, Live authorization and the link to Deploy.";
const OPS_CONTENTS_WITHOUT_DEPLOY = "Promote to live candidate and Live authorization.";
const DEPLOY_CONTENTS = "The preflight form: venue, revision ID and mode.";
/** Added under the heading that claims neither posture. */
const UNCONFIRMED_NOTE = "These controls stay here until Krellbot knows.";
/** Words that only the unconfirmed heading and its note use. */
const CLAIMS_NEITHER = /checking whether|until Krellbot knows/i;

const ENGINE_PAPER_MESSAGE =
  "v0.9.7 is a paper-only release: live order send is disabled regardless of environment, stored keys, or authorization.";
const ENGINE_LIVE_MESSAGE =
  "v0.9.7 allows live trading. A live arm places real orders on your own exchange account with your own trade-only key, and it can lose money.";

const LIVE_AUTH_CONTROLS = [
  "ops-live-auth-venue",
  "ops-live-auth-pair",
  "ops-live-auth-hours",
  "ops-live-auth-confirm",
  "ops-live-auth-grant",
  "ops-live-auth-revoke",
] as const;

const PREFLIGHT_CONTROLS = [
  "live-preflight-account",
  "live-preflight-revision",
  "live-preflight-mode",
  "live-preflight-submit",
] as const;

let fetchSpy: MockInstance<typeof fetch>;

beforeEach(() => {
  window.localStorage.clear();
  fetchSpy = vi
    .spyOn(globalThis, "fetch")
    .mockRejectedValue(new Error("no network in this test"));
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

type Release = "paper_only" | "live_allowed" | null;

const DEPLOYMENT: DeploymentRow = {
  venue: "kraken",
  pair: "SUIUSD",
  pack_id: "trend-follow",
  pack_version: "1.0.0",
  mode: "paper",
  entries_paused: false,
  promotion: { available: false, code: "live_promotion_owner_deferred" },
};

function operationsView(release: Release): OperationsViewModel {
  return {
    schema_version: "1",
    live: {
      schema_version: "1",
      live_enabled: false,
      authorized: [],
      ...(release === null ? {} : { release_policy: release }),
      kill_switch: { engaged: false, reason: null, engaged_at: null },
      promotion_available: false,
      promotion_code: "live_promotion_owner_deferred",
    },
    deployments: [DEPLOYMENT],
    alerts: [],
  };
}

function liveAuthorization(release: "paper_only" | "live_allowed"): LiveAuthorizationView {
  return {
    schema_version: "1",
    authorization: { active: false, expires_at: null, grants: [] },
    release_policy: release,
    release_policy_code: release === "paper_only" ? "live_disabled_paper_only_release" : "ok",
    release_policy_message: release === "paper_only" ? ENGINE_PAPER_MESSAGE : ENGINE_LIVE_MESSAGE,
    confirmation_required: "LIVE",
  };
}

const PROMOTE_REFUSAL: CommandResult = {
  schema_version: "1",
  ok: false,
  code: "live_disabled_paper_only_release",
  message: "live promotion refused: this is a paper-only release",
  effect: "refused",
};

function operationsClient(release: Release): OperationsClient {
  return {
    getOperations: vi.fn().mockResolvedValue(operationsView(release)),
    promote: vi.fn().mockResolvedValue(PROMOTE_REFUSAL),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
    listDeploymentRecords: vi.fn().mockResolvedValue([]),
    listUnresolvedOrders: vi.fn().mockResolvedValue([]),
    listJournal: vi.fn().mockResolvedValue([]),
    getLiveAuthorization: vi
      .fn()
      .mockResolvedValue(liveAuthorization(release === "live_allowed" ? "live_allowed" : "paper_only")),
    grantLiveAuthorization: vi.fn(),
    revokeLiveAuthorization: vi.fn(),
    armLive: vi.fn(),
    getScheduler: vi
      .fn()
      .mockResolvedValue({ schema_version: "1", installed: false, enabled: false, last_error: null }),
    installScheduler: vi.fn(),
    enableScheduler: vi.fn(),
  };
}

const quietNotifications: NotificationsClient = {
  getNotificationSettings: () => new Promise(() => undefined),
  updateNotificationSettings: vi.fn(),
};
const quietAgentActivity: AgentActivityClient = { listAgentActivity: async () => [] };

function Operations({
  client,
  onOpenDeploy,
}: {
  client: OperationsClient;
  onOpenDeploy?: () => void;
}): JSX.Element {
  return (
    <OperationsView
      client={client}
      onOpenDeploy={onOpenDeploy}
      notificationsClient={quietNotifications}
      homeExportClient={{ exportHome: vi.fn() }}
      homeRestoreClient={{ restoreHome: vi.fn() }}
      agentActivityClient={quietAgentActivity}
    />
  );
}

/** Every call a client can make that changes something. */
function commandsSent(client: OperationsClient): number {
  return [
    client.promote,
    client.pauseEntries,
    client.resumeEntries,
    client.engageKill,
    client.releaseKill,
    client.ackAlert,
    client.grantLiveAuthorization,
    client.revokeLiveAuthorization,
    client.armLive,
    client.installScheduler,
    client.enableScheduler,
  ].reduce((total, fn) => total + (fn === undefined ? 0 : vi.mocked(fn).mock.calls.length), 0);
}

function disabledStates(ids: readonly string[]): boolean[] {
  return ids.map(
    (id) => (screen.getByTestId(id) as HTMLButtonElement | HTMLInputElement | HTMLSelectElement).disabled,
  );
}

/**
 * jsdom has no default action for keys. A browser turns Enter (on key down)
 * and Space (on key up) on a focused native button into a click; emulate only
 * that. The e2e spec presses the real keys.
 */
function press(key: "Enter" | " "): void {
  const target = document.activeElement as HTMLElement;
  fireEvent.keyDown(target, { key });
  if (key === "Enter" && target instanceof HTMLButtonElement) fireEvent.click(target);
  fireEvent.keyUp(target, { key });
  if (key === " " && target instanceof HTMLButtonElement) fireEvent.click(target);
}

function guardrails(): LiveGuardrailsView {
  return {
    schema_version: "1",
    venue: "kraken",
    ok: false,
    blocking_codes: ["live_disabled_paper_only_release"],
    rails: [
      {
        id: "paper_only_rail",
        active: true,
        blocking: true,
        code: "live_disabled_paper_only_release",
        message: ENGINE_PAPER_MESSAGE,
        detail: { release_policy: "paper_only" },
      },
    ],
  };
}

/** Deploy's live panels, in the order the shell mounts them. */
function DeployPanels(): JSX.Element {
  return (
    <>
      <LivePreflight />
      <LiveGuardrails client={{ getLiveGuardrails: vi.fn().mockResolvedValue(guardrails()) }} />
    </>
  );
}

function sectionTitle(testId: string): string | null | undefined {
  return screen.getByTestId(`${testId}-toggle`).querySelector(".kbot-disclosure__title")?.textContent;
}

function sectionSummary(testId: string): string | null | undefined {
  return screen.getByTestId(`${testId}-toggle`).querySelector(".kbot-disclosure__lede")?.textContent;
}

function requestPath(input: unknown): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.pathname;
  return (input as Request).url;
}

/** `GET /api/v1/trust` answers 503, as it does while the engine cannot answer. */
function trustReadAnswers503(): void {
  fetchSpy.mockImplementation(async (input: unknown) => {
    if (requestPath(input) === "/api/v1/trust") {
      return new Response(JSON.stringify({ detail: "engine unavailable" }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      });
    }
    throw new Error("no network in this test");
  });
}

/** Waits until the shell's first release read has been refused, and has settled. */
async function firstTrustReadRefused(): Promise<void> {
  await waitFor(() =>
    expect(fetchSpy.mock.calls.filter((call) => requestPath(call[0]) === "/api/v1/trust")).toHaveLength(1),
  );
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

/** The engine's trust answer, as the release read gets it. */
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
    release_policy_message: paperOnly ? ENGINE_PAPER_MESSAGE : ENGINE_LIVE_MESSAGE,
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

/** The shell starting a new session, as a reconnect or a recovery does. */
function Reconnect(): JSX.Element {
  const { renewSession } = useReleasePolicy();
  return (
    <button type="button" data-testid="reconnect" onClick={renewSession}>
      Reconnect
    </button>
  );
}

describe("Operations while the engine says the release is paper-only", () => {
  it("groups Promote, Live authorization and the live preflight link in one collapsed section", async () => {
    const client = operationsClient("paper_only");
    render(<Operations client={client} onOpenDeploy={vi.fn()} />);
    const section = await screen.findByTestId("ops-live-section");
    await screen.findByTestId("ops-live-auth-paper-only");

    const toggle = screen.getByTestId("ops-live-section-toggle");
    expect(toggle.querySelector(".kbot-disclosure__title")?.textContent).toBe(HEADING);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getAllByText(HEADING)).toHaveLength(1);
    const body = screen.getByTestId("ops-live-section-body");
    expect(body.hidden).toBe(true);

    // All three controls sit in that one section, and nowhere else.
    expect(body.contains(screen.getByTestId("ops-promote-kraken-SUIUSD"))).toBe(true);
    expect(body.contains(screen.getByTestId("ops-live-authorization"))).toBe(true);
    expect(body.contains(screen.getByTestId("ops-open-deploy"))).toBe(true);
    expect(screen.getAllByTestId("ops-promote-kraken-SUIUSD")).toHaveLength(1);
    expect(screen.getAllByTestId("ops-open-deploy")).toHaveLength(1);
    const card = screen.getByTestId("ops-deployment-kraken-SUIUSD");
    expect(card.contains(screen.getByTestId("ops-promote-kraken-SUIUSD"))).toBe(false);
    expect(screen.getByTestId("ops-status-banner").contains(screen.getByTestId("ops-open-deploy"))).toBe(
      false,
    );
    expect(screen.queryByTestId("ops-live-authorization-panel")).toBeNull();
    // Pause and resume are paper controls: they stay on the card.
    expect(within(card).getByRole("button", { name: "Pause new buys" })).toBeDefined();

    // Collapsed, none of them is in reach.
    expect(screen.queryByRole("button", { name: "Promote to live candidate" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Grant authorization" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Deploy →" })).toBeNull();

    // The live status banner keeps saying why, outside the section.
    expect(section.contains(screen.getByTestId("ops-live-status"))).toBe(false);
    expect(screen.getByTestId("ops-live-status").textContent).toContain(
      "Live trading is disabled in this paper-only release.",
    );
  });

  it("expands to today's controls and reasons", async () => {
    const client = operationsClient("paper_only");
    const onOpenDeploy = vi.fn();
    render(<Operations client={client} onOpenDeploy={onOpenDeploy} />);
    await screen.findByTestId("ops-live-auth-paper-only");
    fireEvent.click(screen.getByTestId("ops-live-section-toggle"));
    const body = screen.getByTestId("ops-live-section-body");
    expect(body.hidden).toBe(false);
    const open = within(body);

    // Live authorization: every control disabled, with the engine's reason.
    expect(open.getByRole("heading", { name: "Live authorization" })).toBeDefined();
    expect(disabledStates(LIVE_AUTH_CONTROLS)).toEqual(LIVE_AUTH_CONTROLS.map(() => true));
    expect(open.getByTestId("ops-live-auth-paper-only-heading").textContent).toBe(
      "Live authorization is disabled in this paper-only release.",
    );
    expect(open.getByTestId("ops-live-auth-paper-only-reason").textContent).toBe(ENGINE_PAPER_MESSAGE);

    // The live preflight link still says where preflight lives, and goes there.
    const link = open.getByRole("button", { name: "Deploy →" });
    expect(link.closest("p")?.textContent).toBe(
      "Live preflight, guardrails, and Kraken live arm live on Deploy →",
    );
    fireEvent.click(link);
    expect(onOpenDeploy).toHaveBeenCalledTimes(1);

    // Promote to live candidate: named for its deployment, and as it is
    // today, the engine refuses it and says why, beside the button.
    const promote = open.getByRole("button", { name: "Promote to live candidate" });
    expect(promote.getAttribute("data-testid")).toBe("ops-promote-kraken-SUIUSD");
    const row = open.getByTestId("ops-live-promote-kraken-SUIUSD");
    expect(row.textContent).toContain("kraken · SUIUSD");
    expect(row.contains(promote)).toBe(true);
    expect(commandsSent(client)).toBe(0);
    fireEvent.click(promote);
    const refused = await open.findByTestId("ops-promote-result-kraken-SUIUSD");
    expect(refused.getAttribute("role")).toBe("status");
    expect(refused.textContent).toBe(
      "Refused: Live disabled paper only release — live promotion refused: this is a paper-only release",
    );
    expect(row.contains(refused)).toBe(true);
    expect(client.promote).toHaveBeenCalledTimes(1);
    expect(client.promote).toHaveBeenCalledWith("kraken", "SUIUSD", "deployment");
  });

  it("opens and closes from the keyboard", async () => {
    render(<Operations client={operationsClient("paper_only")} onOpenDeploy={vi.fn()} />);
    await screen.findByTestId("ops-live-auth-paper-only");
    const toggle = screen.getByTestId("ops-live-section-toggle") as HTMLButtonElement;
    expect(toggle.tagName).toBe("BUTTON");
    expect(toggle.type).toBe("button");
    expect(toggle.tabIndex).toBe(0);
    expect(toggle.getAttribute("aria-controls")).toBe(screen.getByTestId("ops-live-section-body").id);

    toggle.focus();
    expect(document.activeElement).toBe(toggle);
    press("Enter");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: "Promote to live candidate" })).toBeDefined();
    expect(document.activeElement).toBe(toggle);
    press(" ");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("button", { name: "Promote to live candidate" })).toBeNull();
    expect(document.activeElement).toBe(toggle);
  });

  it("sends nothing and enables nothing by opening or closing the section", async () => {
    const client = operationsClient("paper_only");
    render(<Operations client={client} onOpenDeploy={vi.fn()} />);
    await screen.findByTestId("ops-live-auth-paper-only");
    await waitFor(() => expect(client.getScheduler).toHaveBeenCalled());
    const reads = vi.mocked(client.getOperations).mock.calls.length;
    const authReads = vi.mocked(client.getLiveAuthorization!).mock.calls.length;
    const requests = fetchSpy.mock.calls.length;
    const before = disabledStates([...LIVE_AUTH_CONTROLS, "ops-promote-kraken-SUIUSD"]);
    expect(before.slice(0, LIVE_AUTH_CONTROLS.length)).toEqual(LIVE_AUTH_CONTROLS.map(() => true));

    const toggle = screen.getByTestId("ops-live-section-toggle");
    for (let i = 0; i < 4; i += 1) {
      fireEvent.click(toggle);
      expect(disabledStates([...LIVE_AUTH_CONTROLS, "ops-promote-kraken-SUIUSD"])).toEqual(before);
    }
    await act(async () => {
      await Promise.resolve();
    });
    expect(commandsSent(client)).toBe(0);
    expect(vi.mocked(client.getOperations).mock.calls.length).toBe(reads);
    expect(vi.mocked(client.getLiveAuthorization!).mock.calls.length).toBe(authReads);
    // Other panels read on mount; opening and closing adds no request, and
    // nothing on this screen sent anything but a read.
    expect(fetchSpy.mock.calls.length).toBe(requests);
    for (const [, init] of fetchSpy.mock.calls) {
      expect((init as RequestInit | undefined)?.method ?? "GET").toBe("GET");
    }
  });

  it("names what it holds as the person sees it, and the link to Deploy only when there is one", async () => {
    const { unmount } = render(<Operations client={operationsClient("paper_only")} onOpenDeploy={vi.fn()} />);
    await screen.findByTestId("ops-live-auth-paper-only");
    expect(sectionSummary("ops-live-section")).toBe(OPS_CONTENTS);
    fireEvent.click(screen.getByTestId("ops-live-section-toggle"));
    expect(
      within(screen.getByTestId("ops-live-section-body")).getByRole("button", { name: "Deploy →" }),
    ).toBeDefined();
    unmount();

    render(<Operations client={operationsClient("paper_only")} />);
    await screen.findByTestId("ops-live-auth-paper-only");
    expect(sectionSummary("ops-live-section")).toBe(OPS_CONTENTS_WITHOUT_DEPLOY);
    expect(screen.queryByTestId("ops-open-deploy")).toBeNull();
    expect(screen.getByTestId("ops-live-section-toggle").textContent).not.toMatch(/Deploy|preflight/);
  });

  it("stays open while it holds a Promote error, so the error is seen and announced", async () => {
    const client = operationsClient("paper_only");
    let fail!: (error: Error) => void;
    vi.mocked(client.promote)
      .mockImplementationOnce(
        () =>
          new Promise<CommandResult>((_, reject) => {
            fail = reject;
          }),
      )
      .mockResolvedValueOnce(PROMOTE_REFUSAL);
    render(<Operations client={client} onOpenDeploy={vi.fn()} />);
    await screen.findByTestId("ops-live-auth-paper-only");
    const toggle = screen.getByTestId("ops-live-section-toggle");
    const body = screen.getByTestId("ops-live-section-body");
    const promote = screen.getByTestId("ops-promote-kraken-SUIUSD") as HTMLButtonElement;
    fireEvent.click(toggle);
    fireEvent.click(promote);
    expect(client.promote).toHaveBeenCalledTimes(1);

    // The person closes the section while the request is on its way.
    fireEvent.click(toggle);
    expect(body.hidden).toBe(true);
    await act(async () => {
      fail(new Error("network unavailable"));
    });

    const error = await screen.findByTestId("ops-promote-error");
    expect(error.textContent).toBe("Promote failed: network unavailable");
    expect(body.contains(error)).toBe(true);
    expect(body.hidden).toBe(false);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(toggle.textContent).toContain("Needs attention");
    // In the accessibility tree, so a screen reader announces it.
    expect(screen.getAllByRole("alert")).toContain(error);
    // It cannot be closed over the error.
    fireEvent.click(toggle);
    expect(body.hidden).toBe(false);

    // Once a retry answers, the error goes, and the person can close the section again.
    await waitFor(() => expect(promote.disabled).toBe(false));
    fireEvent.click(promote);
    expect(await screen.findByTestId("ops-promote-result-kraken-SUIUSD")).toBeDefined();
    await waitFor(() => expect(screen.queryByTestId("ops-promote-error")).toBeNull());
    expect(toggle.textContent).not.toContain("Needs attention");
    fireEvent.click(toggle);
    expect(body.hidden).toBe(true);
    expect(client.promote).toHaveBeenCalledTimes(2);
  });
});

describe("Operations once the engine says the release allows live trading", () => {
  it("puts the same controls in their normal place and draws no section", async () => {
    const client = operationsClient("live_allowed");
    render(<Operations client={client} onOpenDeploy={vi.fn()} />);
    const card = await screen.findByTestId("ops-deployment-kraken-SUIUSD");
    await screen.findByTestId("ops-live-auth-live-risk");

    expect(screen.queryByTestId("ops-live-section")).toBeNull();
    expect(screen.queryByText(HEADING)).toBeNull();
    expect(screen.queryByText(UNCONFIRMED_HEADING)).toBeNull();
    // Promote on its deployment's card, the link in Live status, Live
    // authorization in its own Advanced section, as today.
    expect(within(card).getByRole("button", { name: "Promote to live candidate" })).toBeDefined();
    expect(
      within(screen.getByTestId("ops-status-banner")).getByRole("button", { name: "Deploy →" }),
    ).toBeDefined();
    const authSection = screen.getByTestId("ops-live-authorization-panel");
    expect(authSection.contains(screen.getByTestId("ops-live-authorization"))).toBe(true);
    expect(screen.getByTestId("ops-live-authorization-panel-toggle").textContent).toContain(
      "Live authorization",
    );
    expect(screen.queryByTestId("ops-live-promote-kraken-SUIUSD")).toBeNull();
  });
});

describe("Operations before the engine's first answer, and when that read fails", () => {
  it("before the first release read lands, groups the controls under the paper-only heading, as the live status reads", async () => {
    const getTrust = vi.fn(() => new Promise<never>(() => undefined));
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <Operations client={operationsClient(null)} onOpenDeploy={vi.fn()} />
      </ReleasePolicyProvider>,
    );
    await screen.findByTestId("ops-live-section");
    await waitFor(() => expect(getTrust).toHaveBeenCalled());
    expect(sectionTitle("ops-live-section")).toBe(HEADING);
    expect(sectionSummary("ops-live-section")).toBe(OPS_CONTENTS);
    expect(screen.getByTestId("ops-live-section-body").hidden).toBe(true);
    expect(screen.getByTestId("ops-live-status").textContent).toContain(
      "Live trading is disabled in this paper-only release.",
    );
  });

  it("when the first release read fails, keeps the paper-only heading, so the page says one thing", async () => {
    trustReadAnswers503();
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)}>
        <Operations client={operationsClient(null)} onOpenDeploy={vi.fn()} />
      </ReleasePolicyProvider>,
    );
    await screen.findByTestId("ops-live-section");
    await firstTrustReadRefused();

    expect(sectionTitle("ops-live-section")).toBe(HEADING);
    expect(screen.getByTestId("ops-live-section-toggle").textContent).not.toMatch(CLAIMS_NEITHER);
    expect(screen.queryByText(UNCONFIRMED_HEADING)).toBeNull();
    expect(screen.getByTestId("ops-live-status").textContent).toContain(
      "Live trading is disabled in this paper-only release.",
    );
    expect(screen.getByTestId("ops-live-section-body").hidden).toBe(true);
  });
});

describe("Operations after a reconnect, until the engine answers", () => {
  it("keeps the controls grouped and collapsed under a heading that claims neither posture", async () => {
    const client = operationsClient(null);
    render(
      <ReleasePolicyScope paperOnly unverified>
        <Operations client={client} onOpenDeploy={vi.fn()} />
      </ReleasePolicyScope>,
    );
    await screen.findByTestId("ops-live-section");
    const toggle = screen.getByTestId("ops-live-section-toggle");
    expect(sectionTitle("ops-live-section")).toBe(UNCONFIRMED_HEADING);
    expect(sectionSummary("ops-live-section")).toBe(`${OPS_CONTENTS} ${UNCONFIRMED_NOTE}`);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.textContent).not.toMatch(/paper[- ]only|not in this build|allows live/i);
    const body = screen.getByTestId("ops-live-section-body");
    expect(body.contains(screen.getByTestId("ops-promote-kraken-SUIUSD"))).toBe(true);
    expect(body.contains(screen.getByTestId("ops-open-deploy"))).toBe(true);
    expect(body.contains(screen.getByTestId("ops-live-authorization"))).toBe(true);
  });
});

describe("Deploy while the engine says the release is paper-only", () => {
  it("puts the live preflight form in one collapsed section, and keeps its reasons in view", async () => {
    render(
      <ReleasePolicyScope paperOnly>
        <DeployPanels />
      </ReleasePolicyScope>,
    );
    await screen.findByTestId("live-guardrails-ok");
    const panel = screen.getByTestId("live-preflight-panel");
    const section = screen.getByTestId("deploy-live-section");
    expect(panel.contains(section)).toBe(true);
    const toggle = screen.getByTestId("deploy-live-section-toggle");
    expect(toggle.querySelector(".kbot-disclosure__title")?.textContent).toBe(HEADING);
    expect(sectionSummary("deploy-live-section")).toBe(DEPLOY_CONTENTS);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getAllByText(HEADING)).toHaveLength(1);
    const body = screen.getByTestId("deploy-live-section-body");
    expect(body.hidden).toBe(true);
    for (const id of PREFLIGHT_CONTROLS) {
      expect(body.contains(screen.getByTestId(id)), id).toBe(true);
    }
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();

    // What preflight is, which venues can trade live and why live is off
    // stay in view; so do the guardrails beside it.
    expect(within(panel).getByRole("heading", { name: "Live preflight" })).toBeDefined();
    expect(panel.textContent).toContain("A preflight check cannot place an order or enable live trading.");
    const venues = screen.getByRole("table", { name: "Where live trading is possible" });
    expect(body.contains(venues)).toBe(false);
    expect(within(venues).getByRole("row", { name: /Kraken/ }).textContent).toContain(
      "stay off while this release is paper-only",
    );
    const guardrailsPanel = screen.getByTestId("live-guardrails-panel");
    expect(section.contains(guardrailsPanel)).toBe(false);
    expect(screen.getByTestId("live-guardrails-ok").textContent).toBe(
      "Not ready: live trading is off in this release.",
    );
  });

  it("expands to today's preflight form, which sends nothing until a person runs it", async () => {
    render(
      <ReleasePolicyScope paperOnly>
        <LivePreflight />
      </ReleasePolicyScope>,
    );
    const toggle = screen.getByTestId("deploy-live-section-toggle") as HTMLButtonElement;
    toggle.focus();
    press("Enter");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    const body = within(screen.getByTestId("deploy-live-section-body"));
    expect(body.getByRole("combobox", { name: "Venue" })).toBeDefined();
    expect(body.getByRole("textbox", { name: "Revision ID" })).toBeDefined();
    expect(body.getByRole("combobox", { name: "Mode" })).toBeDefined();
    const run = body.getByRole("button", { name: "Run preflight" }) as HTMLButtonElement;
    // The same state as with the flag False: grouping neither enables nor disables it.
    expect(run.disabled).toBe(false);
    expect(document.activeElement).toBe(toggle);
    press(" ");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();
    for (let i = 0; i < 3; i += 1) fireEvent.click(toggle);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("shows a preflight error outside the section, in view, even if the section closed while it ran", async () => {
    let fail!: (error: Error) => void;
    fetchSpy.mockImplementation(
      () =>
        new Promise<Response>((_, reject) => {
          fail = reject;
        }),
    );
    render(
      <ReleasePolicyScope paperOnly>
        <LivePreflight />
      </ReleasePolicyScope>,
    );
    const toggle = screen.getByTestId("deploy-live-section-toggle");
    const body = screen.getByTestId("deploy-live-section-body");
    fireEvent.click(toggle);
    fireEvent.change(screen.getByRole("textbox", { name: "Revision ID" }), { target: { value: "rev-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Run preflight" }));
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    fireEvent.click(toggle);
    expect(body.hidden).toBe(true);

    await act(async () => {
      fail(new Error("network unavailable"));
    });

    const error = await screen.findByTestId("live-preflight-error");
    expect(error.textContent).toBe("Preflight request failed");
    expect(body.contains(error)).toBe(false);
    expect(screen.getAllByRole("alert")).toContain(error);
    expect(body.hidden).toBe(true);
  });
});

describe("Deploy once the engine says the release allows live trading", () => {
  it("keeps the preflight form in its normal place, beside the venue's guardrails", async () => {
    render(
      <ReleasePolicyScope paperOnly={false}>
        <DeployPanels />
      </ReleasePolicyScope>,
    );
    await screen.findByTestId("live-guardrails-ok");
    expect(screen.queryByTestId("deploy-live-section")).toBeNull();
    expect(screen.queryByText(HEADING)).toBeNull();
    expect(screen.queryByText(UNCONFIRMED_HEADING)).toBeNull();
    const panel = screen.getByTestId("live-preflight-panel");
    const run = within(panel).getByRole("button", { name: "Run preflight" });
    expect(run.closest("form")?.parentElement).toBe(panel);
    expect(panel.nextElementSibling).toBe(screen.getByTestId("live-guardrails-panel"));
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe("Deploy before the engine's first answer, and when that read fails", () => {
  it("before the first release read lands, keeps the form under the paper-only heading", async () => {
    const getTrust = vi.fn(() => new Promise<never>(() => undefined));
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <LivePreflight />
      </ReleasePolicyProvider>,
    );
    await waitFor(() => expect(getTrust).toHaveBeenCalled());
    const toggle = screen.getByTestId("deploy-live-section-toggle");
    expect(sectionTitle("deploy-live-section")).toBe(HEADING);
    expect(sectionSummary("deploy-live-section")).toBe(DEPLOY_CONTENTS);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();
  });

  it("when the first release read fails, says live trading is not in this build, as the venue table does", async () => {
    trustReadAnswers503();
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)}>
        <DeployPanels />
      </ReleasePolicyProvider>,
    );
    await screen.findByTestId("live-guardrails-ok");
    await firstTrustReadRefused();

    const panel = screen.getByTestId("live-preflight-panel");
    expect(sectionTitle("deploy-live-section")).toBe(HEADING);
    expect(screen.getByTestId("deploy-live-section-toggle").getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByTestId("live-preflight-venue-kraken").textContent).toContain(
      "stay off while this release is paper-only",
    );
    expect(panel.textContent).not.toMatch(CLAIMS_NEITHER);
    expect(screen.queryByText(UNCONFIRMED_HEADING)).toBeNull();
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();
  });
});

describe("Deploy after a reconnect, until the engine answers", () => {
  it("pulls the form back into the section under a heading that claims neither posture", async () => {
    const later = deferred<LiveWizardHonesty>();
    const getTrust = vi
      .fn<() => Promise<LiveWizardHonesty>>()
      .mockResolvedValueOnce(trust(false))
      .mockReturnValueOnce(later.promise);
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <DeployPanels />
        <Reconnect />
      </ReleasePolicyProvider>,
    );
    // The first engine allows live trading: the form sits in its normal place.
    await waitFor(() => expect(screen.queryByTestId("deploy-live-section")).toBeNull());
    expect(screen.getByRole("button", { name: "Run preflight" })).toBeDefined();

    fireEvent.click(screen.getByTestId("reconnect"));

    expect(getTrust).toHaveBeenCalledTimes(2);
    const toggle = screen.getByTestId("deploy-live-section-toggle");
    expect(sectionTitle("deploy-live-section")).toBe(UNCONFIRMED_HEADING);
    expect(sectionSummary("deploy-live-section")).toBe(`${DEPLOY_CONTENTS} ${UNCONFIRMED_NOTE}`);
    expect(toggle.textContent).not.toMatch(/paper[- ]only|not in this build|allows live/i);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();
    // The venue table beside it claims neither posture either.
    expect(screen.getByTestId("live-preflight-venue-kraken").textContent).not.toMatch(/paper[- ]only/i);

    // The engine it reached is a paper-only build.
    await act(async () => {
      later.resolve(trust(true));
    });
    expect(sectionTitle("deploy-live-section")).toBe(HEADING);
    expect(sectionSummary("deploy-live-section")).toBe(DEPLOY_CONTENTS);
    expect(screen.getByTestId("live-preflight-venue-kraken").textContent).toContain(
      "stay off while this release is paper-only",
    );
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe("Where the live-only controls go, in every release state", () => {
  type ReleaseState = Parameters<typeof liveSectionPosture>[1];
  // What the release read reports in each state, as the provider and a
  // screen's scope set it, and where the controls go when the screen's own
  // answer carries no release policy.
  const STATES: ReadonlyArray<[string, ReleaseState, LiveSectionPosture]> = [
    ["no provider mounted", { paperOnly: true, unverified: false, session: 0, sessionVerified: true }, "paper_only"],
    ["first read on its way, or failed", { paperOnly: true, unverified: false, session: 0, sessionVerified: false }, "paper_only"],
    ["first read said paper-only", { paperOnly: true, unverified: false, session: 0, sessionVerified: true }, "paper_only"],
    ["first read said live", { paperOnly: false, unverified: false, session: 0, sessionVerified: true }, "live_allowed"],
    ["reconnected, not answered yet", { paperOnly: true, unverified: true, session: 1, sessionVerified: false }, "unconfirmed"],
    ["reconnected, said paper-only", { paperOnly: true, unverified: false, session: 1, sessionVerified: true }, "paper_only"],
    ["reconnected, said live", { paperOnly: false, unverified: false, session: 1, sessionVerified: true }, "live_allowed"],
    ["a scope that says unverified", { paperOnly: true, unverified: true, session: 0, sessionVerified: true }, "unconfirmed"],
    ["a scope that says live, while reconnecting", { paperOnly: false, unverified: false, session: 1, sessionVerified: false }, "unconfirmed"],
    ["a scope that says live, before the first answer", { paperOnly: false, unverified: false, session: 0, sessionVerified: false }, "paper_only"],
  ];

  it.each(STATES)("with %s, follows the release read when the screen's answer says nothing", (_, release, expected) => {
    for (const screenAnswer of [undefined, null, "", "unknown_policy"]) {
      expect(liveSectionPosture(screenAnswer, release)).toBe(expected);
    }
  });

  it.each(STATES)("with %s, follows the screen's own answer when it carries one", (_, release) => {
    expect(liveSectionPosture("paper_only", release)).toBe("paper_only");
    expect(liveSectionPosture("live_allowed", release)).toBe("live_allowed");
  });

  it("uses the normal place only when an engine answer for this session says live trading is allowed", () => {
    const inPlace = STATES.filter(([, release]) => liveSectionPosture(undefined, release) === "live_allowed");
    expect(inPlace.map(([name]) => name)).toEqual(["first read said live", "reconnected, said live"]);
    for (const [, release] of inPlace) {
      expect(release.paperOnly).toBe(false);
      expect(release.sessionVerified).toBe(true);
    }
  });
});
