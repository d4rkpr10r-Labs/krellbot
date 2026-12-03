/**
 * Krell is the one guide (M41.1): while the setup tour is running, Krell's
 * welcome keeps its words but offers neither Take the tour nor Skip, and
 * says "Tour in progress". When the tour ends, the welcome's offer is gone
 * with it (M40.8). Contract: KRELL-SIGNAL-20261010.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient } from "../paper/client";
import type { PackLibraryClient } from "../packs/client";
import type { StrategyClient } from "../strategies/client";
import type { LibraryClient } from "../strategies/libraryClient";
import { writeWorkspaceSetupTourState } from "../onboarding/workspaceSetupTourPersistence";
import { WorkstationShell } from "../../shell/WorkstationShell";
import { clickShellNav } from "../../shell/navTestUtils";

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

vi.mock("../../session", () => ({
  redeemBootstrap: (): Promise<void> => Promise.resolve(),
  recoverCsrf: (): Promise<boolean> => Promise.resolve(true),
  getCsrf: (): string => "csrf-test",
  issueReconnectToken: (): Promise<never> => Promise.reject(new Error("not stubbed")),
  redeemReconnectToken: (): Promise<void> => Promise.resolve(),
}));

const DISCLOSURE = "Your conversation with Krell is sent to Anthropic (api.anthropic.com).";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** A connected Krell whose conversation has not started yet. */
function stubEngine(): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://127.0.0.1");
      if (url.pathname === "/api/v1/krell/conversation") {
        return json({
          schema_version: "1",
          ok: true,
          effect: "unchanged",
          messages: [
            {
              id: 1,
              role: "notice",
              ts: 1_700_000_001,
              payload: {
                kind: "disclosure",
                text: DISCLOSURE,
                connection: { id: "c_aaaaaaaaaaaa", label: "Anthropic", host: "api.anthropic.com", model: "claude-test" },
              },
            },
          ],
          profile: { mode: null, answers: {} },
          budget: null,
          connection: {
            id: "c_aaaaaaaaaaaa",
            label: "Anthropic",
            host: "api.anthropic.com",
            model: "claude-test",
            capability: "tools",
          },
          disclosure: DISCLOSURE,
        });
      }
      if (url.pathname === "/api/v1/operations") {
        return json({ schema_version: "1", live: {}, deployments: [], alerts: [] });
      }
      return json({ ok: false, code: "not_stubbed" }, 404);
    }),
  );
}

function paperClient(): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue([]),
    arm: vi.fn(),
  };
}

function strategyClient(): StrategyClient {
  return { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
}

const packClient: PackLibraryClient = {
  listInstalled: vi.fn().mockResolvedValue([]),
  redeemActivation: vi.fn(),
};

const libraryClient: LibraryClient = {
  listOwned: vi.fn().mockResolvedValue([]),
  getJson: vi.fn().mockResolvedValue({ revision_id: "rev", state: "validated", bytes: "{}" }),
};

async function openShell(): Promise<void> {
  render(
    <WorkstationShell
      paperClient={paperClient()}
      strategyClient={strategyClient()}
      packClient={packClient}
      libraryClient={libraryClient}
    />,
  );
  await waitFor(() => {
    expect(screen.getByTestId("kbot-shell").getAttribute("data-bootstrap-done")).toBe("1");
  });
}

/** Wait until the Krell tab has read the conversation (its composer shows). */
async function krellTabReady(): Promise<void> {
  expect(await screen.findByTestId("krell-input")).toBeTruthy();
}

beforeEach(() => {
  window.localStorage.clear();
  window.history.pushState({}, "", "/?view=krell");
  stubEngine();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  window.history.pushState({}, "", "/");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("one guide at a time", () => {
  it("shows Tour in progress, and no tour offer or Skip, while the tour runs", async () => {
    writeWorkspaceSetupTourState({ status: "active", stepId: "workspace" });
    await openShell();
    await krellTabReady();
    expect(screen.getByTestId("workspace-setup-tour")).toBeTruthy();

    const welcome = screen.getByTestId("krell-welcome");
    expect(welcome.textContent).toContain("Welcome to Krellbot!");
    expect(within(welcome).getByRole("status").textContent).toBe("Tour in progress");
    expect(within(welcome).queryByRole("button", { name: "Take the tour" })).toBeNull();
    expect(within(welcome).queryByRole("button", { name: "Skip" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Tour" })).toBeNull();
  });

  it("offers nothing again once the running tour is skipped", async () => {
    writeWorkspaceSetupTourState({ status: "active", stepId: "workspace" });
    await openShell();
    await krellTabReady();
    await act(async () => {
      fireEvent.click(screen.getByTestId("workspace-setup-tour-skip"));
    });
    expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();
    expect(screen.queryByTestId("krell-welcome-tour-in-progress")).toBeNull();
    expect(screen.queryByRole("button", { name: "Take the tour" })).toBeNull();
  });
});
