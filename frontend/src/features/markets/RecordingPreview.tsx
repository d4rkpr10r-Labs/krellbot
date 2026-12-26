import type { Ref } from "react";
import { PROVIDERS, type Provider } from "./client";
import { previewRequest } from "./replayRequest";

type Market = {provider:Provider; market_id:string};
export type Preview = Market & {
  source:string; bytes:number; sha256:string; observation_count:number;
  first_ms:number; last_ms:number; gaps_over_60s:number; book_count:number;
};
const plural = (count:number, word:string) => count + " " + word + (count === 1 ? "" : "s");

/** The workstation checks the bytes a replay sends, as a replay checks them. Nothing runs and nothing is saved. */
export async function inspect(recording:string|File,signal:AbortSignal,market?:Market) {
  const response=await previewRequest(recording,signal);
  const data=await response.json().catch(()=>null);
  // A refusal names its cause, such as another import still running, so the file is not blamed for it.
  if(!response.ok || !data || data.error)
    throw new Error(data?.error?.message ?? "Recording preview unavailable. Check the original JSON, books and observation times.");
  if(data.bytes!==(typeof recording==="string"?new Blob([recording]).size:recording.size))
    throw new Error("Recording preview unavailable.");
  return validatePreview(data as Preview,market);
}

/** The preview's own checks, shared by a file's preview and a watched range's review. */
export function validatePreview(data:Preview,market?:Market) {
  const {provider,market_id,first_ms,last_ms,observation_count:n,book_count,gaps_over_60s:gaps}=data;
  if(!["kalshi","polymarket"].includes(provider) || typeof market_id!=="string"
    || !(provider==="kalshi"?/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/:/^[1-9][0-9]{0,19}$/).test(market_id)
    || !["Fixture",PROVIDERS[provider]+" public data"].includes(data.source)
    || typeof data.sha256!=="string" || !/^[a-f0-9]{64}$/.test(data.sha256)
    || ![n,first_ms,last_ms,book_count,gaps].every(v=>Number.isSafeInteger(v)&&v>=0)
    || n<1 || n>10000 || book_count>n || gaps>=n || last_ms>253402300799999
    || last_ms-first_ms<n-1+60000*gaps || (n===1 && first_ms!==last_ms)
    || (!gaps && last_ms-first_ms>(n-1)*60000)) throw new Error("Recording preview unavailable.");
  if(market && (provider!==market.provider || market_id!==market.market_id))
    throw new Error("The recording does not match the saved pack market.");
  return data;
}

export function RecordingPreview({data:p, ref}:{data:Preview; ref?:Ref<HTMLElement>}) {
  return <section ref={ref} tabIndex={-1} className="market-note" aria-label="Recording preview">
    <p>Checked by the workstation · {plural(p.bytes, "byte")} · {plural(p.gaps_over_60s, "gap")} over 60 seconds</p>
    <p>{PROVIDERS[p.provider]} · {p.market_id} · declared source {p.source}</p>
    <p>{new Date(p.first_ms).toISOString()} to {new Date(p.last_ms).toISOString()}</p>
    <p>{p.book_count} of {plural(p.observation_count, "observation")} {p.book_count === 1 || p.observation_count === 1 ? "has" : "have"} an
      order book. Recorded depth alone cannot establish a fill.</p>
    <p>Recording SHA-256 · <code>{p.sha256}</code></p>
    <p>Replay checks this digest again. Only an independent earlier digest can detect changes made before this check.</p>
  </section>;
}
