/**
 * The hourly check is on by default, as a choice the person can see
 * (owner decision 3).
 *
 * The Start step shows a ticked box: "Check the market every hour while this
 * computer is on (adds a background task to this computer)". It names no way
 * to turn the check off, as Settings and the API have none yet.
 * With it ticked, Start starts the paper run, then turns on the existing
 * scheduler through its own routes (read, install when not installed, enable
 * when not enabled), then shows the run. A container scheduler is never
 * installed or enabled from here. A run that did not start gets no hourly
 * check. Unticked, Start only starts the run, as before. A failed
 * turn-on is reported plainly on the next step and never hidden, and while
 * paper health says nothing checks the run, that step still says so. With
 * the hourly check on, that step says when the first market check will be.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { plainTimeFromSeconds } from "../../components/format/timeFormat";
import type { SchedulerStatus } from "../operations/client";
import type { PaperClient, PaperCommandResult, PaperStatus } from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import {
  CONSUMER_STARTER_CARDS,
  CONSUMER_STARTER_CARD_ORDER,
} from "../strategies/consumerStarterCopy";
import type { StarterCatalogue } from "../strategies/StarterPicker.client";
import {
  FirstRunWizard,
  HOURLY_CHECK_LABEL,
  writeFirstRunWizardState,
  type HourlyCheckClient,
  type PaperAssumptions,
} from "./FirstRunWizard";
import { hourlyCheckFailedText } from "./FirstRunSchedulerNote";
import { FIRST_RUN_WIZARD_STORAGE_KEY } from "./firstRunWizardPersistence";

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

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  window.history.pushState({}, "", "/");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const NEXT = 1796738460;
const NOTE = "Nothing checks this run automatically yet.";
const WAITING = "Waiting for the first market check.";

const ASSUMPTIONS: PaperAssumptions = {
  fee_model: "taker, per side",
  fee_bps: 40,
  slippage_bps: 5,
  timeframe: "1h",
  stop: { type: "pct", pct: "5" },
  starting_cash: "1000",
  quote: "USD",
};

function onStep(stepId: "choose" | "start_paper" | "status"): void {
  writeFirstRunWizardState(
    {
      status: "active",
      stepId,
      selectedStarterId: "starter-dual-ma-crossover",
      revisionId: "rev-starter-1",
      marketVenue: "kraken",
    },
    FIRST_RUN_WIZARD_STORAGE_KEY,
  );
}

function scheduler(installed: boolean, enabled: boolean, lastError: string | null = null): SchedulerStatus {
  return { schema_version: "1", installed, enabled, last_error: lastError };
}

function paperStatus(): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    mode: "paper",
    entries_paused: false,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
  };
}

/** Paper health as the engine reports it for the scheduler `on` or not. */
function health(on: boolean): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "XXBTZUSD",
    pack_id: "starter-dual-ma-crossover",
    state: "waiting",
    last_check: null,
    last_success: null,
    scheduler_installed: on,
    scheduler_enabled: on,
    scheduler_error: false,
    next_check_at: on ? NEXT : null,
  };
}

type Setup = {
  calls: string[];
  paper: PaperClient;
  hourly: { [K in keyof HourlyCheckClient]: ReturnType<typeof vi.fn> };
};

function setup(
  over: {
    arm?: PaperClient["arm"];
    read?: SchedulerStatus | Error;
    install?: SchedulerStatus | Error;
    enable?: SchedulerStatus | Error;
    healthOn?: boolean;
    listOwnedDrafts?: PaperClient["listOwnedDrafts"];
  } = {},
): Setup {
  const calls: string[] = [];
  const answer = (name: string, value: SchedulerStatus | Error) =>
    vi.fn(async () => {
      calls.push(name);
      if (value instanceof Error) throw value;
      return value;
    });
  const hourly = {
    getScheduler: answer("read", over.read ?? scheduler(false, false)),
    installScheduler: answer("install", over.install ?? scheduler(true, false)),
    enableScheduler: answer("enable", over.enable ?? scheduler(true, true)),
  };
  const arm =
    over.arm ??
    vi.fn(async () => {
      calls.push("arm");
      return { ok: true, code: "armed", message: "armed" };
    });
  const healthOn = over.healthOn ?? true;
  const paper = {
    getStatus: vi.fn().mockResolvedValue(paperStatus()),
    getHealth: vi.fn(async () => health(healthOn)),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    arm,
    ...(over.listOwnedDrafts ? { listOwnedDrafts: over.listOwnedDrafts } : {}),
  } as PaperClient;
  return { calls, paper, hourly };
}

