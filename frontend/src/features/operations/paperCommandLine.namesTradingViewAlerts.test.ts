/**
 * A paper arm that a signed TradingView alert gave reads as the alert's in the
 * Operations journal, never as the person's own: the line starts with
 * "TradingView alert:", whether the arm went through or was refused. The
 * person's own arm still reads without a name. Every receipt here is a fixture
 * shaped as the alert delivery journals it; no number is market performance.
 */
import { describe, expect, it } from "vitest";
import type { JournalRecordRow } from "./client";
import { paperCommandLine, paperCommandTitle } from "./paperCommandLine";

function receipt(detail: Record<string, unknown>): JournalRecordRow {
  const full = {
    command: "arm",
    actor: "tradingview",
    mode: "paper",
    venue: "kraken",
    pair: "SUIUSD",
    pack_id: "scheduled-sui",
    outcome: "applied",
    code: "armed",
    ...detail,
  };
  return {
    ts: 1_800_000_000,
    kind: "paper_command",
    venue: "kraken",
    pack: "scheduled-sui",
    bar_ts: 0,
    mode: "paper",
    summary: JSON.stringify(full),
    detail: full,
  };
}

describe("a paper arm from a TradingView alert in the journal", () => {
  it("names the alert first, armed or refused", () => {
    expect(paperCommandLine(receipt({}))).toBe("TradingView alert: Arm on SUI/USD on Kraken (paper)");
    expect(paperCommandLine(receipt({ outcome: "refused", code: "user_policy_denied" }))).toBe(
      "TradingView alert: Arm refused: user policy denied (SUI/USD on Kraken, paper)",
    );
    expect(paperCommandTitle(receipt({}))).toBe("command: arm · outcome: applied · code: armed · by: tradingview");
  });

  it("still reads the person's own arm without a name", () => {
    expect(paperCommandLine(receipt({ actor: "person" }))).toBe("Arm on SUI/USD on Kraken (paper)");
  });
});
