/**
 * Strategies shows what is running (M46.A1).
 *
 * After a paper or live run is armed, Strategies opens with no draft open on
 * the revision that run uses, read-only: "Running on paper" or "Running
 * live", its rules, and a "Make an editable copy" action. With no armed run,
 * today's empty draft stays as it is. The run's fleet row names the revision
 * it uses by exact bytes (`revision_id`); a run whose pack is not a saved
 * revision names none, even when one of its strategy's revisions was armed
 * before. Fake clients only: no network.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { FleetArmedClient, FleetArmedDeployment, FleetArmedView } from "../paper/client";
import { pickArmedRevision } from "./armedRevision";
import type { DraftSummary, Pack, StrategyClient } from "./client";
import { Editor } from "./Editor";
import type { LibraryClient, OwnedDraftSummary } from "./libraryClient";
import { fetchStarters } from "./StarterPicker.client";

vi.mock("./StarterPicker.client", async (importOriginal) => {
  const original = await importOriginal<typeof import("./StarterPicker.client")>();
  return { ...original, fetchStarters: vi.fn() };
});

class VisibleIntersectionObserver {
  callback: IntersectionObserverCallback;
  constructor(callback: IntersectionObserverCallback) {
    this.callback = callback;
  }
  observe(target: Element): void {
    this.callback([{ isIntersecting: true, target } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
  }
  disconnect(): void {}
  unobserve(): void {}
  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }
}

beforeAll(() => {
  vi.stubGlobal("IntersectionObserver", VisibleIntersectionObserver as unknown as typeof IntersectionObserver);
});

afterAll(() => {
  vi.unstubAllGlobals();
});

beforeEach(() => {
  vi.mocked(fetchStarters).mockReset();
  vi.mocked(fetchStarters).mockResolvedValue({ schema_version: "1", catalogue_version: "0", examples: [] });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const RUNNING: Pack = {
  schema_version: 1,
  id: "starter-dual-ma-crossover",
  label: "Dual MA crossover (educational example)",
  author: "krellbot",
  origin: "Shipped starter example. Educational only.",
  timeframe: "1h",
};
const RUNNING_BYTES = JSON.stringify(RUNNING, null, 2);
const RUNNING_REVISION = "rev-running-2";

function owned(over: Partial<OwnedDraftSummary>): OwnedDraftSummary {
  return {
    revision_id: "rev",
    strategy_id: "strat-1",
    parent_revision_id: null,
    state: "deployed",
    runnable: true,
    created_at: "2026-12-04T10:00:00Z",
    id: RUNNING.id as string,
    label: RUNNING.label as string,
    pair: "",
    timeframe: "1h",
    ...over,
  };
}

function armedRun(over: Partial<FleetArmedDeployment> = {}): FleetArmedDeployment {
  return {
    venue: "kraken",
    pair: "XXBTZUSD",
    mode: "paper",
    pack_id: RUNNING.id as string,
    entries_paused: false,
    last_tick_ts_ms: null,
    last_tick_result: "no tick yet",
    last_refusal_code: null,
    detail_href: "",
    revision_id: RUNNING_REVISION,
    ...over,
  };
}

function fleetOf(deployments: FleetArmedDeployment[]): FleetArmedView {
  return { schema_version: "1", armed: deployments.length > 0, deployments };
}

function runsClient(deployments: FleetArmedDeployment[]): FleetArmedClient {
  return { listFleet: vi.fn().mockResolvedValue(fleetOf(deployments)) };
}

const LIBRARY_ROWS: OwnedDraftSummary[] = [
  owned({ revision_id: "rev-other-1", id: "another-strategy", label: "Another", created_at: "2026-12-05T10:00:00Z" }),
  owned({ revision_id: RUNNING_REVISION, created_at: "2026-12-04T10:00:00Z" }),
  owned({ revision_id: "rev-validated-3", state: "validated", created_at: "2026-12-04T11:00:00Z" }),
];

// Two saved revisions of the running strategy were armed; the run uses the older one.
const ARMED_V1 = "rev-armed-v1";
const ARMED_V2 = "rev-armed-v2";
const TWO_ARMED_ROWS: OwnedDraftSummary[] = [
  owned({ revision_id: ARMED_V1, created_at: "2026-12-01T10:00:00Z" }),
  owned({ revision_id: ARMED_V2, created_at: "2026-12-03T10:00:00Z" }),
  owned({ revision_id: "rev-validated-3", state: "validated", created_at: "2026-12-04T11:00:00Z" }),
];

function library(rows: OwnedDraftSummary[] = LIBRARY_ROWS): LibraryClient {
  return {
    listOwned: vi.fn().mockResolvedValue(rows),
    getJson: vi.fn().mockImplementation(async (revisionId: string) => ({
      revision_id: revisionId,
      state: "deployed",
      // The library stores canonical, compact JSON.
      bytes: JSON.stringify(RUNNING),
    })),
  };
}

function strategyClient(): StrategyClient {
  const created: DraftSummary = { revision_id: "rev-copy-4", state: "draft", pack: {}, errors: [] };
  return {
    create: vi.fn().mockResolvedValue(created),
    edit: vi.fn(),
    validate: vi.fn(),
    arm: vi.fn(),
  };
}

describe("Strategies opens the revision an armed run uses", () => {
  it("shows it read-only, running on paper, with its rules and an editable-copy action", async () => {
    const lib = library();
    render(<Editor client={strategyClient()} armedRunsClient={runsClient([armedRun()])} libraryClient={lib} />);
    const view = await screen.findByTestId("strategies-armed-revision");
    expect(screen.getByTestId("strategies-armed-mode").textContent).toBe("Running on paper");
    expect(screen.getByTestId("strategies-armed-name").textContent).toBe(RUNNING.label);
    expect(screen.getByTestId("strategies-armed-revision-id").textContent).toBe(RUNNING_REVISION);
    expect(lib.getJson).toHaveBeenCalledWith(RUNNING_REVISION);
    expect(view.textContent).toContain("kraken · XXBTZUSD");
    expect(within(view).getByTestId("strategies-armed-json").textContent).toContain('"id": "starter-dual-ma-crossover"');
    expect(within(view).getByRole("button", { name: "Make an editable copy" })).toBeTruthy();

    // Read-only: nothing here edits or saves the running revision.
    expect(within(view).queryAllByRole("textbox")).toHaveLength(0);
    expect(screen.queryByText("No saved revision yet — Save creates one.")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull();
  });

  it("says running live for a live run", async () => {
    render(
      <Editor
        client={strategyClient()}
        armedRunsClient={runsClient([armedRun({ mode: "live" })])}
        libraryClient={library()}
      />,
    );
    expect((await screen.findByTestId("strategies-armed-mode")).textContent).toBe("Running live");
  });

  it("makes an editable copy: a new unsaved draft that Save creates, never an edit of the running revision", async () => {
    const client = strategyClient();
    render(<Editor client={client} armedRunsClient={runsClient([armedRun()])} libraryClient={library()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Make an editable copy" }));

    expect(screen.queryByTestId("strategies-armed-revision")).toBeNull();
    expect(screen.getByTestId("editor-copy-origin").textContent).toBe(
      `Copy of the running revision ${RUNNING_REVISION} — unsaved draft; Save creates a new revision`,
    );
    const json = (screen.getByLabelText("Raw JSON") as HTMLTextAreaElement).value;
    const copy = JSON.parse(json) as Pack;
    expect(copy.id).not.toBe(RUNNING.id);
    expect(String(copy.id)).toMatch(/^starte-copy-[0-9a-f]{20}$/);
    expect(copy.label).toBe(`${RUNNING.label} (copy of ${RUNNING_REVISION})`);
    expect(copy.timeframe).toBe(RUNNING.timeframe);

    fireEvent.click(screen.getByRole("button", { name: /^Save/ }));
    await waitFor(() => {
      expect(client.create).toHaveBeenCalledTimes(1);
    });
    expect(client.edit).not.toHaveBeenCalled();
  });

  it("starts a new strategy on today's empty draft", async () => {
    render(<Editor client={strategyClient()} armedRunsClient={runsClient([armedRun()])} libraryClient={library()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start a new strategy" }));
    expect(screen.queryByTestId("strategies-armed-revision")).toBeNull();
    expect(screen.getByText("No saved revision yet — Save creates one.")).toBeTruthy();
    expect((screen.getByLabelText("Raw JSON") as HTMLTextAreaElement).value).toBe("");
  });
});

describe("Strategies keeps today's empty draft", () => {
  it("while nothing is armed", async () => {
    const runs = runsClient([]);
    render(<Editor client={strategyClient()} armedRunsClient={runs} libraryClient={library()} />);
    await waitFor(() => {
      expect(runs.listFleet).toHaveBeenCalled();
    });
    expect(screen.getByText("No saved revision yet — Save creates one.")).toBeTruthy();
    expect(screen.queryByTestId("strategies-armed-revision")).toBeNull();
  });

  it("when the armed runs or the library cannot be read", async () => {
    const failingRuns: FleetArmedClient = { listFleet: vi.fn().mockRejectedValue(new Error("fleet read failed: 503")) };
    render(<Editor client={strategyClient()} armedRunsClient={failingRuns} libraryClient={library()} />);
    await waitFor(() => {
      expect(failingRuns.listFleet).toHaveBeenCalled();
    });
    expect(screen.getByText("No saved revision yet — Save creates one.")).toBeTruthy();
    cleanup();

    const failingLibrary: LibraryClient = {
      listOwned: vi.fn().mockRejectedValue(new Error("library read failed")),
      getJson: vi.fn(),
    };
    render(<Editor client={strategyClient()} armedRunsClient={runsClient([armedRun()])} libraryClient={failingLibrary} />);
    await waitFor(() => {
      expect(failingLibrary.listOwned).toHaveBeenCalled();
    });
    expect(screen.getByText("No saved revision yet — Save creates one.")).toBeTruthy();
  });

  it("when a revision or a copy is opened", () => {
    const runs = runsClient([armedRun()]);
    const lib = library();
    render(
      <Editor
        client={strategyClient()}
        initial={{ revision_id: "rev-opened", state: "validated", bytes: RUNNING_BYTES }}
        armedRunsClient={runs}
        libraryClient={lib}
      />,
    );
    expect(runs.listFleet).not.toHaveBeenCalled();
    expect(lib.listOwned).not.toHaveBeenCalled();
  });

  it("when the person starts a draft before the read returns", async () => {
    let resolveFleet: (view: FleetArmedView) => void = () => undefined;
    const slowRuns: FleetArmedClient = {
      listFleet: vi.fn().mockImplementation(
        () =>
          new Promise<FleetArmedView>((resolve) => {
            resolveFleet = resolve;
          }),
      ),
    };
    const lib = library();
    render(<Editor client={strategyClient()} armedRunsClient={slowRuns} libraryClient={lib} />);
    fireEvent.change(screen.getByLabelText("Raw JSON"), { target: { value: '{"id": "mine"}' } });
    resolveFleet(fleetOf([armedRun()]));
    await waitFor(() => {
      expect(lib.getJson).toHaveBeenCalled();
    });
    await Promise.resolve();
    expect(screen.queryByTestId("strategies-armed-revision")).toBeNull();
    expect((screen.getByLabelText("Raw JSON") as HTMLTextAreaElement).value).toBe('{"id": "mine"}');
  });
});

describe("Strategies shows the exact revision when several were armed", () => {
  it("shows the older armed revision the run uses, not the newest", async () => {
    const lib = library(TWO_ARMED_ROWS);
    render(
      <Editor
        client={strategyClient()}
        armedRunsClient={runsClient([armedRun({ revision_id: ARMED_V1 })])}
        libraryClient={lib}
      />,
    );
    const view = await screen.findByTestId("strategies-armed-revision");
    expect(view.getAttribute("data-armed-revision")).toBeNull();
    expect(screen.getByTestId("strategies-armed-revision-id").textContent).toBe(ARMED_V1);
    expect(lib.getJson).toHaveBeenCalledTimes(1);
    expect(lib.getJson).toHaveBeenCalledWith(ARMED_V1);
    expect(within(view).getByRole("button", { name: "Make an editable copy" })).toBeTruthy();
    expect(view.textContent).toContain("This is the saved revision this run uses, shown read-only.");
  });
});

describe("Strategies names no revision as running when the run's pack is not a saved revision", () => {
  it("shows the run and its one earlier arm, but no rules and no copy, after a different file with the same id was armed", async () => {
    const lib = library(LIBRARY_ROWS);
    render(
      <Editor
        client={strategyClient()}
        armedRunsClient={runsClient([armedRun({ revision_id: null })])}
        libraryClient={lib}
      />,
    );
    const view = await screen.findByTestId("strategies-armed-revision");
    expect(view.getAttribute("data-armed-revision")).toBe("unknown");
    expect(screen.getByTestId("strategies-armed-mode").textContent).toBe("Running on paper");
    expect(screen.getByTestId("strategies-armed-name").textContent).toBe(RUNNING.label);
    expect(screen.getByTestId("strategies-armed-unknown").textContent).toBe(
      "This run's rules aren't a saved revision in your library, so they can't be shown here. You armed 1 saved revision of this strategy before; the run doesn't use it.",
    );
    expect(screen.getByTestId("strategies-armed-pack-id").textContent).toBe(RUNNING.id);
    expect(view.textContent).toContain("kraken · XXBTZUSD");
    const listed = within(screen.getByTestId("strategies-armed-candidates")).getAllByRole("listitem");
    expect(listed.map((item) => item.textContent)).toEqual([RUNNING_REVISION]);

    // The earlier arm is not read, shown as running, or offered as the copy.
    expect(lib.getJson).not.toHaveBeenCalled();
    expect(screen.queryByTestId("strategies-armed-revision-id")).toBeNull();
    expect(screen.queryByTestId("strategies-armed-json")).toBeNull();
    expect(screen.queryByRole("button", { name: "Make an editable copy" })).toBeNull();
    expect(view.textContent).not.toContain("this run uses, shown read-only");
  });

  it("lists every earlier arm, newest first, when several were armed", async () => {
    render(
      <Editor
        client={strategyClient()}
        armedRunsClient={runsClient([armedRun({ revision_id: null })])}
        libraryClient={library(TWO_ARMED_ROWS)}
      />,
    );
    expect((await screen.findByTestId("strategies-armed-unknown")).textContent).toContain(
      "You armed 2 saved revisions of this strategy before; the run uses none of them.",
    );
    const listed = within(screen.getByTestId("strategies-armed-candidates")).getAllByRole("listitem");
    expect(listed.map((item) => item.textContent)).toEqual([ARMED_V2, ARMED_V1]);
  });

  it("still starts a new strategy on today's empty draft", async () => {
    render(
      <Editor
        client={strategyClient()}
        armedRunsClient={runsClient([armedRun({ revision_id: null })])}
        libraryClient={library()}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Start a new strategy" }));
    expect(screen.queryByTestId("strategies-armed-revision")).toBeNull();
    expect(screen.getByText("No saved revision yet — Save creates one.")).toBeTruthy();
  });
});

describe("the running revision", () => {
  it("is the library revision the run's fleet row names", () => {
    const match = pickArmedRevision(fleetOf([armedRun()]), LIBRARY_ROWS);
    expect(match?.running?.revision_id).toBe(RUNNING_REVISION);
    expect(match?.previouslyArmed).toEqual([]);
  });

  it("is the named one even when several deployed revisions share the pack id", () => {
    const match = pickArmedRevision(fleetOf([armedRun({ revision_id: ARMED_V1 })]), TWO_ARMED_ROWS);
    expect(match?.running?.revision_id).toBe(ARMED_V1);
  });

  it("is none when the run's pack is not a saved revision, even with one deployed revision of its strategy", () => {
    for (const revisionId of [null, undefined, "", "rev-not-in-the-library"]) {
      const match = pickArmedRevision(fleetOf([armedRun({ revision_id: revisionId })]), LIBRARY_ROWS);
      expect(match?.running).toBeNull();
      expect(match?.previouslyArmed.map((summary) => summary.revision_id)).toEqual([RUNNING_REVISION]);
    }
  });

  it("prefers a run whose revision is known over a newer one whose isn't", () => {
    const fleet = fleetOf([
      armedRun({ revision_id: null, pack_id: "another-strategy", venue: "coinbase", pair: "BTC-USD" }),
      armedRun(),
    ]);
    const match = pickArmedRevision(fleet, LIBRARY_ROWS);
    expect(match?.running?.revision_id).toBe(RUNNING_REVISION);
    expect(match?.venue).toBe("kraken");
  });

  it("is none when the library knows no armed paper or live run", () => {
    expect(
      pickArmedRevision(fleetOf([armedRun({ pack_id: "other-pack", revision_id: null })]), LIBRARY_ROWS),
    ).toBeNull();
    expect(pickArmedRevision(fleetOf([armedRun({ mode: "shadow" })]), LIBRARY_ROWS)).toBeNull();
    expect(
      pickArmedRevision(
        fleetOf([armedRun({ revision_id: null })]),
        LIBRARY_ROWS.map((row) => ({ ...row, state: "validated" })),
      ),
    ).toBeNull();
  });
});