function renderWizard(s: Setup): void {
  render(
    <FirstRunWizard
      paperClient={s.paper}
      schedulerClient={s.hourly as unknown as HourlyCheckClient}
      loadPaperAssumptions={vi.fn().mockResolvedValue(ASSUMPTIONS)}
    />,
  );
}

function box(): HTMLInputElement {
  return screen.getByRole("checkbox", { name: HOURLY_CHECK_LABEL }) as HTMLInputElement;
}

function step(): string | null {
  return screen.getByTestId("first-run-wizard").getAttribute("data-wizard-step");
}

async function startAndReachStatus(): Promise<void> {
  fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
  await waitFor(() => {
    expect(step()).toBe("status");
  });
}

describe("the Start step's hourly check", () => {
  it("is a ticked box that says it adds a background task and names no way to turn it off", () => {
    onStep("start_paper");
    renderWizard(setup());
    expect(HOURLY_CHECK_LABEL).toBe(
      "Check the market every hour while this computer is on (adds a background task to this computer)",
    );
    expect(box().checked).toBe(true);
    expect(screen.getByTestId("first-run-wizard-primary").textContent).toBe("Start paper run");
  });

  it("is a real choice: the box can be unticked and ticked again", () => {
    onStep("start_paper");
    renderWizard(setup());
    fireEvent.click(box());
    expect(box().checked).toBe(false);
    fireEvent.click(box());
    expect(box().checked).toBe(true);
  });

  it("shows only on the Start step", async () => {
    onStep("status");
    renderWizard(setup());
    await waitFor(() => {
      expect(screen.getByTestId("first-run-wizard-sentence").textContent).toContain(WAITING);
    });
    expect(screen.queryByRole("checkbox", { name: HOURLY_CHECK_LABEL })).toBeNull();
  });

  it("isn't offered when the wizard only walks the steps, with no paper client", () => {
    onStep("start_paper");
    render(<FirstRunWizard />);
    expect(screen.queryByRole("checkbox", { name: HOURLY_CHECK_LABEL })).toBeNull();
  });
});

