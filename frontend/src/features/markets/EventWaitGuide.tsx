import { useState } from "react";
import { getCsrf } from "../../session";
import { PROVIDERS, type Provider } from "./client";
import type { EntryGate } from "./predictionFreshness";
import examples from "./waitExamples.json";

type Phase = "ready" | "waiting" | "filled";
type Balance = { cash: string; fees: string };

const UNAVAILABLE = "Example unavailable. The replay could not be verified.";
const RECONNECT = "Reconnect to the workstation and try again.";
export const PLACES = 18;

/** A plain decimal amount as an exact integer, so money is never checked in floating point. */
export function exact(value: unknown): bigint | null {
  const match = typeof value === "string" ? /^(\d+)(?:\.(\d+))?$/.exec(value) : null;
  if (!match || (match[2] ?? "").length > PLACES) return null;
  return BigInt(match[1] + (match[2] ?? "").padEnd(PLACES, "0"));
}

// 100 of paper cash less 5 contracts at 0.50. The fee is the only other cost.
const AFTER_FILL = exact("97.5");

/**
 * What a waiting run needs next. The run engine keeps a decision for max_age_ms (60 s), so on the
 * hourly schedule the next check usually decides again. An observation worker can check sooner.
 */
export function WaitingCondition({provider, state, status, reason, expired, gate, created, now, maxAge}: {
  provider: Provider; state: string; status?: string; reason?: string; expired: boolean; gate: EntryGate;
  created?: number; now: number; maxAge: number;
}) {
  if (status && status !== "waiting") return null;
  if (state !== "armed") return <p>New entries are {state}. No entry check is scheduled.</p>;
  if (expired) return <p>The forecast is past its deadline. Another check cannot fill this entry.</p>;
  if (gate === "unknown") return <p>The entry freeze status is unknown. Whether a check can fill an entry is unknown.</p>;
  if (gate === "frozen") return <p>{status
    ? "New entries are frozen. The next check drops this waiting decision. It cannot fill, even after a release. "
      + "After a release, a later check can make a new decision from fresh quotes."
    : "New entries are frozen. Checks make no entry while the freeze lasts."}</p>;
  if (!status) return <p>The first check needs an open market, current fees and fresh quotes for this forecast.</p>;
  if (gate === "dropped") return <p>{"An entry freeze since this decision dropped it. The next check makes no entry. "
    + "A check after that can make a new decision from fresh quotes."}</p>;
  if (reason !== "awaiting_post_intent_book")
    return <p>The missing condition is unknown. Refresh the run to check the latest decision.</p>;
  const book = provider === "kalshi" ? "Kalshi YES" : "Polymarket token";
  const seconds = maxAge / 1000;
  const lapsed = created !== undefined && Number.isSafeInteger(created) && created > 0 && created <= now
    && now - created > maxAge;
  return <p>{lapsed
    ? `This decision is more than ${seconds} seconds old, so it has lapsed. The next check makes a new decision `
      + `from fresh quotes. A fill then needs a ${book} book observed after that decision, with enough size at the `
      + "limit or better."
    : `A decision is kept for up to ${seconds} seconds. A check in that time can fill it only from a ${book} book `
      + "observed after the decision, with enough size at the limit or better. A book with the original timestamp "
      + `cannot confirm a fill. After ${seconds} seconds, the next check makes a new decision from fresh quotes.`}</p>;
}

