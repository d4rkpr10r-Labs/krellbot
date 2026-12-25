import { useEffect, useRef, useState } from "react";
import { exactTitle, formatMoney, roundHalfEven } from "../../components/format/decimalFormat";
import { humanPair } from "../../components/format/marketName";
import { plainTime } from "../../components/format/timeFormat";
import { readJson } from "../markets/client";
import type { PaperRun } from "./client";

type Scenario = {
  venue: string;
  pair: string;
  pack_id: string;
  scenario_sha256: string;
  stop_model: { id: string };
  fill_model: { id: string; size: string };
  fee_bps: number;
  slippage_bps: number;
  decision_changes: number;
  first_change: { index: number; bar_ts: number } | null;
  pnl: string;
  pnl_delta: string;
};
type Sweep = {
  schema_version: string;
  status: string;
  unavailable?: { message: string };
  baseline_sha256: string;
  variants: Scenario[];
};

function complete(sweep: Sweep, run: PaperRun, model: string): boolean {
  const rows = sweep.variants;
  if (
    sweep.status !== "simulated" ||
    sweep.schema_version !== "1" ||
    !Array.isArray(rows) ||
    rows.length !== 6 ||
    rows[0]?.scenario_sha256 !== sweep.baseline_sha256 ||
    new Set(rows.map((r) => r.scenario_sha256)).size !== 6
  )
    return false;
  return rows.every((row, i) => {
    const factor = [1, 0, 2][i % 3];
    return (
      row.venue === run.venue &&
      row.pair === run.pair &&
      row.pack_id === run.pack_id &&
      row.stop_model?.id === model &&
      row.fill_model?.size === "unknown" &&
      row.fill_model.id === (i < 3 ? "next_open" : "bar_close") &&
      /^[a-f0-9]{64}$/.test(row.scenario_sha256) &&
      Number.isSafeInteger(row.fee_bps) &&
      row.fee_bps === rows[0].fee_bps * factor &&
      Number.isSafeInteger(row.slippage_bps) &&
      row.slippage_bps === rows[0].slippage_bps * factor &&
      Number.isSafeInteger(row.decision_changes) &&
      row.decision_changes >= 0 &&
      (row.decision_changes === 0
        ? row.first_change === null
        : Number.isSafeInteger(row.first_change?.index) && Number.isSafeInteger(row.first_change?.bar_ts)) &&
      [row.pnl, row.pnl_delta].every(
        (amount) => typeof amount === "string" && /^-?\d+(?:\.\d+)?(?:E[+-]?\d+)?$/.test(amount),
      )
    );
  });
}

const DECIMAL_PARTS = /^[-+]?\d*(?:\.(\d*))?(?:[eE]([-+]?\d+))?$/;

/** The exact amount in plain notation: the engine writes "0E-10" for a zero, "1E-7" for a tenth of a millionth. */
function plainAmount(amount: string): string {
  const parts = DECIMAL_PARTS.exec(amount);
  const places = parts === null ? 0 : Math.max(0, (parts[1] ?? "").length - Number(parts[2] ?? 0));
  const exact = roundHalfEven(amount, places) ?? amount;
  return /^-?0(?:\.0*)?$/.test(exact) ? "0" : exact;
}

/** Simulated money in the quote's cents, its exact value on hover. */
function Amount({ value, quote }: { value: string; quote: string }) {
  const exact = plainAmount(value);
  const shown = formatMoney(exact, quote) ?? exact;
  return <span title={exactTitle(exact, quote, shown)}>{shown}</span>;
}

/** The first changed bar, counted from one, and its time. */
function FirstChange({ change }: { change: Scenario["first_change"] }) {
  if (change === null) return <>None</>;
  const at = plainTime(change.bar_ts);
  return (
    <>
      Bar {change.index + 1}, <time dateTime={at.iso ?? undefined}>{at.text}</time>
    </>
  );
}

export function SpotSensitivity({ run, model }: { run: PaperRun; model: string }) {
  // The engine's P&L is in the pair's quote asset.
  const quote = humanPair(run)?.split("/")[1] ?? "";
  const [rows, setRows] = useState<Scenario[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  async function compare() {
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setRows(null);
    setError("");
    const query = new URLSearchParams({ venue: run.venue, pair: run.pair, stop_model: model });
    try {
      const sweep = await readJson<Sweep>("/api/v1/paper/bar-sensitivity?" + query, controller.signal);
      if (controller.signal.aborted) return;
      if (!complete(sweep, run, model))
        setError(sweep.unavailable?.message || "Sensitivity unavailable for these inputs.");
      else setRows(sweep.variants);
    } catch {
      if (!controller.signal.aborted) setError("Sensitivity unavailable. Refresh runs and try again.");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <div>
      <button type="button" className="kbot-paper-runs__action" disabled={busy} onClick={compare}>
        {busy ? "Comparing…" : "Compare timing and costs"}
      </button>
      {error && <p role="alert">{error}</p>}
      {rows && (
        <div role="status">
          <p>
            Compare with the first row, next open at modeled costs. A changed bar has a different fill action
            or ends flat instead of long, or vice versa. Size and price alone do not count.
          </p>
          <p>
            Bar close uses completed candles only. A new stop first protects the next bar. P&amp;L includes
            open positions at the last close, in quote currency.
          </p>
          <div className="kbot-paper-runs__scroll" tabIndex={0} role="region" aria-label="Timing and costs">
            <table className="kbot-paper-runs__fills" aria-label="Simulated sensitivity">
              <thead>
                <tr>
                  {[
                    "Fill",
                    "Fee / slip (bps)",
                    "Changed bars",
                    "First change",
                    "Simulated P&L",
                    "P&L change",
                  ].map((label) => (
                    <th key={label} scope="col">
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.scenario_sha256}>
                    <th scope="row">{row.fill_model.id === "next_open" ? "Next open" : "Bar close"}</th>
                    <td>
                      {row.fee_bps} / {row.slippage_bps}
                    </td>
                    <td>{row.decision_changes}</td>
                    <td>
                      <FirstChange change={row.first_change} />
                    </td>
                    <td>
                      <Amount value={row.pnl} quote={quote} />
                    </td>
                    <td>
                      <Amount value={row.pnl_delta} quote={quote} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