describe("Start with the hourly check ticked", () => {
  it("starts the run, then installs and enables the scheduler, then shows when the first check is", async () => {
    onStep("start_paper");
    const s = setup();
    renderWizard(s);
    await startAndReachStatus();

    expect(s.calls).toEqual(["arm", "read", "install", "enable"]);
    const clock = plainTimeFromSeconds(NEXT).clock;
    await waitFor(() => {
      expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe(
        `${WAITING} Next market check around ${clock}.`,
      );
    });
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
    expect(screen.queryByTestId("first-run-wizard-hourly-check-failed")).toBeNull();
  });

  it("holds the box still while the run starts", async () => {
    onStep("start_paper");
    let finishArm!: () => void;
    const s = setup({
      arm: vi.fn(
        () =>
          new Promise<PaperCommandResult>((resolve) => {
            finishArm = () => resolve({ ok: true, code: "armed", message: "armed" });
          }),
      ),
    });
    renderWizard(s);
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    await waitFor(() => {
      expect(box().disabled).toBe(true);
    });
    finishArm();
    await waitFor(() => {
      expect(step()).toBe("status");
    });
  });

  it("leaves a scheduler that is already on alone", async () => {
    onStep("start_paper");
    const s = setup({ read: scheduler(true, true) });
    renderWizard(s);
    await startAndReachStatus();
    expect(s.calls).toEqual(["arm", "read"]);
  });

  it("enables an installed scheduler without installing it again", async () => {
    onStep("start_paper");
    const s = setup({ read: scheduler(true, false) });
    renderWizard(s);
    await startAndReachStatus();
    expect(s.calls).toEqual(["arm", "read", "enable"]);
  });

  it("leaves a container scheduler alone, and says to restart it when it has stopped", async () => {
    onStep("start_paper");
    const stopped: SchedulerStatus = {
      ...scheduler(true, false),
      kind: "container",
      container: { stale: true, last_tick: NEXT - 3 * 3600, next_tick: null, quiet_s: 3 * 3600 },
    };
    const s = setup({ read: stopped, healthOn: false });
    renderWizard(s);
    await startAndReachStatus();

    expect(s.calls).toEqual(["arm", "read"]);
    const line = await screen.findByTestId("first-run-wizard-hourly-check-failed");
    expect(line.textContent).toBe(
      "The hourly check couldn't be turned on: the scheduler container has stopped checking; restart it.",
    );
    expect((await screen.findByTestId("paper-nothing-checks-run")).textContent).toContain(NOTE);
  });

  it("turns on nothing for a run that was refused", async () => {
    onStep("start_paper");
    const s = setup({
      arm: vi.fn().mockResolvedValue({ ok: false, code: "draft_not_runnable", message: "draft not runnable" }),
    });
    renderWizard(s);
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    expect((await screen.findByTestId("first-run-wizard-arm-error")).textContent).toMatch(/draft not runnable/i);
    expect(step()).toBe("start_paper");
    expect(s.calls).toEqual([]);
  });

  it("turns on nothing while the run's start is unknown", async () => {
    onStep("start_paper");
    const s = setup({ arm: vi.fn().mockRejectedValue(new Error("paper.arm failed: 503")) });
    renderWizard(s);
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    expect((await screen.findByTestId("first-run-wizard-arm-error")).textContent).toMatch(/outcome unknown/i);
    expect(step()).toBe("start_paper");
    expect(s.calls).toEqual([]);
  });

  it("turns it on once Check status finds the run that started", async () => {
    onStep("start_paper");
    const s = setup({
      arm: vi.fn().mockRejectedValue(new Error("paper.arm failed: 503")),
      listOwnedDrafts: vi.fn().mockResolvedValue([
        { revision_id: "rev-starter-1", strategy_id: "starter-dual-ma-crossover" },
      ]),
    });
    renderWizard(s);
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    fireEvent.click(await screen.findByTestId("first-run-wizard-check-status"));
    await waitFor(() => {
      expect(step()).toBe("status");
    });
    expect(s.calls).toEqual(["read", "install", "enable"]);
  });
});

describe("Start with the hourly check unticked", () => {
  it("only starts the run, and the next step still says nothing checks it", async () => {
    onStep("start_paper");
    const s = setup({ healthOn: false });
    renderWizard(s);
    fireEvent.click(box());
    await startAndReachStatus();

    expect(s.calls).toEqual(["arm"]);
    const note = await screen.findByTestId("paper-nothing-checks-run");
    expect(note.textContent).toContain(NOTE);
    expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe(WAITING);
    expect(screen.queryByTestId("first-run-wizard-hourly-check-failed")).toBeNull();
  });
});

describe("the failure line's words", () => {
  it("says the engine's closed codes in plain words and keeps the code", () => {
    expect(hourlyCheckFailedText("owner_conflict")).toBe(
      "The hourly check couldn't be turned on: this Krellbot folder still records an earlier install, so a new background task wasn't added (owner_conflict).",
    );
    expect(hourlyCheckFailedText("not_installed")).toBe(
      "The hourly check couldn't be turned on: the background task wasn't installed (not_installed).",
    );
  });

  it("shows any other reason as the engine gave it, with one closing full stop", () => {
    expect(hourlyCheckFailedText("unsupported platform: aix.")).toBe(
      "The hourly check couldn't be turned on: unsupported platform: aix.",
    );
    expect(hourlyCheckFailedText("  ")).toBe("The hourly check couldn't be turned on.");
  });
});

