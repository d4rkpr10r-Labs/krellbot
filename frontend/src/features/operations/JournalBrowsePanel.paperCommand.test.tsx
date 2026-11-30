/**
 * The Operations journal line for a paper command's receipt reads in plain
 * words: who gave it (when it was not the person), what it did, the market
 * and the outcome. A refused command says why, and a command that changed
 * nothing says so. A command, outcome or code the screen doesn't know is put
 * into plain words: never the raw record, and never "done" unless the
 * receipt says so. An agent's refused arm that was undone reads as an undo,
 * never a stop. Every receipt here is a fixture shaped as the paper service
 * writes it; no number is market performance.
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

async function cellOf(row: JournalRecordRow): Promise<Element> {
  render(<JournalBrowsePanel client={client([row])} />);
  const tr = await screen.findByTestId("ops-journal-row-0");
  return tr.querySelector(".kbot-ops__journal-detail") as Element;
}

async function lineOf(row: JournalRecordRow): Promise<string> {
  return (await cellOf(row)).textContent ?? "";
}

describe("JournalBrowsePanel — paper command receipts", () => {
  it.each([
    [{ command: "disarm", code: "disarmed" }, "Stopped BTC/USD on Kraken (paper)"],
    [{ command: "pause_entries", code: "entries_paused" }, "Paused new buys for BTC/USD on Kraken (paper)"],
    [{ command: "resume_entries", code: "entries_resumed" }, "Resumed new buys for BTC/USD on Kraken (paper)"],
    [
      { command: "raise_stop", code: "stop_raised", from: "58501.97", to: "60000.00" },
      "Raised the stop for BTC/USD on Kraken to 60000.00 USD (was 58501.97 USD) (paper)",
    ],
    [
      { command: "set_daily_loss_limit", code: "daily_loss_limit_set", from: null, to: "50" },
      "Loss limit set to 50% for BTC/USD on Kraken (paper)",
    ],
    [
      { command: "set_daily_loss_limit", code: "daily_loss_limit_off", from: "50", to: null },
      "Loss limit turned off for BTC/USD on Kraken (paper)",
    ],
  ])("words an applied %o in plain words", async (detail, line) => {
    expect(await lineOf(receipt(detail))).toBe(line);
  });

  it.each([
    [
      { command: "raise_stop", code: "no_resting_stop", from: null, to: "60000" },
      "Raise stop refused: this run holds nothing (BTC/USD on Kraken, paper)",
    ],
    [
      { command: "raise_stop", code: "invalid_stop", from: "58501.97", to: "58000.00" },
      "Raise stop refused: the new stop must be above the current stop and below the price (asked 58000.00 USD, current 58501.97 USD) (BTC/USD on Kraken, paper)",
    ],
    [
      { command: "raise_stop", code: "invalid_stop", from: null, to: "NaN" },
      "Raise stop refused: the new stop must be above the current stop and below the price (BTC/USD on Kraken, paper)",
    ],
    [
      { command: "disarm", code: "not_armed", pack_id: null },
      "Stop refused: nothing was running there (BTC/USD on Kraken, paper)",
    ],
    [
      { command: "pause_entries", code: "stored_mode_not_paper", mode: "live" },
      "Pause refused: that run is not on paper (BTC/USD on Kraken, live)",
    ],
    [
      { command: "set_daily_loss_limit", code: "invalid_loss_limit", from: "50", to: "150" },
      "Loss limit refused: the limit must be a percent above 0 and at most 100 (BTC/USD on Kraken, paper)",
    ],
    [
      { command: "resume_entries", code: "invalid_request" },
      "Resume refused: another command was changing the run (BTC/USD on Kraken, paper)",
    ],
    [{ command: "raise_stop", code: "some_new_code" }, "Raise stop refused: some new code (BTC/USD on Kraken, paper)"],
    [{ command: "raise_stop", code: "" }, "Raise stop refused: no reason recorded (BTC/USD on Kraken, paper)"],
  ])("says why %o was refused", async (detail, line) => {
    expect(await lineOf(receipt({ outcome: "refused", ...detail }))).toBe(line);
  });

  it.each([
    [
      { command: "pause_entries", code: "already_paused" },
      "Pause changed nothing: new buys were already paused for BTC/USD on Kraken (paper)",
    ],
    [
      { command: "resume_entries", code: "already_resumed" },
      "Resume changed nothing: new buys were already allowed for BTC/USD on Kraken (paper)",
    ],
    [
      { command: "set_daily_loss_limit", code: "daily_loss_limit_set", from: "50", to: "50" },
      "Loss limit changed nothing: it was already 50% for BTC/USD on Kraken (paper)",
    ],
    [
      { command: "set_daily_loss_limit", code: "daily_loss_limit_off", from: null, to: null },
      "Loss limit changed nothing: it was already off for BTC/USD on Kraken (paper)",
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
      "MCP client cursor: Paused new buys for BTC/USD on Kraken (paper)",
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

  it.each([
    [
      { command: "undo_arm", code: "agent_arm_undone", actor: "mcp:cursor", refusal_code: "agent_limit_risk_cap" },
      "MCP client cursor: Arm on BTC/USD on Kraken refused (over the agents' risk cap) and undone (paper)",
    ],
    [
      { command: "undo_arm", code: "agent_arm_undone", actor: "krell", refusal_code: "agent_arm_unverified" },
      "Krell: Arm on BTC/USD on Kraken refused (the arm could not be checked) and undone (paper)",
    ],
    [
      { command: "undo_arm", code: "agent_arm_undone", actor: "krell", refusal_code: null },
      "Krell: Arm on BTC/USD on Kraken refused and undone (paper)",
    ],
  ])("words an agent's undone arm as an undo, never a stop: %o", async (detail, line) => {
    const shown = await lineOf(receipt(detail));
    expect(shown).toBe(line);
    expect(shown).not.toMatch(/stopped/i);
  });

  it("names a command it doesn't know in plain words, never the raw record", async () => {
    const line = await lineOf(receipt({ command: "close_position", code: "closed" }));
    expect(line).toBe("Close position on BTC/USD on Kraken (paper)");
    cleanup();
    expect(await lineOf(receipt({ command: "", code: "x" }))).toBe("Paper command on BTC/USD on Kraken (paper)");
    cleanup();
    const odd = await lineOf(receipt({ command: "{\"raw\":1}", code: "x" }));
    expect(odd).toBe("Paper command on BTC/USD on Kraken (paper)");
  });

  it.each([
    [{ command: "disarm", code: "disarmed", outcome: "" }, "Stop: outcome not recorded (BTC/USD on Kraken, paper)"],
    [{ command: "disarm", code: "disarmed", outcome: undefined }, "Stop: outcome not recorded (BTC/USD on Kraken, paper)"],
    [{ command: "pause_entries", code: "x", outcome: "partly_done" }, "Pause: partly done (BTC/USD on Kraken, paper)"],
    [{ command: "disarm", code: "x", outcome: "<b>odd</b>" }, "Stop: outcome not recorded (BTC/USD on Kraken, paper)"],
  ])("never says %o went through when its outcome isn't applied", async (detail, line) => {
    const shown = await lineOf(receipt(detail));
    expect(shown).toBe(line);
    expect(shown).not.toMatch(/^Stopped|^Paused/);
  });

  it("puts the receipt's exact command, outcome and code in the row's title", async () => {
    const cell = await cellOf(receipt({ command: "disarm", code: "disarmed", actor: "mcp:cursor" }));
    expect(cell.getAttribute("title")).toBe("command: disarm · outcome: applied · code: disarmed · by: mcp:cursor");
  });

  it("gives other journal rows no receipt title", async () => {
    const tick: JournalRecordRow = {
      ts: 1_800_000_000,
      kind: "tick",
      venue: "kraken",
      pack: "btc-sma",
      bar_ts: 0,
      mode: "paper",
      summary: "kraken XBTUSD btc-sma (paper): no signal, staying flat",
      detail: { pair: "XBTUSD", mode: "paper", reason: "flat" },
    };
    const cell = await cellOf(tick);
    expect(cell.getAttribute("title")).toBeNull();
    expect(cell.textContent).toBe("kraken XBTUSD btc-sma (paper): no signal, staying flat");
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
