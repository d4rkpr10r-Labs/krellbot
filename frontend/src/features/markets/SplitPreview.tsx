import { useState } from "react";
import { getCsrf } from "../../session";

type Boundary = { cutoff_ms: number; embargo_ms: number };
type Counts = { n: number; paired: number; unmatched: number; clusters: number; sparse: boolean };
type Preview = Boundary & { train: Counts; test: Counts; purged: number; preview_token: string };

function boundary(form: HTMLFormElement): Boundary {
  const values = new FormData(form);
  return {
    cutoff_ms: Date.parse(String(values.get("cutoff")) + "Z"),
    embargo_ms: Number(values.get("minutes")) * 60000,
  };
}

const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
const token = (digest: string) => typeof digest === "string" && /^[a-f0-9]{64}$/.test(digest);

function verified(data: Preview, input: Boundary) {
  return Object.keys(data).length === 6 && token(data.preview_token) && count(data.purged) &&
    count(data.cutoff_ms) && count(data.embargo_ms) && data.cutoff_ms > data.embargo_ms &&
    data.cutoff_ms === input.cutoff_ms && data.embargo_ms === input.embargo_ms &&
    [data.train, data.test].every(c => Object.keys(c).length === 5 &&
      [c.n, c.paired, c.unmatched, c.clusters].every(count) && c.paired + c.unmatched === c.n &&
      c.clusters <= c.paired && (c.clusters === 0) === (c.paired === 0) &&
      c.sparse === (c.n < 100 || c.clusters < 30 || 5 * c.paired < 4 * c.n));
}

async function submit(action: "preview" | "confirm", body: object) {
  const response = await fetch("/api/v1/prediction-forecasts/split", {
    method: "POST", cache: "no-store", credentials: "same-origin", redirect: "error",
    headers: {
      "X-Krellbot-Split-Action": action,
      "Content-Type": "application/json",
      "X-Krellbot-CSRF": getCsrf(),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error();
  return response.json();
}

function Summary({ name, counts }: { name: string; counts: Counts }) {
  return <p>{name} · {counts.paired} of {counts.n} scored forecasts paired with a midpoint
    across {counts.clusters} paired event groups · {counts.unmatched} unmatched ·{" "}
    {counts.sparse ? "Below coverage requirements" : "Coverage requirements met"}.</p>;
}

export function SplitPreview({ rows, refresh }: { rows: number; refresh: () => void }) {
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState<Preview>();
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState("");
  function reset() {
    setConsent(false);
    setReview(undefined);
    setError("");
  }
  async function preview(form: HTMLFormElement) {
    if (busy) return;
    const input = boundary(form);
    reset();
    setBusy(true);
    try {
      const data: Preview = await submit("preview", input);
      if (!verified(data, input)) throw new Error();
      setReview(data);
    } catch {
      setError("Coverage preview unavailable. Check dates, refresh forecasts and try again.");
    } finally {
      setBusy(false);
    }
  }
  const sparse = review && (review.train.sparse || review.test.sparse);
  const eligible = review && review.train.n > 0 && review.test.n > 0;
  async function confirm(form: HTMLFormElement | null) {
    if (!form || busy || !review || !eligible || (sparse && !consent)) return;
    const input = boundary(form);
    if (input.cutoff_ms !== review.cutoff_ms || input.embargo_ms !== review.embargo_ms) return reset();
    setBusy(true);
    try {
      const result = await submit("confirm", {
        ...input, preview_token: review.preview_token, acknowledge_sparse: consent,
      });
      if (result.state !== "locked" || !token(result.sha256)) throw new Error();
      refresh();
    } catch {
      reset();
      setError("Lock unconfirmed. Refresh forecasts and check coverage again before retrying.");
    } finally {
      setBusy(false);
    }
  }

  return <form onSubmit={e => { e.preventDefault(); void preview(e.currentTarget); }}>
    <p>Check pending outcomes first. Lock forecast split opens a coverage preview.
      Only the separate confirmation permanently freezes this home’s samples and any missing quotes.</p>
    <fieldset className="market-controls" disabled={busy} onChange={reset}>
      <legend>Preview grouped forecasts</legend>
      <label className="market-field">Cutoff (UTC)<input name="cutoff" type="datetime-local" required /></label>
      <label className="market-field">Embargo before cutoff (minutes)
        <input name="minutes" type="number" min="0" step="1" defaultValue="0" required /></label>
      <button disabled={rows < 2}>Lock forecast split</button>
    </fieldset>
    {busy && <p role="status">Checking forecast coverage…</p>}
    {error && <p role="alert">{error}</p>}
    {review && <section aria-label="Coverage before lock">
      <h3>Coverage before lock</h3>
      <p>Cutoff {new Date(review.cutoff_ms).toISOString()} · {review.embargo_ms / 60000} min embargo
        {" "}· {review.purged} purged</p>
      <Summary name="Training" counts={review.train} />
      <Summary name="Held out" counts={review.test} />
      <p>Each sample needs 100 scored forecasts, 30 paired event groups and 80% midpoint coverage
        for comparison. No scores or outcomes are shown here.</p>
      {!eligible ? <p>You need independent settled events before and after the cutoff.</p> : <>
        {sparse && <label><input type="checkbox" checked={consent} disabled={busy}
          onChange={event => setConsent(event.target.checked)} />
          I understand that undercovered samples will remain counts only after locking.</label>}
        <button type="button" disabled={busy || (sparse && !consent)}
          onClick={event => void confirm(event.currentTarget.form)}>Confirm permanent lock</button>
      </>}
    </section>}
  </form>;
}