describe("a hourly check that couldn't be turned on", () => {
  async function failedLine(): Promise<HTMLElement> {
    const line = await screen.findByTestId("first-run-wizard-hourly-check-failed");
    expect(line.getAttribute("role")).toBe("alert");
    return line;
  }

  it("is reported plainly beside the run that did start, which nothing checks yet", async () => {
    onStep("start_paper");
    const s = setup({ install: new Error("scheduler install failed: 500"), healthOn: false });
    renderWizard(s);
    await startAndReachStatus();

    expect(s.calls).toEqual(["arm", "read", "install"]);
    expect((await failedLine()).textContent).toBe(
      "The hourly check couldn't be turned on: scheduler install failed: 500.",
    );
    const note = await screen.findByTestId("paper-nothing-checks-run");
    expect(note.textContent).toContain(NOTE);
    expect(within(note).getByRole("link", { name: "Turn on the hourly check" })).toBeTruthy();
    expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe(WAITING);
    expect(screen.getByTestId("first-run-wizard-primary").textContent).toBe("Looks good");
  });

  it("names the engine's reason when the install didn't install", async () => {
    onStep("start_paper");
    const s = setup({ install: scheduler(false, false, "owner_conflict"), healthOn: false });
    renderWizard(s);
    await startAndReachStatus();
    expect(s.calls).toEqual(["arm", "read", "install"]);
    expect((await failedLine()).textContent).toBe(
      "The hourly check couldn't be turned on: this Krellbot folder still records an earlier install, so a new background task wasn't added (owner_conflict).",
    );
  });

  it("names the engine's reason when the enable didn't enable", async () => {
    onStep("start_paper");
    const s = setup({
      enable: scheduler(true, false, "systemctl enable: Failed to connect to bus"),
      healthOn: false,
    });
    renderWizard(s);
    await startAndReachStatus();
    expect(s.calls).toEqual(["arm", "read", "install", "enable"]);
    expect((await failedLine()).textContent).toBe(
      "The hourly check couldn't be turned on: systemctl enable: Failed to connect to bus.",
    );
    expect((await screen.findByTestId("paper-nothing-checks-run")).textContent).toContain(NOTE);
  });

  it("says why when the scheduler's state can't be read", async () => {
    onStep("start_paper");
    const s = setup({ read: new Error("scheduler status failed: 503"), healthOn: false });
    renderWizard(s);
    await startAndReachStatus();
    expect(s.calls).toEqual(["arm", "read"]);
    expect((await failedLine()).textContent).toBe(
      "The hourly check couldn't be turned on: scheduler status failed: 503.",
    );
  });

  it("says so even when no reason was given", async () => {
    onStep("start_paper");
    const s = setup({ install: scheduler(false, false, null), healthOn: false });
    renderWizard(s);
    await startAndReachStatus();
    expect((await failedLine()).textContent).toBe(
      "The hourly check couldn't be turned on: the background task wasn't installed.",
    );
  });
});

