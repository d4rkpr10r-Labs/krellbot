/**
 * A validated plan reopened from the saved strategy library keeps the eligibility the library lists: a runnable
 * plan opens in Run, and one listed as not runnable stays for inspection only.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import type { PaperClient } from "../features/paper/client";
import type { ResearchClient } from "../features/research/client";
import type { StrategyClient } from "../features/strategies/client";
import type { LibraryClient, OwnedDraftSummary } from "../features/strategies/libraryClient";
import { WorkstationShell } from "./WorkstationShell";

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver = class {
      observe(): void {}
      unobserve(): void {}
      disconnect(): void {}
    } as unknown as typeof ResizeObserver;
  }
});

vi.mock("../session", () => ({
  redeemBootstrap: (): Promise<void> => Promise.resolve(),
  recoverCsrf: (): Promise<boolean> => Promise.resolve(false),
  issueReconnectToken: (): Promise<never> => Promise.reject(new Error("not stubbed")),
  redeemReconnectToken: (): Promise<void> => Promise.resolve(),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const plan = {
  schema_version: 1.1,
  id: "scheduled-sui",
  label: "Scheduled SUI",
  timeframe: "1h",
  execution: {
    entries: [{ order_type: "market", time_in_force: "ioc", weight_bps: 10000 }],
    budget_schedule: { every_bars: 2, installment_quote: "25", cap_quote: "60" },
  },
};

function renderShell(runnable: boolean): StrategyClient {
  const row: OwnedDraftSummary = {
    revision_id: "rev-plan-1",
    strategy_id: "scheduled-sui",
    parent_revision_id: null,
    state: "validated",
    runnable,
    created_at: "2026-10-07T12:00:00Z",
    id: "scheduled-sui",
    label: "Scheduled SUI",
    pair: "SUIUSD",
    timeframe: "1h",
  };
  const library: LibraryClient = {
    listOwned: vi.fn().mockResolvedValue([row]),
    getJson: vi.fn().mockResolvedValue({ revision_id: "rev-plan-1", state: "validated", bytes: JSON.stringify(plan) }),
  };
  const strategy = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() } as unknown as StrategyClient;
  render(
    <WorkstationShell
      paperClient={
        {
          getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
          pauseEntries: vi.fn(),
          resumeEntries: vi.fn(),
          disarm: vi.fn(),
        } as unknown as PaperClient
      }
      researchClient={
        {
          submitRun: vi.fn(),
          cancelJob: vi.fn(),
          getResult: vi.fn().mockResolvedValue(null),
          getJob: vi.fn(),
          getResultDownload: vi.fn().mockResolvedValue(null),
        } as unknown as ResearchClient
      }
      strategyClient={strategy}
      libraryClient={library}
    />,
  );
  return strategy;
}

async function reopen(): Promise<HTMLButtonElement> {
  fireEvent.click(screen.getByRole("button", { name: "Strategies" }));
  fireEvent.click(screen.getByRole("button", { name: "Library" }));
  await waitFor(() => expect(screen.getByRole("button", { name: /reopen/i })).toBeDefined());
  fireEvent.click(screen.getByRole("button", { name: /reopen/i }));
  await waitFor(() => expect(screen.getByTestId("editor-revision-id").textContent).toContain("rev-plan-1"));
  return screen.getByTestId("editor-open-in-run") as HTMLButtonElement;
}

it("opens a reopened runnable plan in Run without validating it again", async () => {
  const strategy = renderShell(true);

  const run = await reopen();

  expect(run.disabled).toBe(false);
  expect(screen.getByTestId("editor-plan-terms")).toBeDefined();
  expect(strategy.validate).not.toHaveBeenCalled();
});

it("keeps a reopened plan the library lists as not runnable for inspection only", async () => {
  renderShell(false);

  const run = await reopen();

  expect(run.disabled).toBe(true);
  expect(
    screen.getByText("Spot plan 1.1. Validated for inspection only. Run cannot open it and Research cannot backtest it."),
  ).toBeDefined();
});
