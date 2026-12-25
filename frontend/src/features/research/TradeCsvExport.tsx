import { useState, type JSX } from "react";
import { exportTimestamp } from "../paper/PaperStatusCsvExport";
import { csvField, guardFormula } from "../paper/RehearsalFillsCsvExport";
import type { ResearchTrade } from "./client";
import "./TradeCsvExport.signal.css";

/**
 * The backtest's completed round trips as a CSV (ADR 0808): every field of
 * each round trip the analytics read served, in the table's order, then the
 * analytics' `basis`. Nothing else: no open position, no missed entries, no
 * other key.
 *
 * Built like the paper fills export (docs/export-schema.md): RFC 4180 with
 * CRLF after every record. A number cell is the served text, digit for
 * digit, and a negative number keeps its minus, so it stays a number. A
 * text cell, or a number cell that is not plain decimal text, goes through
 * the rehearsal export's formula guard, so a leading =, +, -, @, tab or CR
 * reads as text. A null stop is an empty cell.
 */

export const TRADE_CSV_COLUMNS = [
  "entry_ts_ms",
  "exit_ts_ms",
  "bars_held",
  "qty",
  "entry_price",
  "exit_price",
  "entry_fee",
  "exit_fee",
  "fees",
  "exit_kind",
  "planned_stop",
  "stop_fill",
  "net_pnl",
  "return_pct",
  "mae_price",
  "mae_pct",
  "mfe_price",
  "mfe_pct",
] as const;

const PLAIN_NUMBER = /^-?\d+(?:\.\d+)?$/;

function numberCell(value: string | number | null): string {
  if (value === null) {
    return "";
  }
  const text = String(value);
  return csvField(PLAIN_NUMBER.test(text) ? text : guardFormula(text));
}

function textCell(value: string): string {
  return csvField(guardFormula(value));
}

export function tradeCsv(trades: ReadonlyArray<ResearchTrade>, basis: string): string {
  const lines = [[...TRADE_CSV_COLUMNS, "basis"].map(textCell).join(",")];
  for (const trade of trades) {
    const cells = TRADE_CSV_COLUMNS.map((column) =>
      column === "exit_kind" ? textCell(trade.exit_kind) : numberCell(trade[column]),
    );
    lines.push([...cells, textCell(basis)].join(","));
  }
  return `${lines.join("\r\n")}\r\n`;
}

/**
 * The file the browser saves: `krellbot-backtest-round-trips-<job id>-<UTC yyyymmddHHMMSS>.csv`,
 * named by its job as the trace export is, so two backtests' files differ.
 */
export function tradeCsvFilename(jobId: string | null, date: Date = new Date()): string {
  return `krellbot-backtest-round-trips-${jobId ? jobId : "unk"}-${exportTimestamp(date)}.csv`;
}

/** Hands `csv` to the browser as a download; the anchor and object URL are always released. */
function saveCsv(csv: string, filename: string): void {
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a");
  let attached = false;
  try {
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    attached = true;
    anchor.click();
  } finally {
    if (attached) {
      document.body.removeChild(anchor);
    }
    URL.revokeObjectURL(url);
  }
}

type SaveState = { kind: "idle" } | { kind: "saved"; count: number; filename: string } | { kind: "failed" };

export function TradeCsvExport({
  trades,
  basis,
  jobId,
}: {
  trades: ReadonlyArray<ResearchTrade>;
  basis: string;
  jobId: string | null;
}): JSX.Element {
  const [state, setState] = useState<SaveState>({ kind: "idle" });
  const save = (): void => {
    const filename = tradeCsvFilename(jobId);
    try {
      saveCsv(tradeCsv(trades, basis), filename);
    } catch {
      setState({ kind: "failed" });
      return;
    }
    setState({ kind: "saved", count: trades.length, filename });
  };
  return (
    <>
      <button
        type="button"
        className="kbot-research__action kbot-research__trade-export"
        data-testid="research-analytics-trades-export"
        onClick={save}
      >
        Export round trips (CSV)
      </button>
      <p className="kbot-research__panel-note" role="status" data-testid="research-analytics-trades-export-status">
        {state.kind === "saved"
          ? `Saved ${state.count} backtest round trip${state.count === 1 ? "" : "s"} to ${state.filename}.`
          : state.kind === "failed"
            ? "Your browser didn't take the file. No file was saved."
            : "Every round trip in the table, each value exactly as recorded. Backtest, not market performance."}
      </p>
    </>
  );
}
