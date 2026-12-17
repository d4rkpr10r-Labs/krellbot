import { useState } from "react";

const MODEL = "Local Beta-Bernoulli v1";
type Inputs = {
  provider: string; market_id: string; yes: number; total: number; as_of_ms: number; expires_at_ms: number;
};
type Review = { inputs: Inputs; digest: string; probability: number };

function values(form: HTMLFormElement): Inputs {
  const data = new FormData(form);
  const text = (name:string) => String(data.get(name));
  return {
    provider:text("provider"), market_id:text("market").trim(), yes:Number(text("yes")), total:Number(text("total")),
    as_of_ms:Date.parse(text("as_of")+"Z"), expires_at_ms:Date.parse(text("expiry")+"Z"),
  };
}

type Details = {
  model_review_sha256?: string;
  source?: string; input_version?: string; as_of_ms?: number; expires_at_ms?: number; probability_yes?: string;
};

export function ModelEvidence({row}: {row: Details}) {
  if (row.source !== MODEL) return null;
  const stamp = (n: number | undefined) => typeof n === "number" && Number.isSafeInteger(n) && n > 0 && n < 8.64e15
    ? new Date(n).toISOString() : "unknown";
  const reviewed = typeof row.model_review_sha256 === "string" && /^[0-9a-f]{64}$/.test(row.model_review_sha256);
  return <p className="market-note">{reviewed ? "Reviewed local calculation" : "Model origin unverified"}
    {" "}· Declared source · {MODEL} · {row.input_version}
    {" "}· YES {row.probability_yes} · Data through {stamp(row.as_of_ms)} · Expiry {stamp(row.expires_at_ms)}</p>;
}

type Props = { request: (path: string, body: object) => Promise<unknown>; refresh: () => void };

export function LocalForecast({request, refresh}: Props) {
  const [review, setReview] = useState<Review>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const reset = () => { setReview(undefined); setError(""); };
  async function preview(form: HTMLFormElement) {
    if (busy) return;
    const inputs = values(form);
    reset();
    setBusy(true);
    try {
      const result = await request("/local-model", {inputs}) as {
        forecast: Details & {provider:string; market_id:string; horizon:string}; sha256:string;
      };
      const f = result.forecast;
      const probability = Number(f.probability_yes);
      if (!/^[a-f0-9]{64}$/.test(result.sha256) || f.provider !== inputs.provider ||
        f.market_id !== inputs.market_id || f.horizon !== "resolution" || f.source !== MODEL ||
        f.input_version !== "operator-counts-v1/"+inputs.yes+"/"+inputs.total ||
        f.as_of_ms !== inputs.as_of_ms || f.expires_at_ms !== inputs.expires_at_ms ||
        !/^0\.\d{12}$/.test(f.probability_yes ?? "") ||
        Math.abs(probability - (inputs.yes+1)/(inputs.total+2)) > 5.01e-13) throw new Error();
      setReview({inputs,probability,digest:result.sha256});
    } catch {
      setError("Preview unavailable. Check market ID, counts, data time and expiry.");
    } finally {
      setBusy(false);
    }
  }
  async function register(form: HTMLFormElement | null) {
    if (!form || busy || !review) return;
    if (JSON.stringify(values(form)) !== JSON.stringify(review.inputs)) return reset();
    setBusy(true);
    try {
      const result = await request("/local-model", {inputs:review.inputs, confirm:review.digest}) as {registered:boolean};
      if (result.registered === true) return refresh();
      if (result.registered !== false) throw new Error();
      setError("This event has prior evidence. The existing declaration stays unchanged.");
    } catch {
      setError("Registration unconfirmed. Refresh forecasts and check expiry before trying again.");
    } finally {
      setReview(undefined);
      setBusy(false);
    }
  }

  return <details>
    <summary>Estimate from past outcomes</summary>
    <p>Enter comparable events resolved before your data time, excluding the target event.
      This local model adds one YES and one NO to the counts. It cannot verify your examples
      or predict trading returns. Registration saves a forecast only. It never starts a run.</p>
    <form onChange={reset} onSubmit={event => {event.preventDefault(); void preview(event.currentTarget);}}>
      <fieldset className="market-controls" disabled={busy}>
        <legend>Local estimate at resolution</legend>
        <label className="market-field">Forecast venue<select name="provider">
          <option value="kalshi">Kalshi</option><option value="polymarket">Polymarket</option>
        </select></label>
        <label className="market-field">Market ID<input name="market" required maxLength={128} /></label>
        <label className="market-field">Resolved examples<input name="total" min="1" max="1000000" type="number" required /></label>
        <label className="market-field">YES outcomes<input name="yes" min="0" max="1000000" type="number" required /></label>
        <label className="market-field">Data through (UTC)<input name="as_of" type="datetime-local" step="1" required /></label>
        <label className="market-field">Forecast expires (UTC)<input name="expiry" type="datetime-local" step="1" required /></label>
        <p>Data time must be in the past. Choose a future expiry within 30 days of the data time.</p>
        <p>Pairing needs an archived market and book from at most 60 seconds before registration,
          captured by the data time. An older data time prevents a midpoint comparison.</p>
        <button>Preview probability</button>
        {review && <>
          <p role="status">YES probability · {Number((review.probability*100).toFixed(8))}% · {MODEL}
            {" "}· {review.inputs.provider} {review.inputs.market_id} · Expires {new Date(review.inputs.expires_at_ms).toISOString()}</p>
          <button type="button" onClick={event => void register(event.currentTarget.form)}>Register forecast</button>
        </>}
      </fieldset>
      {busy && <p role="status">Checking local evidence…</p>}
      {error && <p role="alert">{error}</p>}
    </form>
  </details>;
}