/** A setup passes its own venue: the guide then shows only that venue's example, with no choice of venue. */
export function EventWaitGuide({ venue }: { venue?: Provider }) {
  const [chosen, setProvider] = useState<Provider>("kalshi");
  const provider = venue ?? chosen;
  const [phase, setPhase] = useState<Phase>("ready");
  const [balance, setBalance] = useState<Balance>();
  const [busy, setBusy] = useState(false);
  const [hasReplayed, setHasReplayed] = useState(false);
  const [error, setError] = useState("");
  const unit = provider === "kalshi" ? "USD" : "pUSD";

  function reset() {
    setError("");
    setPhase("ready");
    setBalance(undefined);
  }
  async function step() {
    if (busy) return;
    setBusy(true);
    setHasReplayed(true);
    setError("");
    const example = examples[provider];
    const count = phase === "ready" ? 2 : 3;
    const observations = example.recording.observations.slice(0, count);
    const recording = {...example.recording, observations};
    try {
      const response = await fetch("/api/v1/prediction-replay", {
        method:"POST", credentials:"same-origin", redirect:"error", cache:"no-store",
        headers:{"Content-Type":"application/json", "X-Krellbot-CSRF":getCsrf()},
        body:JSON.stringify({recording, strategy:example.strategy}),
      });
      if (!response.ok) throw new Error([401, 403].includes(response.status) ? RECONNECT : UNAVAILABLE);
      const result = await response.json();
      const {account, events} = result;
      if (result.provider !== provider || result.market_id !== recording.market_id || result.source !== "Fixture" ||
          result.observation_count !== count || result.pending_at_end !== (count === 2) ||
          !Array.isArray(events) || events.length !== count ||
          !observations.every((frame,i) => events[i]?.at_ms === frame.captured_at_ms) ||
          !events.slice(0,2).every(e => e.status === "waiting" && e.reason === "awaiting_post_intent_book" && !e.order))
        throw new Error(UNAVAILABLE);
      if (count === 2) {
        if (account?.cash !== "100" || account.fees !== "0") throw new Error(UNAVAILABLE);
        setPhase("waiting");
      } else {
        const order = events[2].order;
        const [cash, fees] = [exact(account?.cash), exact(account?.fees)];
        if (events[2].status !== "filled" || order?.filled !== "5" || order.intent !== "buy_yes" ||
            order.fee !== account?.fees || cash === null || fees === null || cash <= 0n || fees <= 0n ||
            cash + fees !== AFTER_FILL) throw new Error(UNAVAILABLE);
        setPhase("filled");
      }
      setBalance({cash:account.cash, fees:account.fees});
    } catch (cause) {
      setError(cause instanceof Error && cause.message === RECONNECT ? RECONNECT : UNAVAILABLE);
    } finally { setBusy(false); }
  }

  return <details className="market-wait-guide">
    {venue ? <>
      <summary>Try a made-up {PROVIDERS[venue]} example first</summary>
      <p>Replay a made-up {PROVIDERS[venue]} example, not market data or results. It runs on this workstation.
        No provider is contacted, and no saved run, paper balance or field in this setup changes.</p>
    </> : <>
      <summary>Why is the paper run waiting?</summary>
      <p>Replay one of two made-up examples, not market data or results. It runs on this workstation.
        No provider is contacted, and no saved run or paper balance changes.</p>
      <label className="market-field">Example venue
        <select disabled={busy} value={provider} onChange={e=>{reset();setProvider(e.target.value as Provider);}}>
          <option value="kalshi">{PROVIDERS.kalshi}</option>
          <option value="polymarket">{PROVIDERS.polymarket}</option>
        </select>
      </label>
    </>}
    <p>Start with 100 {unit}. The example estimates a 90% chance of YES and asks for 5 contracts at 0.50 each.</p>
    {phase === "ready" && <p>First, see what happens when the second check returns the original book.</p>}
    <div role={hasReplayed ? "status" : undefined} aria-live="polite">
      {/* The region is read as a whole, so a running replay hides the previous step. */}
      {busy && <p>Replaying the example…</p>}
      {!busy && phase === "waiting" && <p>Both books have the same timestamp. The decision is waiting. No cash was spent.
        Next, check a book recorded two seconds after the decision.</p>}
      {!busy && phase === "filled" && <p>5 YES contracts filled on the later book. It still offered enough size at the limit.
        The position is open. Its settlement is unknown.</p>}
      {!busy && balance && <p>Made-up example · Remaining cash {balance.cash} {unit} · Fees {balance.fees} {unit}</p>}
    </div>
    {/* aria-disabled, not disabled: a disabled button would drop keyboard focus mid-replay. */}
    <button type="button" aria-disabled={busy} onClick={() => {
      if (busy) return;
      if (phase === "filled") reset(); else void step();
    }}>
      {busy ? "Replaying…" : phase === "ready" ? "Replay the repeated book" :
        phase === "waiting" ? "Replay a later book" : "Restart the example"}
    </button>
    {error && <p role="alert">{error}</p>}
  </details>;
}
