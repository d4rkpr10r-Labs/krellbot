import { useMemo } from "react";
import type { ResearchTrade } from "./client";

const columns = [
  "entry_ts_ms", "exit_ts_ms", "bars_held", "qty", "entry_price", "exit_price", "entry_fee", "exit_fee",
  "fees", "exit_kind", "planned_stop", "stop_fill", "net_pnl", "return_pct", "mae_price", "mae_pct",
  "mfe_price", "mfe_pct",
] as const;

// Strictly typed cells only. Keep every source digit and leave null stops empty.
export function tradeCsv(trades: ResearchTrade[]): string | null {
  const lines = [columns.join(",")];
  for (const trade of trades) {
    for (const column of columns) {
      const value = trade[column];
      if (column === "entry_ts_ms" || column === "exit_ts_ms" || column === "bars_held") {
        if (!Number.isSafeInteger(value)) return null;
      } else if (column === "exit_kind") {
        if (value !== "stop" && value !== "signal") return null;
      } else if (value === null && (column === "planned_stop" || column === "stop_fill")) {
        continue;
      } else if (typeof value !== "string" || !/^-?\d+(?:\.\d+)?$/.test(value)) return null;
    }
    lines.push(columns.map(k => trade[k]).join(","));
  }
  return lines.join("\r\n") + "\r\n";
}

export function TradeCsvExport({ trades }: { trades: ResearchTrade[] }) {
  const csv = useMemo(() => tradeCsv(trades), [trades]);
  if (!csv) return <p>Trade export unavailable. Check recorded amounts.</p>;
  function save() {
    if (!csv) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    link.download = "krellbot-backtest-round-trips.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 0);
  }
  return <button type="button" onClick={save}>Export completed trades CSV</button>;
}
