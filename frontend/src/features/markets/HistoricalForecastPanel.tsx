import { useState } from "react";
import { getCsrf } from "../../session";
import { Report, type Scores, validScores } from "./ForecastPanel";

type ResponseData = {
  origin: string;
  input_sha256: string;
  scores: Scores & { excluded: number };
};
type Sample = { digest: string; excluded: number; scores: Scores };

function project(data: ResponseData): Sample {
  const { scores: raw, input_sha256: digest } = data;
  if (data.origin !== "unverified_history" || typeof digest !== "string" || !/^[a-f0-9]{64}$/.test(digest) ||
      !validScores(raw) || "comparison" in raw) throw new Error();
  const { n, paired, unmatched, clusters, excluded } = raw;
  if (!Number.isSafeInteger(excluded) || excluded < 0 || n + excluded < 1 || n + excluded > 2000) throw new Error();
  // Apply the same integer floors as forecast_assessment._report before formatting.
  if (raw.coverage_only || n < 100 || clusters < 30 || 5 * paired < 4 * n) {
    return { digest, excluded, scores: { coverage_only:true, n, paired, unmatched, clusters } };
  }
  return { digest, excluded, scores:raw };
}

export function HistoricalForecastPanel() {
  const [file, setFile] = useState<File>();
  const [sample, setSample] = useState<Sample>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function select(next?: File) {
    setSample(undefined);
    if (next && (!next.size || next.size > 2 * 1024 * 1024)) {
      setFile(undefined);
      setError("Choose a nonempty JSON file up to 2 MiB.");
      return;
    }
    setFile(next);
    setError("");
  }

  async function score() {
    if (!file || busy) return;
    setBusy(true);
    setSample(undefined);
    setError("");
    try {
      // The API must see all original keys, including duplicates.
      const response = await fetch("/api/v1/prediction-forecasts/history", {
        method:"POST", cache:"no-store", credentials:"same-origin", redirect:"error",
        headers:{ "Content-Type":"application/json", "X-Krellbot-CSRF":getCsrf() },
        body:file,
      });
      if (!response.ok) throw new Error();
      setSample(project(await response.json()));
    } catch {
      setError("Could not score this file. Check the forecast-history/v1 format, row count and session.");
    } finally {
      setBusy(false);
    }
  }

  return <details className="market-panel">
    <summary>Historical forecast research</summary>
    <p>Research only. This unverified file may reflect hindsight. It stays separate from local
      declarations, frozen samples and paper runs.</p>
    <p className="market-note">Choose a forecast-history/v1 JSON file with 1–2,000 rows, up to 2 MiB.
      Scoring sends the file to this workstation for an in-memory calculation.</p>
    <div className="market-controls" aria-busy={busy}>
      <label className="market-field">Forecast history JSON
        <input type="file" accept=".json,application/json" disabled={busy} onChange={e => select(e.currentTarget.files?.[0])} />
      </label>
      <button type="button" disabled={!file || busy} onClick={() => void score()}>Score historical file</button>
    </div>
    {busy && <p role="status">Scoring historical evidence…</p>}
    {error && <p role="alert">{error}</p>}
    {sample && <>
      <p className="market-note" style={{overflowWrap:"anywhere"}}>{sample.excluded} excluded · Parsed document SHA-256 <code>{sample.digest}</code></p>
      <Report label="Unverified history" scores={sample.scores} />
    </>}
  </details>;
}
