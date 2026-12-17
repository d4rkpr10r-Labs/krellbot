import { useRef, useState } from "react";
import { getCsrf } from "../../session";
import { PROVIDERS, type Provider } from "./client";
import { StudyPanel } from "./StudyPanel";

type Preview = {
  status: "inspected"; revision_id: string; id: string; provider: Provider; market_id: string;
  prior_yes: string; minimum_edge: string; max_loss: string; rules_sha256: string;
  decision_ms: number; as_of_ms: number; cutoff_ms: number; reference: string;
  venue: string; pair: string; timeframe: string; comparison: string; strike_usd: string;
};
type Step = {
  status: string; reason: string; cash: string; payout: string; at_ms: number;
  fills: { side: string; price: string; quantity: string; fee: string }[];
};
type Receipt = {
  format: string; pack_sha256: string; recording_sha256: string; spot_sha256: string;
  contract_sha256: string; study_sha256: string; receipt_sha256: string;
  probability_yes: string | null;
  paper: { skip: string | null; sequence: Step[]; sequence_sha256?: string; ledger_sha256?: string };
};

const hash = (v: unknown) => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const text = (v: unknown) => typeof v === "string" && v.trim().length > 0;
const amount = (v: unknown) => typeof v === "string" && /^\d+(\.\d+)?$/.test(v);
const time = (n: number) => Number.isSafeInteger(n) && n > 0 && n < 253402300800000;
const utc = (n: number) => new Date(n).toISOString();
const readable = (value: string) => value.replaceAll("_", " ");

function validPreview(p: Preview) {
  return p?.status === "inspected" && hash(p.revision_id) && hash(p.rules_sha256)
    && (p.provider === "kalshi" || p.provider === "polymarket")
    && [p.id,p.market_id,p.reference,p.venue,p.pair,p.timeframe,p.comparison].every(text)
    && [p.prior_yes,p.minimum_edge,p.max_loss,p.strike_usd].every(amount)
    && [p.decision_ms,p.as_of_ms,p.cutoff_ms].every(time) && p.as_of_ms <= p.decision_ms && p.decision_ms < p.cutoff_ms;
}

function validReceipt(r: Receipt, revision: string) {
  if (r?.format !== "krellbot.joint-paper.v1" || r.pack_sha256 !== revision ||
      ![r.recording_sha256,r.spot_sha256,r.contract_sha256,r.study_sha256,r.receipt_sha256].every(hash) ||
      !Array.isArray(r.paper?.sequence)) return false;
  const p = r.paper;
  const probability = amount(r.probability_yes) && Number(r.probability_yes) <= 1;
  if (p.skip !== null) return text(p.skip) && !p.sequence.length && (probability || r.probability_yes === null);
  return probability && hash(p.sequence_sha256) && hash(p.ledger_sha256) && p.sequence.length >= 2 && p.sequence.length <= 3
    && p.sequence.every((step,i) => time(step.at_ms) && (!i || step.at_ms > p.sequence[i-1].at_ms)
      && text(step.status) && text(step.reason) && amount(step.cash) && amount(step.payout)
      && Array.isArray(step.fills) && step.fills.every(fill => ["buy_yes","buy_no"].includes(fill.side)
        && [fill.quantity,fill.price,fill.fee].every(amount)));
}

function Result({ receipt: r }: { receipt: Receipt }) {
  return <div className="market-result" role="status">
    <strong>Blended YES probability · {r.probability_yes ?? "Unknown"}</strong>
    {r.paper.skip !== null ? <p>Skipped · {readable(r.paper.skip)}</p>
      : <ol>{r.paper.sequence.map(step => <li key={step.at_ms}>
        <strong>{readable(step.status)} · Cash {step.cash} · Payout {step.payout}</strong>
        <p>{utc(step.at_ms)} · {readable(step.reason)}</p>
        {step.fills.map((fill,i) => <p key={i}>
          {readable(fill.side)} · {fill.quantity} at {fill.price} · Fee {fill.fee}
        </p>)}
      </li>)}</ol>}
    <details><summary>Evidence hashes</summary>
      <dl className="market-facts">
        {Object.entries({Receipt:r.receipt_sha256,Study:r.study_sha256,Contract:r.contract_sha256,
          Recording:r.recording_sha256,Spot:r.spot_sha256,Sequence:r.paper.sequence_sha256,Ledger:r.paper.ledger_sha256})
          .map(([key,value]) => <div key={key}><dt>{key}</dt><dd>{value ?? "Unavailable"}</dd></div>)}
      </dl>
    </details>
  </div>;
}

// Preserve the file's original object and duplicate keys for the server's strict JSON reader.
async function decode(file: File) {
  return new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
}

