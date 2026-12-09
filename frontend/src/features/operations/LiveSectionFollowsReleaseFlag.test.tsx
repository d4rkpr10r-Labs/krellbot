/**
 * The live section follows the release flag (KRELL-SIGNAL-20261010).
 *
 * While the engine says the release is paper-only, Operations groups its
 * live-only controls (Promote to live candidate, Live authorization and the
 * link to Deploy) in one collapsed section headed "Live trading is not in
 * this build", and Deploy groups its live-only forms (the live preflight
 * form and the live arm) in one section of the same kind. Opening a
 * section shows today's controls with today's reasons: the grouping moves
 * them, it enables nothing and sends nothing.
 *
 * Only an answer for the current session puts the controls in their normal
 * place: the engine saying, in this session, that the release allows live
 * trading. Before the engine's first answer, and when that read fails, the
 * section is headed as paper-only, as the rest of the page is: that is what
 * this build ships, and it fails closed. From a reconnect until the engine
 * answers for the new session, the controls stay grouped and collapsed
 * under a heading that claims neither posture, whatever a screen read
 * before the reconnect.
 *
 * Operations' Live status leads with what the heading says, whichever answer
 * lands first. Only once live trading is allowed for this session does
 * Operations' own read from it lead instead; until then such a read follows
 * the lead with no label, and a read from before a reconnect keeps only the
 * grants it showed, under a label that says when they were read.
 *
 * A Promote error forces Operations' section open, and an arm sent from
 * Deploy's section keeps it open, so neither answer is hidden.
 *
 * Fake clients and a fake fetch only: no network, no keys, no orders.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { JSX } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import type { LiveGuardrailsView } from "../deployments/LiveGuardrails";
import type { LiveWizardHonesty } from "../onboarding/client";
import {
  ReleasePolicyProvider,
  ReleasePolicyScope,
  useReleasePolicy,
} from "../../release/ReleasePolicyProvider";
import { clickShellNav } from "../../shell/navTestUtils";
import { WorkstationShell } from "../../shell/WorkstationShell";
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

// The shell starts its own loopback session; here it always comes up. Every
// other export (the CSRF token the panels send) is the real one.
vi.mock("../../session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../session")>()),
  redeemBootstrap: vi.fn(async () => undefined),
  recoverCsrf: vi.fn(async () => true),
  issueReconnectToken: vi.fn(),
  redeemReconnectToken: vi.fn(),
}));

const HEADING = "Live trading is not in this build";
const UNCONFIRMED_HEADING = "Krellbot is checking whether this build has live trading";

/** What each section says it holds, under its heading. */
const OPS_CONTENTS = "Promote to live candidate, Live authorization and the link to Deploy.";
const OPS_CONTENTS_WITHOUT_DEPLOY = "Promote to live candidate and Live authorization.";
const DEPLOY_CONTENTS = "The live preflight form and the live arm.";
/** The arm's own heading: "Kraken live arm" until M46.F17 renamed it "Live arm". */
const ARM_HEADING = /^(Kraken live arm|Live arm)$/;
/** Added under the heading that claims neither posture. */
const UNCONFIRMED_NOTE = "These controls stay here until Krellbot knows.";
/** Words that only the unconfirmed heading and its note use. */
const CLAIMS_NEITHER = /checking whether|until Krellbot knows/i;

/** Operations' subtitle says where Live authorization sits. */
const OPS_SUB_IN_PLACE =
  "Live status, kill switch, and deployment controls first. Scheduler, notifications, journal, and live authorization stay under Advanced.";
const OPS_SUB_GROUPED =
  "Live status, kill switch, and deployment controls first. Scheduler, notifications, and journal stay under Advanced.";

/** What Live status leads with while the release is paper-only, and while Krellbot is checking. */
const STATUS_PAPER_ONLY = "Live trading is disabled in this paper-only release.";
const STATUS_CHECKING = "Live trading stays off until Krellbot confirms what this release allows.";
/** What Live status leads with once the new session allows live trading, before Operations reads it. */
const STATUS_LIVE_UNREAD =
  "Since Krellbot reconnected, it has not read whether live trading is turned on for this workstation.";
/** What Live status says once this session allows live trading and Operations' read has it turned off. */
const STATUS_LIVE_OFF = "Live trading is not turned on for this workstation.";
/** What Operations' read says while live trading is turned on: the grants stored, or that there are none. */
const READ_GRANT = "Stored operator grants for kraken SUIUSD.";
const READ_NO_GRANT = "No operator grant is on file.";
/** A grant Operations showed before the reconnect, under its label. */
const GRANT_READ_BEFORE_RECONNECT = "Read before Krellbot reconnected: stored operator grants for kraken SUIUSD.";
/** Live status always ends with this. */
const PROMO_DEFERRED = "Changing settings or adding an operator grant cannot enable live orders.";
/** What the paper-only copy says on Operations, and no other set says. */
const PAPER_ONLY_CLAIM = /paper[- ]only|paper ticks only|live trading unavailable/i;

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

