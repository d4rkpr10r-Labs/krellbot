/**
 * "Paper status unavailable" offers Retry status at its natural width, as it
 * did before M41 grouped the armed run's controls. Only the armed run's
 * actions stack as a grid ("Control the run" above the panel's tools); the
 * unavailable branch keeps its plain row of one button, so Retry status is
 * not stretched across the panel.
 *
 * jsdom has no layout, so these tests read the display the panel's own
 * stylesheet gives each row: a grid stretches its buttons to the full row,
 * a flex row leaves them at their natural width.
 *
 * Every client here is an in-memory vi.fn() fake; no engine state is touched.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperStatus } from "./client";

const here = dirname(fileURLToPath(import.meta.url));

let stylesheet: HTMLStyleElement | null = null;

beforeEach(() => {
  stylesheet = document.createElement("style");
  stylesheet.textContent = readFileSync(join(here, "StatusPanel.signal.css"), "utf8");
  document.head.appendChild(stylesheet);
});

afterEach(() => {
  cleanup();
  stylesheet?.remove();
  stylesheet = null;
  vi.restoreAllMocks();
});

const ARMED: PaperStatus = {
  schema_version: "1",
  armed: true,
  venue: "kraken",
  pair: "SUIUSD",
  entries_paused: false,
  mode: "paper",
  pack_id: "trend-follow",
};

function client(getStatus: PaperClient["getStatus"]): PaperClient {
  return {
    getStatus,
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
  } as PaperClient;
}

describe("Retry status when the paper status can't be read", () => {
  it("sits in a plain row at its natural width, not stretched across the panel", async () => {
    render(<StatusPanel client={client(vi.fn().mockRejectedValue(new Error("paper status failed: 503")))} />);
    const retry = await screen.findByRole("button", { name: "Retry status" });
    const row = retry.parentElement as HTMLElement;
    expect(getComputedStyle(row).display).toBe("flex");
  });

  it("leaves the armed run's actions stacked: Control the run above the panel's tools", async () => {
    render(<StatusPanel client={client(vi.fn().mockResolvedValue(ARMED))} />);
    const group = await screen.findByRole("group", { name: "Control the run" });
    const actions = group.parentElement as HTMLElement;
    expect(actions.contains(screen.getByTestId("paper-status-tools"))).toBe(true);
    expect(getComputedStyle(actions).display).toBe("grid");
  });
});