async function request(action: string, body: string) {
  const response = await fetch("/api/v1/prediction-joint/" + action, {
    method: "POST", credentials: "same-origin", redirect: "error", cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() }, body,
  });
  if (!response.ok) throw new Error();
  return response.json();
}

export function JointPaper() {
  const [pack, setPack] = useState<File>();
  const [review, setReview] = useState<Preview>();
  const [saved, setSaved] = useState<"draft" | "validated">();
  const [inputs, setInputs] = useState<File>();
  const [receipt, setReceipt] = useState<Receipt>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);

  async function run(action: "inspect" | "import" | "replay") {
    if (pending.current || !pack) return;
    pending.current = true;
    setBusy(true); setError(""); setReceipt(undefined);
    try {
      if (action === "inspect") {
        if (pack.size > 65536) throw new Error();
        const data = await request(action, '{"pack":' + await decode(pack) + '}');
        if (!validPreview(data)) throw new Error();
        setReview(data);
      } else if (review) {
        const revision = review.revision_id;
        const prefix = '{"revision_id":"' + revision + '",';
        if (action === "import") {
          const reply = await request(action, prefix + '"pack":' + await decode(pack) + '}');
          if (reply.status !== "saved" || reply.revision_id !== revision || !["draft","validated"].includes(reply.state)) throw new Error();
          setSaved(reply.state);
        } else if (saved && inputs) {
          if (inputs.size > 64 * 1024 * 1024) throw new Error();
          const result = await request(action, prefix + '"inputs":' + await decode(inputs) + '}');
          if (!validReceipt(result, revision)) throw new Error();
          setReceipt(result);
        }
      }
    } catch {
      setError(action === "inspect" ? "Cannot inspect this file. Choose a valid joint v3 pack up to 64 KiB."
        : action === "import" ? "Draft unavailable. Select the same pack and inspect it again."
        : "Replay unavailable. Check the saved revision, rules, publication times and holdout restrictions.");
    } finally { pending.current = false; setBusy(false); }
  }

  return <details className="market-panel" data-testid="joint-paper">
    <summary>Joint BTC paper experiment</summary>
    <div className="market-arm" aria-busy={busy}>
      <p>Review a version 3 pack and test one event decision against recorded BTC prices.
        This isolated simulation never arms a strategy. The fixed spot model is uncalibrated.</p>
      <label>Joint pack JSON<input type="file" accept=".json" disabled={busy} onChange={e=>{
        setPack(e.currentTarget.files?.[0]); setReview(undefined); setSaved(undefined);
        setInputs(undefined); setReceipt(undefined); setError("");
      }} /></label>
      {!review ? <button type="button" disabled={busy || !pack} onClick={()=>void run("inspect")}>Inspect joint pack</button>
        : <>
          <h3>{review.id} · {PROVIDERS[review.provider]} · {review.market_id}</h3>
          <p>{review.reference} · {review.comparison} USD {review.strike_usd} at {utc(review.cutoff_ms)}</p>
          <p>Spot proxy · {review.venue} {review.pair} · {review.timeframe}. Prior YES probability {review.prior_yes}.
            Minimum edge {review.minimum_edge} · Maximum loss {review.max_loss}</p>
          <p>Source cutoff {utc(review.as_of_ms)} · Decision {utc(review.decision_ms)}</p>
          <p className="market-note">Verify the settlement reference and rules yourself. Only the venue can settle the event.</p>
          <p>Rules SHA-256 · {review.rules_sha256}</p>
          <p>Pack SHA-256 · {review.revision_id}</p>
          {!saved ? <button type="button" disabled={busy} onClick={()=>void run("import")}>Save as draft</button>
            : <>
              <p role="status">{saved === "draft" ? "Saved locally as a draft." : "This revision was already validated and stays unarmed."} Supply the matching spot history and event recording together, up to 64 MiB.</p>
              <label>Spot and event inputs JSON<input type="file" accept=".json" disabled={busy} onChange={e=>{
                setInputs(e.currentTarget.files?.[0]); setReceipt(undefined); setError("");
              }} /></label>
              <button type="button" disabled={busy || !inputs} onClick={()=>void run("replay")}>Replay joint decision</button>
            </>}
        </>}
      {busy && <p role="status">Checking local evidence…</p>}
      {error && <p role="alert">{error}</p>}
      {receipt && inputs && <>
        <Result receipt={receipt} />
        <StudyPanel key={receipt.receipt_sha256} joint={{
          inputs,revision_id:receipt.pack_sha256,receipt_sha256:receipt.receipt_sha256,study_sha256:receipt.study_sha256,
        }} />
      </>}
    </div>
  </details>;
}