const ARM_CONTROLS = [
  "live-arm-confirm-venue",
  "live-arm-confirm-revision",
  "live-arm-confirm-live",
  "live-arm-confirm-submit",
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

/** A stored operator grant, as the engine lists it in its live block. */
const STORED_GRANT = { venue: "kraken", pair: "SUIUSD" } as const;

/** Operations' read has live trading turned on, with a stored grant or none; what it then says. */
const LIVE_TURNED_ON: ReadonlyArray<[string, OperationsViewModel["live"]["authorized"], string]> = [
  ["a stored grant", [STORED_GRANT], READ_GRANT],
  ["no grant", [], READ_NO_GRANT],
];

/** A release read that has not answered: still on its way, or failed. */
const UNANSWERED_RELEASE_READS: ReadonlyArray<[string, () => Promise<LiveWizardHonesty>]> = [
  ["is still on its way", () => new Promise<never>(() => undefined)],
  ["has failed", () => Promise.reject(new Error("engine unavailable"))],
];

function operationsView(
  release: Release,
  live: Partial<OperationsViewModel["live"]> = {},
  deployment: Partial<DeploymentRow> = {},
): OperationsViewModel {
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
      ...live,
    },
    deployments: [{ ...DEPLOYMENT, ...deployment }],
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

function sectionTitle(testId: string): string | null | undefined {
  return screen.getByTestId(`${testId}-toggle`).querySelector(".kbot-disclosure__title")?.textContent;
}

function sectionSummary(testId: string): string | null | undefined {
  return screen.getByTestId(`${testId}-toggle`).querySelector(".kbot-disclosure__lede")?.textContent;
}

function opsSubtitle(): string | null | undefined {
  return document.querySelector(".kbot-ops__pagesub")?.textContent;
}

/** Everything a disclosure section says: its title, its summary and its body, open or not. */
function sectionText(testId: string): string {
  return screen.getByTestId(testId).textContent ?? "";
}

function liveStatus(): HTMLElement {
  return screen.getByTestId("ops-live-status");
}

/**
 * Live status says `line`; then, when `grantReadBefore`, the grant Operations
 * showed before the reconnect, under the label that says so; then, when
 * `current` is given, what Operations' read from this session says, with no
 * label; then that no setting or grant can enable live orders. It says
 * nothing else, so a grant appears only where one of those puts it.
 */
function expectLiveStatus(
  line: string,
  { grantReadBefore, current }: { grantReadBefore: boolean; current?: string },
): void {
  const status = liveStatus();
  const parts = [line, grantReadBefore ? GRANT_READ_BEFORE_RECONNECT : null, current ?? null, PROMO_DEFERRED];
  expect(status.textContent).toBe(parts.filter((part) => part !== null).join(" "));
  const label = within(status).queryByTestId("ops-live-status-before-reconnect");
  if (grantReadBefore) {
    expect(label?.textContent).toBe(GRANT_READ_BEFORE_RECONNECT);
  } else {
    expect(label).toBeNull();
  }
  const read = within(status).queryByTestId("ops-live-status-read");
  if (current !== undefined) {
    expect(read?.textContent).toBe(current);
  } else {
    expect(read).toBeNull();
  }
}

/** Live status, Scheduler and Home restore make no paper-only claim; nor does Live authorization's summary, when it is drawn. */
function expectNoPaperOnlyClaim(): void {
  expect(liveStatus().textContent).not.toMatch(PAPER_ONLY_CLAIM);
  expect(sectionText("ops-scheduler-panel")).not.toMatch(PAPER_ONLY_CLAIM);
  expect(sectionText("ops-home-restore-panel")).not.toMatch(PAPER_ONLY_CLAIM);
  if (screen.queryByTestId("ops-live-authorization-panel") !== null) {
    expect(sectionSummary("ops-live-authorization-panel")).not.toMatch(PAPER_ONLY_CLAIM);
  }
}

function requestPath(input: unknown): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.pathname;
  return new URL((input as Request).url).pathname;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** `GET /api/v1/trust` answers 503, as it does while the engine cannot answer. */
function trustReadAnswers503(): void {
  fetchSpy.mockImplementation(async (input: unknown) => {
    if (requestPath(input) === "/api/v1/trust") {
      return json({ detail: "engine unavailable" }, 503);
    }
    throw new Error("no network in this test");
  });
}

function trustReads(): number {
  return fetchSpy.mock.calls.filter((call) => requestPath(call[0]) === "/api/v1/trust").length;
}

/** Waits until the release read has been refused, and the page has settled. */
async function trustReadRefused(): Promise<void> {
  await waitFor(() => expect(trustReads()).toBeGreaterThan(0));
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

function deferred<T>(): {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (error: Error) => void;
} {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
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

/* ------------------------------------------------------------------ */
/* Deploy: the workstation as the app mounts it, behind a fake engine */
/* ------------------------------------------------------------------ */

type DeployEngine = {
  /** `GET /api/v1/operations/live-authorization`, which the live arm reads. */
  liveAuthorization: () => Promise<Response>;
  /** `POST /api/v1/commands`: a preflight or a live arm. Nothing else may send one. */
  command?: (command: string) => Promise<Response>;
  /** `GET /api/v1/trust`, when the release read goes over HTTP. */
  trust?: () => Promise<Response>;
};

/** Deploy's panels read this engine through a fake fetch; nothing else answers. */
function deployEngine(engine: DeployEngine): void {
  fetchSpy.mockImplementation(async (input: unknown, init?: RequestInit) => {
    const path = requestPath(input).split("?")[0];
    const method = init?.method ?? "GET";
    if (method === "GET" && path === "/api/v1/operations/live-authorization") {
      return engine.liveAuthorization();
    }
    if (method === "GET" && path === "/api/v1/operations/live-guardrails") {
      return json(guardrails());
    }
    if (method === "GET" && path === "/api/v1/trust" && engine.trust !== undefined) {
      return engine.trust();
    }
    if (method === "POST" && path === "/api/v1/commands" && engine.command !== undefined) {
      return engine.command((JSON.parse(String(init?.body)) as { command: string }).command);
    }
    throw new Error("no network in this test");
  });
}

/** The commands the page posted, by name. */
function commandsPosted(): string[] {
  return fetchSpy.mock.calls
    .filter(([input, init]) => requestPath(input) === "/api/v1/commands" && init?.method === "POST")
    .map(([, init]) => (JSON.parse(String(init?.body)) as { command: string }).command);
}

/** The reads Deploy's panels make: the arm's authorization, the guardrails and the release. */
function deployReads(): string[] {
  return fetchSpy.mock.calls
    .filter(([, init]) => (init?.method ?? "GET") === "GET")
    .map(([input]) => requestPath(input).split("?")[0])
    .filter((path) =>
      [
        "/api/v1/operations/live-authorization",
        "/api/v1/operations/live-guardrails",
        "/api/v1/trust",
      ].includes(path),
    );
}

/** Every request on the page that was not a read. */
function writesSent(): string[] {
  return fetchSpy.mock.calls
    .filter(([, init]) => (init?.method ?? "GET") !== "GET")
    .map(([input, init]) => `${init?.method} ${requestPath(input)}`);
}

/**
 * Mounts the workstation under the release read, as the app does, and opens
 * Deploy. Without `getTrust`, the release read goes over HTTP.
 */
async function openDeploy(getTrust?: () => Promise<LiveWizardHonesty>): Promise<void> {
  render(
    <ReleasePolicyProvider
      sessionReady={Promise.resolve(true)}
      client={getTrust === undefined ? undefined : { getTrust }}
    >
      <WorkstationShell />
      <Reconnect />
    </ReleasePolicyProvider>,
  );
  clickShellNav("Deploy");
  await screen.findByTestId("live-guardrails-ok");
}

function deploySection(): {
  section: HTMLElement;
  toggle: HTMLButtonElement;
  body: HTMLElement;
} {
  return {
    section: screen.getByTestId("deploy-live-section"),
    toggle: screen.getByTestId("deploy-live-section-toggle") as HTMLButtonElement,
    body: screen.getByTestId("deploy-live-section-body"),
  };
}

/** Both of Deploy's live-only forms, whole, inside the section's body and nowhere else. */
function expectBothFormsIn(body: HTMLElement): void {
  for (const id of [...PREFLIGHT_CONTROLS, ...ARM_CONTROLS]) {
    expect(body.contains(screen.getByTestId(id)), id).toBe(true);
    expect(screen.getAllByTestId(id), id).toHaveLength(1);
  }
  expect(body.contains(screen.getByTestId("live-arm-confirm-panel"))).toBe(true);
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
    // The subtitle no longer sends anyone to Advanced for live authorization.
    expect(opsSubtitle()).toBe(OPS_SUB_GROUPED);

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
    expect(writesSent()).toEqual([]);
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

  it.each(LIVE_TURNED_ON)(
    "Live status leads with the paper-only line, as the heading does, when an older engine's read carries no release policy and has live trading turned on, with %s",
    async (_, authorized, read) => {
      const answer = deferred<LiveWizardHonesty>();
      const getTrust = vi.fn(() => answer.promise);
      const client = operationsClient(null);
      vi.mocked(client.getOperations).mockResolvedValue(operationsView(null, { live_enabled: true, authorized }));
      render(
        <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
          <Operations client={client} onOpenDeploy={vi.fn()} />
        </ReleasePolicyProvider>,
      );
      await screen.findByTestId("ops-scheduler-install");
      await waitFor(() => expect(getTrust).toHaveBeenCalled());
      // The engine answers the release read for this session: a paper-only build.
      await act(async () => {
        answer.resolve(trust(true));
      });

      expect(sectionTitle("ops-live-section")).toBe(HEADING);
      // Operations' read follows the lead, with no label: it is from this session.
      expectLiveStatus(STATUS_PAPER_ONLY, { grantReadBefore: false, current: read });
      expect(commandsSent(client)).toBe(0);
    },
  );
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
    // And the subtitle says where it is, as today.
    expect(opsSubtitle()).toBe(OPS_SUB_IN_PLACE);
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

  it("before the first release read lands, Operations' own live answer does not place the controls", async () => {
    const firstAnswer = deferred<LiveWizardHonesty>();
    const getTrust = vi.fn(() => firstAnswer.promise);
    const client = operationsClient("live_allowed");
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <Operations client={client} onOpenDeploy={vi.fn()} />
      </ReleasePolicyProvider>,
    );
    const card = await screen.findByTestId("ops-deployment-kraken-SUIUSD");
    await waitFor(() => expect(getTrust).toHaveBeenCalled());
    // Operations read "live allowed", but the engine has not answered the
    // release read for this session: the controls stay grouped, collapsed.
    expect(sectionTitle("ops-live-section")).toBe(HEADING);
    expect(screen.getByTestId("ops-live-section-body").hidden).toBe(true);
    expect(within(card).queryByRole("button", { name: "Promote to live candidate" })).toBeNull();
    expect(opsSubtitle()).toBe(OPS_SUB_GROUPED);

    // Once it answers for this session that live trading is allowed, they go to their normal place.
    await act(async () => {
      firstAnswer.resolve(trust(false));
    });
    await waitFor(() => expect(screen.queryByTestId("ops-live-section")).toBeNull());
    expect(within(card).getByRole("button", { name: "Promote to live candidate" })).toBeDefined();
    expect(opsSubtitle()).toBe(OPS_SUB_IN_PLACE);
    expect(commandsSent(client)).toBe(0);
  });

  it("when the first release read fails, keeps the paper-only heading, so the page says one thing", async () => {
    trustReadAnswers503();
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)}>
        <Operations client={operationsClient(null)} onOpenDeploy={vi.fn()} />
      </ReleasePolicyProvider>,
    );
    await screen.findByTestId("ops-live-section");
    await trustReadRefused();

    expect(sectionTitle("ops-live-section")).toBe(HEADING);
    expect(screen.getByTestId("ops-live-section-toggle").textContent).not.toMatch(CLAIMS_NEITHER);
    expect(screen.queryByText(UNCONFIRMED_HEADING)).toBeNull();
    expect(screen.getByTestId("ops-live-status").textContent).toContain(
      "Live trading is disabled in this paper-only release.",
    );
    expect(screen.getByTestId("ops-live-section-body").hidden).toBe(true);
  });

  it("before the first release read lands, Live status and the summaries say what the paper-only heading says, though Operations read live", async () => {
    const getTrust = vi.fn(() => new Promise<never>(() => undefined));
    const client = operationsClient("live_allowed");
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <Operations client={client} onOpenDeploy={vi.fn()} />
      </ReleasePolicyProvider>,
    );
    await screen.findByTestId("ops-live-section");
    await waitFor(() => expect(getTrust).toHaveBeenCalled());
    await screen.findByTestId("ops-scheduler-install");
    expect(sectionTitle("ops-live-section")).toBe(HEADING);
    expectLiveStatus(STATUS_PAPER_ONLY, { grantReadBefore: false });
    expect(sectionSummary("ops-scheduler-panel")).toBe(
      "Needed for armed paper runs to check on their own. Paper ticks only in this release.",
    );
    expect(sectionText("ops-scheduler-panel")).toContain(
      "Installs the OS hourly tick unit, then enables it on this machine. Paper ticks only in this release.",
    );
    expect(sectionSummary("ops-home-restore-panel")).toBe(
      "Restore a local backup into an empty home. Engages the restore fence; never live-ready on paper-only.",
    );
    expect(commandsSent(client)).toBe(0);
  });

  describe.each(UNANSWERED_RELEASE_READS)("while the first release read %s", (_, firstRead) => {
    it.each(LIVE_TURNED_ON)(
      "Live status leads with the paper-only line, as the heading does, though Operations read live trading turned on, with %s",
      async (_, authorized, read) => {
        const getTrust = vi.fn(firstRead);
        const client = operationsClient("live_allowed");
        vi.mocked(client.getOperations).mockResolvedValue(
          operationsView("live_allowed", { live_enabled: true, authorized }),
        );
        render(
          <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
            <Operations client={client} onOpenDeploy={vi.fn()} />
          </ReleasePolicyProvider>,
        );
        await screen.findByTestId("ops-live-section");
        await waitFor(() => expect(getTrust).toHaveBeenCalled());
        await screen.findByTestId("ops-scheduler-install");
        await act(async () => {
          await new Promise((resolve) => setTimeout(resolve, 0));
        });

        expect(sectionTitle("ops-live-section")).toBe(HEADING);
        // Operations' read follows the lead, with no label: it is from this session.
        expectLiveStatus(STATUS_PAPER_ONLY, { grantReadBefore: false, current: read });
        expect(sectionSummary("ops-scheduler-panel")).toBe(
          "Needed for armed paper runs to check on their own. Paper ticks only in this release.",
        );
        expect(commandsSent(client)).toBe(0);
      },
    );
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

  it("ignores a live answer Operations read before the reconnect, through a delayed and a failed refresh, then groups as paper-only once the new session says so", async () => {
    const afterReconnect = deferred<LiveWizardHonesty>();
    const getTrust = vi
      .fn<() => Promise<LiveWizardHonesty>>()
      .mockResolvedValueOnce(trust(false))
      .mockReturnValueOnce(afterReconnect.promise);
    const client = operationsClient("live_allowed");
    // The first engine has live trading turned on and an operator grant stored.
    const firstEngine = operationsView("live_allowed", { live_enabled: true, authorized: [STORED_GRANT] });
    // The engine it reconnects to is a paper-only build: live trading is never
    // turned on there, and the grant stays stored in the home.
    const reconnectedEngine = operationsView("paper_only", { authorized: [STORED_GRANT] });
    // Operations' reads: answered at first, then slow from the refresh on,
    // then failing, then answered by the engine it reconnected to. Its own
    // five-second refresh may read in between.
    const delayed = deferred<OperationsViewModel>();
    let operationsReads: "answer" | "delay" | "fail" | "reconnected" = "answer";
    vi.mocked(client.getOperations).mockImplementation(() => {
      if (operationsReads === "answer") return Promise.resolve(firstEngine);
      if (operationsReads === "delay") return delayed.promise;
      if (operationsReads === "fail") return Promise.reject(new Error("engine unavailable"));
      return Promise.resolve(reconnectedEngine);
    });
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <Operations client={client} onOpenDeploy={vi.fn()} />
        <Reconnect />
      </ReleasePolicyProvider>,
    );
    // The first engine allows live trading, and Operations read the same:
    // the controls sit in their normal place.
    await waitFor(() => expect(screen.queryByTestId("ops-live-section")).toBeNull());
    const card = await screen.findByTestId("ops-deployment-kraken-SUIUSD");
    expect(within(card).getByRole("button", { name: "Promote to live candidate" })).toBeDefined();
    expect(opsSubtitle()).toBe(OPS_SUB_IN_PLACE);
    // Live status shows that engine's grant as it is now, with no label.
    expect(liveStatus().textContent).toBe(`Stored operator grants for kraken SUIUSD. ${PROMO_DEFERRED}`);
    expect(screen.queryByTestId("ops-live-status-before-reconnect")).toBeNull();

    // A refresh starts, and before it answers the shell reconnects.
    operationsReads = "delay";
    await waitFor(() => expect((screen.getByTestId("ops-refresh") as HTMLButtonElement).disabled).toBe(false));
    const readsBefore = vi.mocked(client.getOperations).mock.calls.length;
    fireEvent.click(screen.getByTestId("ops-refresh"));
    expect(vi.mocked(client.getOperations).mock.calls.length).toBe(readsBefore + 1);
    fireEvent.click(screen.getByTestId("reconnect"));
    expect(getTrust).toHaveBeenCalledTimes(2);

    // Operations' last answer is from the session before: it places nothing.
    const expectNeutral = (): void => {
      expect(sectionTitle("ops-live-section")).toBe(UNCONFIRMED_HEADING);
      expect(sectionSummary("ops-live-section")).toBe(`${OPS_CONTENTS} ${UNCONFIRMED_NOTE}`);
      expect(screen.getByTestId("ops-live-section-toggle").getAttribute("aria-expanded")).toBe("false");
      const body = screen.getByTestId("ops-live-section-body");
      expect(body.hidden).toBe(true);
      expect(body.contains(screen.getByTestId("ops-promote-kraken-SUIUSD"))).toBe(true);
      expect(body.contains(screen.getByTestId("ops-live-authorization"))).toBe(true);
      expect(
        within(screen.getByTestId("ops-deployment-kraken-SUIUSD")).queryByRole("button", {
          name: "Promote to live candidate",
        }),
      ).toBeNull();
      expect(screen.queryByTestId("ops-live-authorization-panel")).toBeNull();
      expect(opsSubtitle()).toBe(OPS_SUB_GROUPED);
      // Live status says what the heading says: Krellbot is checking. It
      // claims nothing about the engine it reached, and keeps the grant it
      // read before the reconnect only under a label that says so.
      expectLiveStatus(STATUS_CHECKING, { grantReadBefore: true });
      expect(liveStatus().textContent).not.toMatch(/paper[- ]only/i);
      expect(liveStatus().textContent).not.toContain("not turned on");
    };
    expectNeutral();

    // The delayed refresh lands now. It was read before the reconnect, so it
    // still places nothing.
    await act(async () => {
      delayed.resolve(firstEngine);
    });
    expectNeutral();

    // The next refresh fails: the facts Operations last read stay on screen,
    // marked stale, and still place nothing.
    operationsReads = "fail";
    await waitFor(() => expect((screen.getByTestId("ops-refresh") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId("ops-refresh"));
    expect((await screen.findByTestId("ops-stale-warning")).textContent).toContain("engine unavailable");
    // The warning says the refresh failed; the label still says when the grant was read.
    expect(within(liveStatus()).getByTestId("ops-live-status-before-reconnect").textContent).toBe(
      GRANT_READ_BEFORE_RECONNECT,
    );
    expectNeutral();

    // The engine it reconnected to answers: a paper-only build. Operations'
    // own read is still the stale one.
    await act(async () => {
      afterReconnect.resolve(trust(true));
    });
    expect(sectionTitle("ops-live-section")).toBe(HEADING);
    expect(sectionSummary("ops-live-section")).toBe(OPS_CONTENTS);
    expect(screen.getByTestId("ops-live-section-body").hidden).toBe(true);
    expect(
      within(screen.getByTestId("ops-deployment-kraken-SUIUSD")).queryByRole("button", {
        name: "Promote to live candidate",
      }),
    ).toBeNull();
    expect(screen.getByTestId("ops-stale-warning")).toBeDefined();
    expect(commandsSent(client)).toBe(0);
    // Live status says it too, and keeps the grant labelled until Operations
    // reads in this session.
    expectLiveStatus(STATUS_PAPER_ONLY, { grantReadBefore: true });

    // Operations reads in this session: Live status shows that read's own
    // facts, with no label. Live trading is not turned on there, so no grant
    // is listed, as before any reconnect.
    operationsReads = "reconnected";
    await waitFor(() => expect((screen.getByTestId("ops-refresh") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId("ops-refresh"));
    await waitFor(() => expect(screen.queryByTestId("ops-stale-warning")).toBeNull());
    expectLiveStatus(STATUS_PAPER_ONLY, { grantReadBefore: false });
    expect(liveStatus().textContent).not.toContain("kraken SUIUSD");
    expect(sectionTitle("ops-live-section")).toBe(HEADING);
    expect(commandsSent(client)).toBe(0);
  });

  it("after a reconnect to a build that allows live trading, makes no paper-only claim while Operations' refresh is still on its way", async () => {
    const afterReconnect = deferred<LiveWizardHonesty>();
    const getTrust = vi
      .fn<() => Promise<LiveWizardHonesty>>()
      .mockResolvedValueOnce(trust(true))
      .mockReturnValueOnce(afterReconnect.promise);
    const client = operationsClient("paper_only");
    // Live authorization reads the engine it is on: the first is a paper-only
    // build, the one it reconnects to allows live trading.
    vi.mocked(client.getLiveAuthorization!)
      .mockResolvedValueOnce(liveAuthorization("paper_only"))
      .mockResolvedValue(liveAuthorization("live_allowed"));
    // A grant is stored in the home. The paper-only build never turns live
    // trading on, so Live status never lists it, before the reconnect or after.
    const firstEngine = operationsView("paper_only", { authorized: [STORED_GRANT] });
    // Operations' reads: answered by the first engine, then slow from the
    // refresh on, then answered by the engine it reconnected to.
    const delayed = deferred<OperationsViewModel>();
    let operationsReads: "answer" | "delay" | "reconnected" = "answer";
    vi.mocked(client.getOperations).mockImplementation(() => {
      if (operationsReads === "answer") return Promise.resolve(firstEngine);
      if (operationsReads === "delay") return delayed.promise;
      return Promise.resolve(operationsView("live_allowed"));
    });
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <Operations client={client} onOpenDeploy={vi.fn()} />
        <Reconnect />
      </ReleasePolicyProvider>,
    );
    // The first engine is a paper-only build, and Operations read the same.
    await screen.findByTestId("ops-live-auth-paper-only");
    await screen.findByTestId("ops-scheduler-install");
    expect(sectionTitle("ops-live-section")).toBe(HEADING);
    expectLiveStatus(STATUS_PAPER_ONLY, { grantReadBefore: false });
    expect(sectionText("ops-scheduler-panel")).toContain("Paper ticks only in this release.");

    // A refresh starts, and before it answers the shell reconnects.
    operationsReads = "delay";
    await waitFor(() => expect((screen.getByTestId("ops-refresh") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId("ops-refresh"));
    fireEvent.click(screen.getByTestId("reconnect"));
    expect(getTrust).toHaveBeenCalledTimes(2);

    // Until the engine answers, the paper-only read from before the reconnect
    // claims nothing, here or in the panels.
    expect(sectionTitle("ops-live-section")).toBe(UNCONFIRMED_HEADING);
    expectLiveStatus(STATUS_CHECKING, { grantReadBefore: false });
    expectNoPaperOnlyClaim();

    // The engine it reached allows live trading. Operations' refresh is still
    // on its way, so the controls go to their normal place and nothing on the
    // page says paper-only, nor what that engine has turned on.
    await act(async () => {
      afterReconnect.resolve(trust(false));
    });
    expect(screen.queryByTestId("ops-live-section")).toBeNull();
    expect(
      within(screen.getByTestId("ops-deployment-kraken-SUIUSD")).getByRole("button", {
        name: "Promote to live candidate",
      }),
    ).toBeDefined();
    expectLiveStatus(STATUS_LIVE_UNREAD, { grantReadBefore: false });
    expect(sectionSummary("ops-live-authorization-panel")).toBe(
      "Grant or revoke live venue authorization for one venue and pair.",
    );
    expect(sectionSummary("ops-scheduler-panel")).toBe(
      "Needed for armed paper runs to check on their own. It checks live arms too.",
    );
    expect(sectionSummary("ops-home-restore-panel")).toBe(
      "Restore a local backup into an empty home. Engages the restore fence; never live-ready straight after a restore.",
    );
    expectNoPaperOnlyClaim();

    // The delayed refresh lands. It was read before the reconnect, so it
    // changes none of that.
    await act(async () => {
      delayed.resolve(firstEngine);
    });
    expect(screen.queryByTestId("ops-live-section")).toBeNull();
    expectLiveStatus(STATUS_LIVE_UNREAD, { grantReadBefore: false });
    expectNoPaperOnlyClaim();

    // Operations reads in this session: Live status shows that read's own facts.
    operationsReads = "reconnected";
    await waitFor(() => expect((screen.getByTestId("ops-refresh") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId("ops-refresh"));
    await waitFor(() =>
      expect(liveStatus().textContent).toBe(`Live trading is not turned on for this workstation. ${PROMO_DEFERRED}`),
    );
    expectNoPaperOnlyClaim();
    expect(commandsSent(client)).toBe(0);
  });

  it("when the new session's release read fails, Live status says Krellbot is checking, as the heading does, though Operations' own new read says paper-only", async () => {
    // The shipped paper-only build, before and after the reconnect.
    const getTrust = vi
      .fn<() => Promise<LiveWizardHonesty>>()
      .mockResolvedValueOnce(trust(true))
      .mockRejectedValueOnce(new Error("engine unavailable"));
    const client = operationsClient("paper_only");
    // Only Operations' reads after the reconnect have new buys paused, so the
    // page shows when its read in the new session has landed.
    let entriesPaused = false;
    vi.mocked(client.getOperations).mockImplementation(() =>
      Promise.resolve(operationsView("paper_only", {}, { entries_paused: entriesPaused })),
    );
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <Operations client={client} onOpenDeploy={vi.fn()} />
        <Reconnect />
      </ReleasePolicyProvider>,
    );
    await screen.findByTestId("ops-live-auth-paper-only");
    await screen.findByTestId("ops-scheduler-install");
    expect(sectionTitle("ops-live-section")).toBe(HEADING);
    expectLiveStatus(STATUS_PAPER_ONLY, { grantReadBefore: false });

    fireEvent.click(screen.getByTestId("reconnect"));
    await waitFor(() => expect(getTrust).toHaveBeenCalledTimes(2));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    // Operations reads again, in the new session: the engine says paper-only.
    entriesPaused = true;
    await waitFor(() => expect((screen.getByTestId("ops-refresh") as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId("ops-refresh"));
    const card = screen.getByTestId("ops-deployment-kraken-SUIUSD");
    await waitFor(() => expect(within(card).getByText("paused")).toBeDefined());

    // The release read has not answered for this session, so the heading
    // claims neither posture; Live status and the panels say the same.
    expect(sectionTitle("ops-live-section")).toBe(UNCONFIRMED_HEADING);
    expectLiveStatus(STATUS_CHECKING, { grantReadBefore: false });
    expectNoPaperOnlyClaim();
    expect(sectionSummary("ops-scheduler-panel")).toBe("Needed for armed paper runs to check on their own.");
    expect(commandsSent(client)).toBe(0);
  });

  describe.each(UNANSWERED_RELEASE_READS)("when the new session's release read %s", (_, releaseRead) => {
    it.each(LIVE_TURNED_ON)(
      "Live status says Krellbot is checking, as the heading does, though Operations answers first that the engine it reached has live trading turned on, with %s",
      async (_, authorized, read) => {
        // The shipped paper-only build before the reconnect; after it, the
        // release read does not answer.
        const getTrust = vi
          .fn<() => Promise<LiveWizardHonesty>>()
          .mockResolvedValueOnce(trust(true))
          .mockImplementationOnce(releaseRead);
        const client = operationsClient("paper_only");
        // The engine it reconnects to allows live trading and has it turned
        // on. Only Operations' reads from that engine have new buys paused,
        // so the page shows when its read in the new session has landed.
        let reconnected = false;
        vi.mocked(client.getOperations).mockImplementation(() =>
          Promise.resolve(
            reconnected
              ? operationsView("live_allowed", { live_enabled: true, authorized }, { entries_paused: true })
              : operationsView("paper_only"),
          ),
        );
        render(
          <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
            <Operations client={client} onOpenDeploy={vi.fn()} />
            <Reconnect />
          </ReleasePolicyProvider>,
        );
        await screen.findByTestId("ops-live-auth-paper-only");
        await screen.findByTestId("ops-scheduler-install");
        expect(sectionTitle("ops-live-section")).toBe(HEADING);
        expectLiveStatus(STATUS_PAPER_ONLY, { grantReadBefore: false });

        fireEvent.click(screen.getByTestId("reconnect"));
        await waitFor(() => expect(getTrust).toHaveBeenCalledTimes(2));
        await act(async () => {
          await new Promise((resolve) => setTimeout(resolve, 0));
        });

        // Operations reads again, in the new session, before the release read answers.
        reconnected = true;
        await waitFor(() => expect((screen.getByTestId("ops-refresh") as HTMLButtonElement).disabled).toBe(false));
        fireEvent.click(screen.getByTestId("ops-refresh"));
        const card = screen.getByTestId("ops-deployment-kraken-SUIUSD");
        await waitFor(() => expect(within(card).getByText("paused")).toBeDefined());

        // The heading claims neither posture, and Live status leads with the
        // same. That read follows, with no label: it is from this session.
        expect(sectionTitle("ops-live-section")).toBe(UNCONFIRMED_HEADING);
        expectLiveStatus(STATUS_CHECKING, { grantReadBefore: false, current: read });
        expectNoPaperOnlyClaim();
        expect(commandsSent(client)).toBe(0);
      },
    );
  });
});

describe("Live status in every posture, for Operations' read from this session or from before the reconnect", () => {
  // Operations' reads here carry no release policy of their own, so after
  // the reconnect the release read alone decides the posture: paper-only,
  // still checking (it has not answered), or live trading allowed.
  const RELEASE_READ_AFTER: Record<
    LiveSectionPosture,
    { answer: () => Promise<LiveWizardHonesty>; heading: string | null }
  > = {
    paper_only: { answer: async () => trust(true), heading: HEADING },
    unconfirmed: { answer: () => new Promise<never>(() => undefined), heading: UNCONFIRMED_HEADING },
    live_allowed: { answer: async () => trust(false), heading: null },
  };
  /** Operations' read: live trading turned off with a grant stored, or turned on with a stored grant or none. */
  const LIVE_BLOCKS: Record<"off" | "on with a grant" | "on with no grant", Partial<OperationsViewModel["live"]>> = {
    off: { live_enabled: false, authorized: [STORED_GRANT] },
    "on with a grant": { live_enabled: true, authorized: [STORED_GRANT] },
    "on with no grant": { live_enabled: true, authorized: [] },
  };
  type Row = [
    LiveSectionPosture,
    "current" | "earlier",
    keyof typeof LIVE_BLOCKS,
    string,
    { grantReadBefore: boolean; current?: string },
  ];
  // posture, Operations' read, live trading on it, Live status's lead, what follows the lead
  const ROWS: ReadonlyArray<Row> = [
    ["paper_only", "current", "off", STATUS_PAPER_ONLY, { grantReadBefore: false }],
    ["paper_only", "current", "on with a grant", STATUS_PAPER_ONLY, { grantReadBefore: false, current: READ_GRANT }],
    ["paper_only", "current", "on with no grant", STATUS_PAPER_ONLY, { grantReadBefore: false, current: READ_NO_GRANT }],
    ["paper_only", "earlier", "off", STATUS_PAPER_ONLY, { grantReadBefore: false }],
    ["paper_only", "earlier", "on with a grant", STATUS_PAPER_ONLY, { grantReadBefore: true }],
    ["paper_only", "earlier", "on with no grant", STATUS_PAPER_ONLY, { grantReadBefore: false }],
    ["unconfirmed", "current", "off", STATUS_CHECKING, { grantReadBefore: false }],
    ["unconfirmed", "current", "on with a grant", STATUS_CHECKING, { grantReadBefore: false, current: READ_GRANT }],
    ["unconfirmed", "current", "on with no grant", STATUS_CHECKING, { grantReadBefore: false, current: READ_NO_GRANT }],
    ["unconfirmed", "earlier", "off", STATUS_CHECKING, { grantReadBefore: false }],
    ["unconfirmed", "earlier", "on with a grant", STATUS_CHECKING, { grantReadBefore: true }],
    ["unconfirmed", "earlier", "on with no grant", STATUS_CHECKING, { grantReadBefore: false }],
    ["live_allowed", "current", "off", STATUS_LIVE_OFF, { grantReadBefore: false }],
    ["live_allowed", "current", "on with a grant", READ_GRANT, { grantReadBefore: false }],
    ["live_allowed", "current", "on with no grant", READ_NO_GRANT, { grantReadBefore: false }],
    ["live_allowed", "earlier", "off", STATUS_LIVE_UNREAD, { grantReadBefore: false }],
    ["live_allowed", "earlier", "on with a grant", STATUS_LIVE_UNREAD, { grantReadBefore: true }],
    ["live_allowed", "earlier", "on with no grant", STATUS_LIVE_UNREAD, { grantReadBefore: false }],
  ];

  it.each(ROWS)("%s posture, %s read, live trading %s", async (posture, read, live, line, after) => {
    // The shipped paper-only build answers first; after the reconnect, the
    // release read answers for the posture, or not at all.
    const getTrust = vi
      .fn<() => Promise<LiveWizardHonesty>>()
      .mockResolvedValueOnce(trust(true))
      .mockImplementationOnce(RELEASE_READ_AFTER[posture].answer);
    const client = operationsClient(null);
    // Both engines answer Operations the same, but only reads taken after
    // the reconnect have new buys paused, so the page shows when one lands.
    let reconnected = false;
    vi.mocked(client.getOperations).mockImplementation(() =>
      Promise.resolve(operationsView(null, LIVE_BLOCKS[live], { entries_paused: reconnected })),
    );
    render(
      <ReleasePolicyProvider sessionReady={Promise.resolve(true)} client={{ getTrust }}>
        <Operations client={client} onOpenDeploy={vi.fn()} />
        <Reconnect />
      </ReleasePolicyProvider>,
    );
    await screen.findByTestId("ops-live-status");
    await waitFor(() => expect(getTrust).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByTestId("reconnect"));
    await waitFor(() => expect(getTrust).toHaveBeenCalledTimes(2));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    if (read === "current") {
      reconnected = true;
      await waitFor(() => expect((screen.getByTestId("ops-refresh") as HTMLButtonElement).disabled).toBe(false));
      fireEvent.click(screen.getByTestId("ops-refresh"));
      const card = screen.getByTestId("ops-deployment-kraken-SUIUSD");
      await waitFor(() => expect(within(card).getByText("paused")).toBeDefined());
    }

    // The section's heading shows the posture; once live trading is allowed, no section is drawn.
    const { heading } = RELEASE_READ_AFTER[posture];
    if (heading === null) {
      expect(screen.queryByTestId("ops-live-section")).toBeNull();
    } else {
      expect(sectionTitle("ops-live-section")).toBe(heading);
    }
    expectLiveStatus(line, after);
    expect(commandsSent(client)).toBe(0);
  });
});

describe("Deploy while the engine says the release is paper-only", () => {
  it("groups the live preflight form and the live arm in one collapsed section, and keeps the reasons in view", async () => {
    deployEngine({ liveAuthorization: async () => json(liveAuthorization("paper_only")) });
    await openDeploy(vi.fn(async () => trust(true)));
    await screen.findByTestId("live-arm-confirm-paper-only");
    const { section, toggle, body } = deploySection();
    expect(sectionTitle("deploy-live-section")).toBe(HEADING);
    expect(sectionSummary("deploy-live-section")).toBe(DEPLOY_CONTENTS);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getAllByText(HEADING)).toHaveLength(1);
    expect(screen.getAllByTestId("deploy-live-section")).toHaveLength(1);
    expect(body.hidden).toBe(true);

    // Both forms sit in that one section, whole, and nowhere else.
    expectBothFormsIn(body);
    // Collapsed, neither is in reach.
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Arm live" })).toBeNull();

    // What preflight is, which venues can trade live, the guardrails and why
    // live is off stay in view, outside the section; the section comes last.
    const panel = screen.getByTestId("live-preflight-panel");
    expect(section.contains(panel)).toBe(false);
    expect(within(panel).getByRole("heading", { name: "Live preflight" })).toBeDefined();
    expect(panel.textContent).toContain("A preflight check cannot place an order or enable live trading.");
    const venues = screen.getByRole("table", { name: "Where live trading is possible" });
    expect(panel.contains(venues)).toBe(true);
    expect(within(venues).getByRole("row", { name: /Kraken/ }).textContent).toContain(
      "stay off while this release is paper-only",
    );
    const guardrailsPanel = screen.getByTestId("live-guardrails-panel");
    expect(section.contains(guardrailsPanel)).toBe(false);
    expect(screen.getByTestId("live-guardrails-ok").textContent).toBe(
      "Not ready: live trading is off in this release.",
    );
    expect(guardrailsPanel.nextElementSibling).toBe(section);
    expect(document.querySelector(".kbot-shell__pagesub")?.textContent).toContain(
      "Paper-only releases stay read-only and refuse live arming.",
    );
  });

  it("expands to today's forms and reasons, opens and closes from the keyboard, and sends nothing", async () => {
    deployEngine({ liveAuthorization: async () => json(liveAuthorization("paper_only")) });
    await openDeploy(vi.fn(async () => trust(true)));
    await screen.findByTestId("live-arm-confirm-paper-only");
    const { toggle, body } = deploySection();
    expect(toggle.tagName).toBe("BUTTON");
    expect(toggle.type).toBe("button");
    expect(toggle.getAttribute("aria-controls")).toBe(body.id);
    const writes = writesSent();
    const reads = deployReads();

    toggle.focus();
    press("Enter");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(toggle);
    expect(body.hidden).toBe(false);

    // The preflight form, as today: a dry run a person can run.
    const form = within(screen.getByTestId("live-preflight-form"));
    expect(form.getByRole("combobox", { name: "Venue" })).toBeDefined();
    expect(form.getByRole("textbox", { name: "Revision ID" })).toBeDefined();
    expect(form.getByRole("combobox", { name: "Mode" })).toBeDefined();
    expect((form.getByRole("button", { name: "Run preflight" }) as HTMLButtonElement).disabled).toBe(false);
    // The live arm, as today: every control disabled, with the engine's reason.
    const arm = within(screen.getByTestId("live-arm-confirm-panel"));
    expect(arm.getByRole("heading", { name: ARM_HEADING })).toBeDefined();
    expect(screen.getByTestId("live-arm-confirm-paper-only-heading").textContent).toBe(
      "Live arm is disabled in this paper-only release.",
    );
    expect(screen.getByTestId("live-arm-confirm-paper-only-reason").textContent).toBe(ENGINE_PAPER_MESSAGE);
    expect(disabledStates(ARM_CONTROLS)).toEqual(ARM_CONTROLS.map(() => true));

    press(" ");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(toggle);
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Arm live" })).toBeNull();
    for (let i = 0; i < 4; i += 1) {
      fireEvent.click(toggle);
      expect(disabledStates(ARM_CONTROLS)).toEqual(ARM_CONTROLS.map(() => true));
    }
    await act(async () => {
      await Promise.resolve();
    });
    // Opening and closing sends nothing, and the forms read nothing again.
    expect(writesSent()).toEqual(writes);
    expect(deployReads()).toEqual(reads);
    expect(commandsPosted()).toEqual([]);
  });

  it("shows a preflight answer and a preflight error outside the section, in view, even if it closed while they ran", async () => {
    const answers: Array<ReturnType<typeof deferred<Response>>> = [];
    deployEngine({
      liveAuthorization: async () => json(liveAuthorization("paper_only")),
      command: () => {
        const reply = deferred<Response>();
        answers.push(reply);
        return reply.promise;
      },
    });
    await openDeploy(vi.fn(async () => trust(true)));
    await screen.findByTestId("live-arm-confirm-paper-only");
    const { toggle, body } = deploySection();
    const panel = screen.getByTestId("live-preflight-panel");
    fireEvent.click(toggle);
    const form = within(screen.getByTestId("live-preflight-form"));
    fireEvent.change(form.getByRole("textbox", { name: "Revision ID" }), { target: { value: "rev-1" } });

    // A preflight answers while the section is closed.
    fireEvent.click(form.getByRole("button", { name: "Run preflight" }));
    expect(commandsPosted()).toEqual(["live.preflight"]);
    fireEvent.click(toggle);
    expect(body.hidden).toBe(true);
    await act(async () => {
      answers[0].resolve(
        json({
          schema_version: "1",
          ok: false,
          code: "live_disabled_paper_only_release",
          message: "live trading is disabled in this build",
        }),
      );
    });
    const answer = await screen.findByTestId("live-preflight-result");
    expect(body.contains(answer)).toBe(false);
    expect(panel.contains(answer)).toBe(true);
    expect(answer.textContent).toContain("ok: false");
    expect(body.hidden).toBe(true);

    // A second one fails while the section is closed.
    fireEvent.click(toggle);
    fireEvent.click(form.getByRole("button", { name: "Run preflight" }));
    expect(commandsPosted()).toEqual(["live.preflight", "live.preflight"]);
    fireEvent.click(toggle);
    expect(body.hidden).toBe(true);
    await act(async () => {
      answers[1].reject(new Error("network unavailable"));
    });
    const error = await screen.findByTestId("live-preflight-error");
    expect(error.textContent).toBe("Preflight request failed");
    expect(body.contains(error)).toBe(false);
    expect(panel.contains(error)).toBe(true);
    expect(screen.getAllByRole("alert")).toContain(error);
    expect(body.hidden).toBe(true);
  });

  it("keeps an arm sent from inside the section open for the rest of that session, so its answer is never hidden", async () => {
    // The release read says paper-only, while the arm's own read says live
    // trading is allowed: the arm can be sent from inside the section.
    const armAnswer = deferred<Response>();
    deployEngine({
      liveAuthorization: async () => json(liveAuthorization("live_allowed")),
      command: (command) =>
        command === "live.arm" ? armAnswer.promise : Promise.reject(new Error("no network in this test")),
    });
    const getTrust = vi
      .fn<() => Promise<LiveWizardHonesty>>()
      .mockResolvedValueOnce(trust(true))
      .mockReturnValueOnce(new Promise<never>(() => undefined));
    await openDeploy(getTrust);
    await waitFor(() =>
      expect((screen.getByTestId("live-arm-confirm-revision") as HTMLInputElement).disabled).toBe(false),
    );
    const { toggle, body } = deploySection();
    fireEvent.click(toggle);
    fireEvent.change(screen.getByTestId("live-arm-confirm-revision"), { target: { value: "rev-1" } });
    fireEvent.change(screen.getByTestId("live-arm-confirm-live"), { target: { value: "LIVE" } });
    fireEvent.click(screen.getByRole("button", { name: "Arm live" }));
    expect(commandsPosted()).toEqual(["live.arm"]);

    // The person tries to close the section while the arm is on its way.
    fireEvent.click(toggle);
    expect(body.hidden).toBe(false);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(toggle.textContent).toContain("Needs attention");
    await act(async () => {
      armAnswer.resolve(
        json({
          schema_version: "1",
          ok: false,
          code: "live_disabled_paper_only_release",
          message: "live arm refused: this is a paper-only release",
          effect: "refused",
        }),
      );
    });
    const answer = await screen.findByTestId("live-arm-confirm-result");
    expect(body.contains(answer)).toBe(true);
    expect(answer.textContent).toContain("code: live_disabled_paper_only_release");
    fireEvent.click(toggle);
    expect(body.hidden).toBe(false);

    // A reconnect ends the session it was sent in: the arm drops its answer,
    // and the section closes again when the person asks.
    fireEvent.click(screen.getByTestId("reconnect"));
    await waitFor(() => expect(screen.queryByTestId("live-arm-confirm-result")).toBeNull());
    expect(sectionTitle("deploy-live-section")).toBe(UNCONFIRMED_HEADING);
    expect(toggle.textContent).not.toContain("Needs attention");
    fireEvent.click(toggle);
    expect(body.hidden).toBe(true);
    expect(commandsPosted()).toEqual(["live.arm"]);
  });
});

describe("Deploy once the engine says the release allows live trading", () => {
  it("keeps both forms in their normal places, as today, and draws no section", async () => {
    deployEngine({ liveAuthorization: async () => json(liveAuthorization("live_allowed")) });
    await openDeploy(vi.fn(async () => trust(false)));
    await screen.findByTestId("live-arm-confirm-live-risk");
    expect(screen.queryByTestId("deploy-live-section")).toBeNull();
    expect(screen.queryByText(HEADING)).toBeNull();
    expect(screen.queryByText(UNCONFIRMED_HEADING)).toBeNull();

    // The preflight form in its panel, then the guardrails, then the live arm.
    const panel = screen.getByTestId("live-preflight-panel");
    const run = within(panel).getByRole("button", { name: "Run preflight" });
    expect(run.closest("form")?.parentElement).toBe(panel);
    const guardrailsPanel = screen.getByTestId("live-guardrails-panel");
    expect(panel.nextElementSibling).toBe(guardrailsPanel);
    expect(guardrailsPanel.nextElementSibling).toBe(screen.getByTestId("live-arm-confirm-panel"));
    expect(screen.getByRole("button", { name: "Arm live" })).toBeDefined();
    expect(commandsPosted()).toEqual([]);
  });
});

describe("Deploy before the engine's first answer, and when that read fails", () => {
  it("before the first release read lands, groups both forms under the paper-only heading", async () => {
    deployEngine({ liveAuthorization: async () => json(liveAuthorization("paper_only")) });
    const getTrust = vi.fn(() => new Promise<never>(() => undefined));
    await openDeploy(getTrust);
    await waitFor(() => expect(getTrust).toHaveBeenCalled());
    const { toggle, body } = deploySection();
    expect(sectionTitle("deploy-live-section")).toBe(HEADING);
    expect(sectionSummary("deploy-live-section")).toBe(DEPLOY_CONTENTS);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expectBothFormsIn(body);
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();
    // The arm stays disabled until the release read answers for this session.
    expect(disabledStates(ARM_CONTROLS)).toEqual(ARM_CONTROLS.map(() => true));
  });

  it("when the first release read fails, says live trading is not in this build, as the venue table does", async () => {
    deployEngine({
      liveAuthorization: async () => json(liveAuthorization("paper_only")),
      trust: async () => json({ detail: "engine unavailable" }, 503),
    });
    await openDeploy();
    await trustReadRefused();

    const { toggle, body } = deploySection();
    expect(sectionTitle("deploy-live-section")).toBe(HEADING);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expectBothFormsIn(body);
    expect(screen.getByTestId("live-preflight-venue-kraken").textContent).toContain(
      "stay off while this release is paper-only",
    );
    expect(screen.getByTestId("live-preflight-panel").textContent).not.toMatch(CLAIMS_NEITHER);
    expect(screen.queryByText(UNCONFIRMED_HEADING)).toBeNull();
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();
    expect(disabledStates(ARM_CONTROLS)).toEqual(ARM_CONTROLS.map(() => true));
  });
});

describe("Deploy after a reconnect, until the engine answers", () => {
  it("pulls both forms back into the section under a heading that claims neither posture", async () => {
    const later = deferred<LiveWizardHonesty>();
    const getTrust = vi
      .fn<() => Promise<LiveWizardHonesty>>()
      .mockResolvedValueOnce(trust(false))
      .mockReturnValueOnce(later.promise);
    deployEngine({ liveAuthorization: async () => json(liveAuthorization("live_allowed")) });
    await openDeploy(getTrust);
    // The first engine allows live trading: both forms sit in their normal places.
    await waitFor(() => expect(screen.queryByTestId("deploy-live-section")).toBeNull());
    expect(screen.getByRole("button", { name: "Run preflight" })).toBeDefined();
    expect(screen.getByRole("button", { name: "Arm live" })).toBeDefined();
    // The person has started filling in the preflight form in its normal place.
    const preflightPanel = within(screen.getByTestId("live-preflight-panel"));
    fireEvent.change(preflightPanel.getByRole("textbox", { name: "Revision ID" }), { target: { value: "rev-7" } });
    fireEvent.change(preflightPanel.getByRole("combobox", { name: "Mode" }), { target: { value: "live" } });

    fireEvent.click(screen.getByTestId("reconnect"));

    expect(getTrust).toHaveBeenCalledTimes(2);
    const { toggle, body } = deploySection();
    expect(sectionTitle("deploy-live-section")).toBe(UNCONFIRMED_HEADING);
    expect(sectionSummary("deploy-live-section")).toBe(`${DEPLOY_CONTENTS} ${UNCONFIRMED_NOTE}`);
    expect(toggle.textContent).not.toMatch(/paper[- ]only|not in this build|allows live/i);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expectBothFormsIn(body);
    expect(screen.queryByRole("button", { name: "Run preflight" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Arm live" })).toBeNull();
    // What they typed moved into the section with the form.
    expect((within(body).getByTestId("live-preflight-revision") as HTMLInputElement).value).toBe("rev-7");
    expect((within(body).getByTestId("live-preflight-mode") as HTMLSelectElement).value).toBe("live");
    // Inside, the arm says it is waiting, with its controls disabled.
    expect(await screen.findByTestId("live-arm-confirm-unverified")).toBeDefined();
    expect(disabledStates(ARM_CONTROLS)).toEqual(ARM_CONTROLS.map(() => true));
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
    expect(commandsPosted()).toEqual([]);
  });

  it("keeps claiming neither posture when the new session's release read fails", async () => {
    const later = deferred<LiveWizardHonesty>();
    const getTrust = vi
      .fn<() => Promise<LiveWizardHonesty>>()
      .mockResolvedValueOnce(trust(true))
      .mockReturnValueOnce(later.promise);
    deployEngine({ liveAuthorization: async () => json(liveAuthorization("paper_only")) });
    await openDeploy(getTrust);
    await screen.findByTestId("live-arm-confirm-paper-only");
    expect(sectionTitle("deploy-live-section")).toBe(HEADING);

    fireEvent.click(screen.getByTestId("reconnect"));
    await act(async () => {
      later.reject(new Error("engine unavailable"));
    });

    const { toggle, body } = deploySection();
    expect(sectionTitle("deploy-live-section")).toBe(UNCONFIRMED_HEADING);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expectBothFormsIn(body);
    expect(await screen.findByTestId("live-arm-confirm-unverified")).toBeDefined();
    expect(disabledStates(ARM_CONTROLS)).toEqual(ARM_CONTROLS.map(() => true));
    expect(commandsPosted()).toEqual([]);
  });
});

describe("Where the live-only controls go, in every release state", () => {
  type ReleaseState = Parameters<typeof liveSectionPosture>[1];
  // What the release read reports in each state, as the provider and a
  // screen's scope set it, and where the controls go when no screen answer
  // for this session counts.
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
  const ANSWERS = ["paper_only", "live_allowed"] as const;

  /** The release read has answered for its session, and no scope doubts it. */
  function answeredNow(release: ReleaseState): boolean {
    return release.sessionVerified && !release.unverified;
  }

  it.each(STATES)("with %s, follows the release read when the screen has no answer of its own", (_, release, expected) => {
    expect(liveSectionPosture(null, release)).toBe(expected);
    for (const releasePolicy of [undefined, null, "", "unknown_policy"]) {
      expect(liveSectionPosture({ releasePolicy, session: release.session }, release)).toBe(expected);
    }
  });

  it.each(STATES)("with %s, never follows an answer the screen read in another session", (_, release, expected) => {
    for (const releasePolicy of ANSWERS) {
      for (const session of [null, release.session - 1, release.session + 1]) {
        expect(liveSectionPosture({ releasePolicy, session }, release)).toBe(expected);
      }
    }
  });

  it.each(STATES)(
    "with %s, follows the screen's own answer from this session only once the release read has answered for it",
    (_, release, expected) => {
      for (const releasePolicy of ANSWERS) {
        expect(liveSectionPosture({ releasePolicy, session: release.session }, release)).toBe(
          answeredNow(release) ? releasePolicy : expected,
        );
      }
    },
  );

  it("uses the normal place only on an answer for this session that says live trading is allowed", () => {
    const byRelease = STATES.filter(([, release]) => liveSectionPosture(null, release) === "live_allowed");
    expect(byRelease.map(([name]) => name)).toEqual(["first read said live", "reconnected, said live"]);
    for (const [, release] of byRelease) {
      expect(release.paperOnly).toBe(false);
      expect(release.sessionVerified).toBe(true);
    }
    // A screen's own live answer, read in this session, counts only where the
    // release read has answered for the session (or no provider is mounted).
    const byScreen = STATES.filter(
      ([, release]) =>
        liveSectionPosture({ releasePolicy: "live_allowed", session: release.session }, release) ===
        "live_allowed",
    );
    expect(byScreen.map(([name]) => name)).toEqual([
      "no provider mounted",
      "first read said paper-only",
      "first read said live",
      "reconnected, said paper-only",
      "reconnected, said live",
    ]);
    for (const [, release] of byScreen) {
      expect(answeredNow(release)).toBe(true);
    }
    // From a reconnect until the engine answers, nothing a screen read puts them back.
    for (const [, release] of STATES.filter(([, release]) => release.session > 0 && !release.sessionVerified)) {
      for (const releasePolicy of ANSWERS) {
        for (const session of [0, 1]) {
          expect(liveSectionPosture({ releasePolicy, session }, release)).toBe("unconfirmed");
        }
      }
    }
  });
});