describe("the App's wizard", () => {
  type Sent = { method: string; url: string; command?: string; csrf: string | null };

  function catalogue(): StarterCatalogue {
    return {
      schema_version: "1",
      catalogue_version: "1",
      examples: CONSUMER_STARTER_CARD_ORDER.map((id) => {
        const card = CONSUMER_STARTER_CARDS[id]!;
        return {
          id,
          label: card.title,
          description: card.description,
          pack: { schema_version: 1, id, label: card.title, timeframe: "1h" },
        };
      }),
    };
  }

  /** The workstation's routes, with the scheduler's install and enable answering as the engine does. */
  function stubWorkstation(sent: Sent[]): void {
    let installed = false;
    let enabled = false;
    const schedulerBody = () => ({ schema_version: "1", installed, enabled, last_error: null });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
        const method = init?.method ?? "GET";
        const body = typeof init?.body === "string" ? (JSON.parse(init.body) as { command?: string }) : null;
        const headers = new Headers(init?.headers);
        sent.push({ method, url, command: body?.command, csrf: headers.get("X-Krellbot-CSRF") });
        if (url.endsWith("/api/v1/packs/starters")) return Response.json(catalogue());
        if (url.endsWith("/api/v1/strategies/drafts") && method === "POST") {
          return Response.json({ revision_id: "rev-wizard-1", state: "draft", pack: {}, errors: [] });
        }
        if (url.includes("/validate")) {
          return Response.json({ revision_id: "rev-wizard-1", state: "validated", pack: {}, errors: [] });
        }
        if (url.endsWith("/api/v1/commands")) return Response.json({ ok: true, code: "armed", message: "armed" });
        if (url.endsWith("/api/v1/scheduler") && method === "GET") return Response.json(schedulerBody());
        if (url.endsWith("/api/v1/scheduler/install") && method === "POST") {
          installed = true;
          return Response.json(schedulerBody());
        }
        if (url.endsWith("/api/v1/scheduler/enable") && method === "POST") {
          enabled = installed;
          return Response.json(schedulerBody());
        }
        if (url.includes("/api/v1/paper/health")) {
          return Response.json({
            ...health(installed && enabled),
            pair: "XXBTZUSD",
          });
        }
        if (url.includes("/api/v1/paper/status")) return Response.json(paperStatus());
        if (url.endsWith("/api/v1/session/csrf") || url.endsWith("/api/v1/session/bootstrap")) {
          return Response.json({ schema_version: "1", csrf_token: "test-csrf" });
        }
        return Response.json({ detail: "unused" }, { status: 404 });
      }),
    );
  }

  async function walkToStart(): Promise<void> {
    render(<App />);
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    fireEvent.click(screen.getByTestId("first-run-wizard-use-starter-dual-ma-crossover"));
    await waitFor(() => {
      expect(step()).toBe("start_paper");
    });
  }

  function schedulerRequests(sent: Sent[]): string[] {
    return sent
      .filter((request) => new URL(request.url, "http://127.0.0.1").pathname.startsWith("/api/v1/scheduler"))
      .map((request) => `${request.method} ${new URL(request.url, "http://127.0.0.1").pathname}`);
  }

  it("turns the hourly check on through the scheduler routes, after the paper run starts", async () => {
    const sent: Sent[] = [];
    stubWorkstation(sent);
    await walkToStart();
    expect(box().checked).toBe(true);
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    await waitFor(() => {
      expect(step()).toBe("status");
    });

    expect(schedulerRequests(sent)).toEqual([
      "GET /api/v1/scheduler",
      "POST /api/v1/scheduler/install",
      "POST /api/v1/scheduler/enable",
    ]);
    const arm = sent.findIndex((request) => request.command === "paper.arm");
    const install = sent.findIndex((request) => request.url.endsWith("/api/v1/scheduler/install"));
    expect(arm).toBeGreaterThanOrEqual(0);
    expect(arm).toBeLessThan(install);
    for (const request of sent.filter((r) => r.method === "POST" && r.url.includes("/api/v1/scheduler/"))) {
      expect(request.csrf).toBe("test-csrf");
    }
    const clock = plainTimeFromSeconds(NEXT).clock;
    await waitFor(() => {
      expect(screen.getByTestId("first-run-wizard-sentence").textContent).toBe(
        `${WAITING} Next market check around ${clock}.`,
      );
    });
    expect(screen.queryByTestId("paper-nothing-checks-run")).toBeNull();
  });

  it("sends no scheduler request when the box is unticked", async () => {
    const sent: Sent[] = [];
    stubWorkstation(sent);
    await walkToStart();
    fireEvent.click(box());
    fireEvent.click(screen.getByTestId("first-run-wizard-primary"));
    await waitFor(() => {
      expect(step()).toBe("status");
    });
    expect(schedulerRequests(sent)).toEqual([]);
    expect((await screen.findByTestId("paper-nothing-checks-run")).textContent).toContain(NOTE);
  });
});
