/**
 * The Krell tab's welcome (M39.5) offers the setup tour. Once the tour is
 * done or skipped, the welcome stops offering it, so the Krell tab no longer
 * shows "Take the tour / Skip". Contract: KRELL-SIGNAL-20261010.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { PaperClient } from "../paper/client";
import type { PackLibraryClient } from "../packs/client";
import type { StrategyClient } from "../strategies/client";
import type { LibraryClient } from "../strategies/libraryClient";
import {
  writeWorkspaceSetupTourState,
  type WorkspaceSetupTourStatus,
} from "../onboarding/workspaceSetupTourPersistence";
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

describe("the Krell welcome and the setup tour", () => {
  it("offers Take the tour and Skip before the tour has run", async () => {
    await openShell();
    await krellTabReady();
    const welcome = screen.getByTestId("krell-welcome");
    expect(welcome.textContent).toContain("Welcome to Krellbot!");
    expect(screen.getByRole("button", { name: "Take the tour" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Skip" })).toBeTruthy();
  });

  it.each<WorkspaceSetupTourStatus>(["completed", "skipped"])(
    "stops offering the tour once it was %s",
    async (status) => {
      writeWorkspaceSetupTourState({ status, stepId: "run" });
      await openShell();
      await krellTabReady();
      expect(screen.queryByTestId("krell-welcome")).toBeNull();
      expect(screen.queryByRole("button", { name: "Take the tour" })).toBeNull();
      expect(screen.queryByText("Welcome to Krellbot!")).toBeNull();
    },
  );

  it("stops offering the tour after it is taken from the welcome and skipped", async () => {
    await openShell();
    await krellTabReady();
    fireEvent.click(screen.getByRole("button", { name: "Take the tour" }));
    expect(screen.getByTestId("workspace-setup-tour")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByTestId("workspace-setup-tour-skip"));
    });
    expect(screen.queryByTestId("workspace-setup-tour")).toBeNull();

    clickShellNav("Krell");
    await krellTabReady();
    expect(screen.queryByTestId("krell-welcome")).toBeNull();
    expect(screen.queryByRole("button", { name: "Take the tour" })).toBeNull();
  });
});
