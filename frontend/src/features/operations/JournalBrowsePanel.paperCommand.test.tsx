/**
 * The Operations journal line for a paper command's receipt reads in plain
 * words: who gave it (when it was not the person), what it did, the market
 * and the outcome. A refused command says why, and a command that changed
 * nothing says so. Every receipt here is a fixture shaped as the paper
 * service writes it; no number is market performance.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { JournalBrowsePanel } from "./JournalBrowsePanel";
import type { JournalRecordRow, OperationsClient } from "./client";
import { plainPair } from "./paperCommandLine";

afterEach(() => {
  cleanup();
});

/** A receipt as the paper service journals it; the server's summary is raw JSON for these. */
function receipt(detail: Record<string, unknown>, venue = "kraken"): JournalRecordRow {
  const full = {
    actor: "person",
    mode: "paper",
    venue,
    pair: "XBTUSD",
    pack_id: "btc-sma",
    outcome: "applied",
    ...detail,
  };
  return {
    ts: 1_800_000_000,
    kind: "paper_command",
    venue,
    pack: "btc-sma",
    bar_ts: 0,
    mode: full.mode === "live" ? "live" : "paper",
    summary: JSON.stringify(full),
    detail: full,
  };
}

function client(rows: JournalRecordRow[]): OperationsClient {
  return {
    getOperations: vi.fn(),
    promote: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    engageKill: vi.fn(),
    releaseKill: vi.fn(),
    ackAlert: vi.fn(),
    listJournal: vi.fn().mockResolvedValue(rows),
  };
}

async function lineOf(row: JournalRecordRow): Promise<string> {
  render(<JournalBrowsePanel client={client([row])} />);
  const tr = await screen.findByTestId("ops-journal-row-0");
  return tr.querySelector(".kbot-ops__journal-detail")?.textContent ?? "";
}

describe("JournalBrowsePanel — paper command receipts", () => {
  it.each([
    [{ command: "disarm", code: "disarmed" }, "Stopped BTC/USD on Kraken (paper)"],
    [{ command: "pause_entries", code: "entries_paused" }, "Paused new buys on BTC/USD on Kraken (paper)"],
    [{ command: "resume_entries", code: "entries_resumed" }, "Resumed new buys on BTC/USD on Kraken (paper)"],
    [
      { command: "raise_stop", code: "stop_raised", from: "58501.97", to: "60000.00" },
      "Raised the stop on BTC/USD on Kraken to 60000.00 USD (was 58501.97 USD) (paper)",
    ],
    [
      { command: "set_daily_loss_limit", code: "daily_loss_limit_set", from: null, to: "50" },
      "Loss limit set to 50% on BTC/USD on Kraken (paper)",
    ],
    [
      { command: "set_daily_loss_limit", code: "daily_loss_limit_off", from: "50", to: null },
      "Loss limit turned off on BTC/USD on Kraken (paper)",
    ],
  ])("words an applied %o in plain words", async (detail, line) => {
    expect(await lineOf(receipt(detail))).toBe(line);
  });

  it.each([
    [
      { command: "raise_stop", code: "no_resting_stop", from: null, to: "60000" },
      "Raise stop refused: this run holds nothing (BTC/USD on Kraken)",
    ],
    [{ command: "disarm", code: "not_armed", pack_id: null }, "Stop refused: nothing was running there (BTC/USD on Kraken)"],
    [
      { command: "pause_entries", code: "stored_mode_not_paper", mode: "live" },
      "Pause refused: that run is not on paper (BTC/USD on Kraken)",
    ],
    [
      { command: "set_daily_loss_limit", code: "invalid_loss_limit", from: "50", to: "150" },
      "Loss limit refused: the limit must be a percent above 0 and at most 100 (BTC/USD on Kraken)",
    ],
    [
      { command: "resume_entries", code: "invalid_request" },
      "Resume refused: another command was changing the run (BTC/USD on Kraken)",
    ],
    [{ command: "raise_stop", code: "some_new_code" }, "Raise stop refused: some new code (BTC/USD on Kraken)"],
  ])("says why %o was refused", async (detail, line) => {
    expect(await lineOf(receipt({ outcome: "refused", ...detail }))).toBe(line);
  });

  it.each([
    [
      { command: "pause_entries", code: "already_paused" },
      "Pause changed nothing: new buys were already paused on BTC/USD on Kraken (paper)",
    ],
    [
      { command: "resume_entries", code: "already_resumed" },
      "Resume changed nothing: new buys were already allowed on BTC/USD on Kraken (paper)",
    ],
    [
      { command: "set_daily_loss_limit", code: "daily_loss_limit_set", from: "50", to: "50" },
      "Loss limit changed nothing: it was already 50% on BTC/USD on Kraken (paper)",
    ],
    [
      { command: "set_daily_loss_limit", code: "daily_loss_limit_off", from: null, to: null },
      "Loss limit changed nothing: it was already off on BTC/USD on Kraken (paper)",
    ],
  ])("says when %o changed nothing", async (detail, line) => {
    expect(await lineOf(receipt({ outcome: "unchanged", ...detail }))).toBe(line);
  });

  it("names Krell or the MCP client when the command came through them", async () => {
    expect(await lineOf(receipt({ command: "disarm", code: "disarmed", actor: "krell" }))).toBe(
      "Krell: Stopped BTC/USD on Kraken (paper)",
    );
    cleanup();
    expect(await lineOf(receipt({ command: "pause_entries", code: "entries_paused", actor: "mcp:cursor" }))).toBe(
      "MCP client cursor: Paused new buys on BTC/USD on Kraken (paper)",
    );
  });

  it("names the market on every paper venue", async () => {
    expect(
      await lineOf(receipt({ command: "disarm", code: "disarmed", venue: "coinbase", pair: "ETH-USD" }, "coinbase")),
    ).toBe("Stopped ETH/USD on Coinbase (paper)");
    cleanup();
    expect(await lineOf(receipt({ command: "disarm", code: "disarmed", venue: "okx", pair: "SOLUSDT" }, "okx"))).toBe(
      "Stopped SOL/USDT on OKX (paper)",
    );
  });

  it("keeps a held loss-limit buy's line apart from a loss-limit change", async () => {
    // A held buy reads "daily loss limit"; a change of the limit never does, so neither is counted as the other.
    const line = await lineOf(receipt({ command: "set_daily_loss_limit", code: "daily_loss_limit_set", to: "50" }));
    expect(line).not.toMatch(/daily.loss.limit|today's loss reached the limit/i);
  });

  it("never shows the receipt's raw JSON", async () => {
    const line = await lineOf(receipt({ command: "disarm", code: "disarmed" }));
    expect(line).not.toContain("{");
    expect(line).not.toContain("paper_command");
  });
});

describe("plainPair", () => {
  it.each([
    ["XBTUSD", "BTC/USD"],
    ["SOLUSD", "SOL/USD"],
    ["BTCUSDT", "BTC/USDT"],
    ["ETH-USD", "ETH/USD"],
    ["ETHBTC", "ETH/BTC"],
    ["<script>", ""],
  ])("splits %s as %s", (pair, shown) => {
    expect(plainPair(pair)).toBe(shown);
  });
});
