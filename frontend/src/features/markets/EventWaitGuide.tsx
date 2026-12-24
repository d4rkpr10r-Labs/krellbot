import { useState } from "react";
import { getCsrf } from "../../session";
import { PROVIDERS, type Provider } from "./client";
import examples from "./waitExamples.json";

type Phase = "ready" | "waiting" | "filled";
type Balance = { cash: string; fees: string };

const UNAVAILABLE = "Example unavailable. The replay could not be verified.";
const RECONNECT = "Reconnect to the workstation and try again.";
const PLACES = 18;

/** A plain decimal amount as an exact integer, so money is never checked in floating point. */
function exact(value: unknown): bigint | null {
  const match = typeof value === "string" ? /^(\d+)(?:\.(\d+))?$/.exec(value) : null;
  if (!match || (match[2] ?? "").length > PLACES) return null;
  return BigInt(match[1] + (match[2] ?? "").padEnd(PLACES, "0"));
}

// 100 of paper cash less 5 contracts at 0.50. The fee is the only other cost.
const AFTER_FILL = exact("97.5");

export function WaitingCondition({provider, state, status, reason, expired, frozen}: {
  provider: Provider; state: string; status?: string; reason?: string; expired: boolean; frozen: boolean;
}) {
  if (status && status !== "waiting") return null;
  if (state !== "armed") return <p>New entries are {state}. No entry check is scheduled.</p>;
  if (frozen) return <p>New entries are frozen. No check can fill an entry until the freeze is released.</p>;
  if (expired) return <p>The forecast is past its deadline. Another check cannot fill this entry.</p>;
  if (!status) return <p>The first check needs an open market, current fees and fresh quotes for this forecast.</p>;
  if (reason !== "awaiting_post_intent_book")
    return <p>The missing condition is unknown. Refresh the run to check the latest decision.</p>;
  return <p>A fill needs a {provider === "kalshi" ? "Kalshi YES" : "Polymarket token"} book observed after the decision.
    It still needs enough size at the limit or better to fill in full. A book with the original timestamp cannot confirm a fill.</p>;
}

export function EventWaitGuide() {
  const [provider, setProvider] = useState<Provider>("kalshi");
  const [phase, setPhase] = useState<Phase>("ready");
  const [balance, setBalance] = useState<Balance>();
  const [busy, setBusy] = useState(false);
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
    <summary>Why is the paper run waiting?</summary>
    <p>Replay one of two made-up examples, not market data or results. It runs on this workstation.
      No provider is contacted, and no saved run or paper balance changes.</p>
    <label className="market-field">Example venue
      <select disabled={busy} value={provider} onChange={e=>{reset();setProvider(e.target.value as Provider);}}>
        <option value="kalshi">{PROVIDERS.kalshi}</option>
        <option value="polymarket">{PROVIDERS.polymarket}</option>
      </select>
    </label>
    <p>Start with 100 {unit}. The example estimates a 90% chance of YES and asks for 5 contracts at 0.50 each.</p>
    {phase === "ready" && <p>First, see what happens when the second check returns the original book.</p>}
    <div role="status">
      {busy && <p>Replaying the example…</p>}
      {phase === "waiting" && <p>Both books have the same timestamp. The decision is waiting. No cash was spent.
        Next, check a book recorded two seconds after the decision.</p>}
      {phase === "filled" && <p>5 YES contracts filled on the later book. It still offered enough size at the limit.
        The position is open. Its settlement is unknown.</p>}
      {balance && <p>Made-up example · Remaining cash {balance.cash} {unit} · Fees {balance.fees} {unit}</p>}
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
