import { useEffect, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { WatchSession } from "./WatchSession";
import { readJson } from "./client";

type Stats = { attempts: number; unknown: number; p95_ms: number | null };
type Row = {
  provider: string;
  market: string;
  identity: string;
  at_ms: number;
  scope: string;
  mode: string;
  pairs: number;
  fallbacks: number;
  rest: Stats;
  stream: Stats;
  paired_p95_ms: { rest: number | null; stream: number | null };
};

const whole = (n: number) => Number.isSafeInteger(n) && n >= 0;
const duration = (n: number | null) => (n === null ? "unknown" : n + " ms");

function valid(row: Row) {
  const { rest, stream } = row.paired_p95_ms;
  const eligible = row.pairs === 30 && rest !== null && stream !== null && stream < rest;
  return (
    ["kalshi", "polymarket", "coinbase", "kraken"].includes(row.provider) &&
    row.scope === (row.provider === "polymarket" ? "provider_time" : "local_receipt") &&
    typeof row.market === "string" &&
    /^[a-f0-9]{64}$/.test(row.identity) &&
    whole(row.at_ms) &&
    whole(row.pairs) &&
    row.pairs <= 30 &&
    whole(row.fallbacks) &&
    [rest, stream].every((n) => (row.pairs === 0 ? n === null : n !== null && whole(n) && n <= 15000)) &&
    row.mode === (eligible ? "stream" : "rest") &&
    [row.rest, row.stream].every(
      (r) =>
        whole(r.attempts) &&
        whole(r.unknown) &&
        r.unknown <= r.attempts &&
        r.attempts - r.unknown >= row.pairs &&
        (!r.attempts || r.unknown ? r.p95_ms === null : r.p95_ms !== null && whole(r.p95_ms)),
    )
  );
}

function Report() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const request = new AbortController();
    setFailed(false);
    setRows(null);
    readJson<{ source: string; items: Row[] }>("/api/v1/observation-age", request.signal)
      .then((report) => {
        if (
          report.source !== "public_worker_v1" ||
          !Array.isArray(report.items) ||
          !report.items.every(valid)
        )
          throw new Error();
        if (!request.signal.aborted) setRows(report.items);
      })
      .catch(() => {
        if (!request.signal.aborted) setFailed(true);
      });
    return () => request.abort();
  }, [revision]);
  return (
    <>
      <p>
        Public worker readings only. Age at delivery uses provider times for Polymarket and local receipt
        elsewhere. Local receipt cannot measure delay before arrival.
      </p>
      <p>
        Auto selects streaming only after 30 fresh pairs on the same market with lower streaming p95. A
        fallback or missing book resets the qualifying count.
      </p>
      <button type="button" onClick={() => setRevision((n) => n + 1)}>
        Refresh local readings
      </button>
      {failed ? (
        <p role="alert">Local measurements unavailable.</p>
      ) : rows === null ? (
        <p role="status">Reading local measurements…</p>
      ) : rows.length === 0 ? (
        <p>No public worker readings recorded.</p>
      ) : (
        <div className="market-table">
          <table>
            <caption>Most recent 2,048 book requests · p95 age and unknown counts</caption>
            <thead>
              <tr>
                {[
                  "Provider and market",
                  "Time basis",
                  "Last request",
                  "REST",
                  "Stream",
                  "Fallbacks",
                  "Fresh pairs",
                  "Paired p95 REST / stream",
                  "Auto choice",
                ].map((name) => (
                  <th key={name} scope="col">
                    {name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={[row.provider, row.market, row.identity].join(":")}>
                  <th scope="row">
                    {row.provider} · {row.market}
                    {row.provider === "polymarket" && " · " + row.identity.slice(0, 8)}
                  </th>
                  <td>{row.scope === "provider_time" ? "Provider time" : "Local receipt"}</td>
                  <td>{plainTime(row.at_ms).text}</td>
                  {[row.rest, row.stream].map((stats, i) => (
                    <td key={i}>
                      {duration(stats.p95_ms)} · {stats.unknown} of {stats.attempts} unknown
                    </td>
                  ))}
                  <td>{row.fallbacks}</td>
                  <td>{row.pairs} / 30</td>
                  <td>
                    {duration(row.paired_p95_ms.rest)} / {duration(row.paired_p95_ms.stream)}
                  </td>
                  <td>{row.mode === "stream" ? "Stream" : "REST"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

export function ProviderAge() {
  const [open, setOpen] = useState(false);
  return (
    <details className="market-panel" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary><span>Local book age</span> · Continuous capture</summary>
      {open && <><WatchSession /><Report /></>}
    </details>
  );
}
