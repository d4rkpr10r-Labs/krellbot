import { useEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";

type Replay = {
  venue: string;
  pair: string;
  stop_model: { id: string };
  scenario_sha256: string;
  bar_count: number;
  first_stop: { index: number; trigger: string } | null;
};

const labels = {
  unknown: "Order unknown. Both levels were touched in the same candle.",
  stop: "Stop reached first.",
  take_profit: "Take-profit reached first.",
  none: "Neither level was reached.",
};
type Detail = {
  status: string;
  schema_version: string;
  scenario_sha256: string;
  unavailable?: { message: string };
  index: number;
  stop: string;
  take_profit: string;
  first: keyof typeof labels;
  child_ts_ms: number | null;
  bar_ts_ms: number;
  interval_ms: number;
  source: string;
  size: string;
  csv_sha256: string;
  inspection_sha256: string;
};

export function SpotIntrabar({ replay }: { replay: Replay }) {
  const [index, setIndex] = useState(String(replay.first_stop?.index ?? 0));
  const [stop, setStop] = useState(replay.first_stop?.trigger ?? "");
  const [profit, setProfit] = useState("");
  const [csv, setCsv] = useState("");
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  function clear() {
    setDetail(null);
    setError("");
  }
  async function inspect() {
    clear();
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    const payload = {
      venue: replay.venue,
      pair: replay.pair,
      stop_model: replay.stop_model.id,
      index: Number(index),
      stop,
      take_profit: profit,
      csv,
      scenario_sha256: replay.scenario_sha256,
    };
    try {
      const response = await fetch("/api/v1/paper/intrabar-detail", {
        method: "POST",
        credentials: "same-origin",
        redirect: "error",
        signal: controller.signal,
        headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
        body: JSON.stringify(payload),
      });
      if (controller.signal.aborted) return;
      if (!response.ok) {
        setError(
          response.status === 400
            ? "Check the bar and prices. Use a positive stop below the take-profit level."
            : response.status === 413
              ? "Use a smaller CSV for a single bar."
              : "Refresh the replay and try again.",
        );
        return;
      }
      const row = (await response.json()) as Detail;
      if (controller.signal.aborted) return;
      if (row.status === "unavailable") setError(row.unavailable?.message || "Intrabar detail unavailable.");
      else if (
        row.status !== "inspected" ||
        row.schema_version !== "1" ||
        row.source !== "unverified_csv" ||
        row.size !== "unknown" ||
        row.scenario_sha256 !== payload.scenario_sha256 ||
        row.index !== payload.index ||
        row.stop !== stop ||
        row.take_profit !== profit ||
        !Object.hasOwn(labels, row.first) ||
        !Number.isSafeInteger(row.bar_ts_ms) ||
        !Number.isSafeInteger(row.interval_ms) ||
        row.interval_ms < 60000 ||
        (row.first === "none" ? row.child_ts_ms !== null : !Number.isSafeInteger(row.child_ts_ms)) ||
        ![row.csv_sha256, row.inspection_sha256].every((h) => /^[a-f0-9]{64}$/.test(h))
      )
        setError("Could not verify this result. Run the stop replay again.");
      else setDetail(row);
    } catch {
      if (!controller.signal.aborted)
        setError("Could not verify this result. Refresh the replay and try again.");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <details className="kbot-paper-runs__export-details">
      <summary>Inspect a bar</summary>
      <p>
        Suppose a long position already had both levels at the open. Which did the price reach first? This
        check uses unverified data and cannot establish fill price or size. It leaves the replay unchanged.
      </p>
      <p>
        Paste all shorter candles for one bar with the header <code>ts_ms,open,high,low,close,volume</code>.
        Use opening times in milliseconds, equal whole-minute intervals and no gaps.
      </p>
      <fieldset className="kbot-paper-runs__intrabar" onChange={clear} disabled={busy}>
        <legend>Hypothetical levels</legend>
        <label>
          Bar index (0–{replay.bar_count - 1}){" "}
          <input
            type="number"
            min="0"
            max={replay.bar_count - 1}
            value={index}
            onChange={(e) => setIndex(e.target.value)}
          />
        </label>
        <label>
          Stop price <input inputMode="decimal" value={stop} onChange={(e) => setStop(e.target.value)} />
        </label>
        <label>
          Take-profit price{" "}
          <input inputMode="decimal" value={profit} onChange={(e) => setProfit(e.target.value)} />
        </label>
        <label>
          Lower-timeframe CSV{" "}
          <textarea rows={4} cols={20} value={csv} onChange={(e) => setCsv(e.target.value)} />
        </label>
        <button
          type="button"
          className="kbot-paper-runs__action"
          disabled={!index || !stop || !profit || !csv}
          onClick={inspect}
        >
          {busy ? "Checking…" : "Check order"}
        </button>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {detail && (
        <div role="status">
          <p>{labels[detail.first]}</p>
          <p>
            Bar at {plainTime(detail.bar_ts_ms).text} · {detail.interval_ms / 60000} min candles
            {detail.child_ts_ms !== null &&
              " · First touch in the candle starting " + plainTime(detail.child_ts_ms).text}
          </p>
          <p>
            CSV <code>{detail.csv_sha256}</code>
          </p>
          <p>
            Inspection <code>{detail.inspection_sha256}</code>
          </p>
        </div>
      )}
    </details>
  );
}
