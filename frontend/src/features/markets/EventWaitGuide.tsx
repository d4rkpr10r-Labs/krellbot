import { useState } from "react";
import { getCsrf } from "../../session";
import { PROVIDERS, type Provider } from "./client";
import examples from "./waitExamples.json";

type Phase = "ready" | "waiting" | "filled";
type Balance = { cash: string; fees: string };

// Only these exact synthetic outcomes support the amounts quoted before Start.
const pinned = {
  kalshi: { cash: "97.4125", fees: "0.0875", total: "2.5875" },
  polymarket: { cash: "97.4375", fees: "0.0625", total: "2.5625" },
};

export function WaitingCondition({provider, state, status, reason, expired}: {
  provider: Provider; state: string; status?: string; reason?: string; expired: boolean;
}) {
  if (status && status !== "waiting") return null;
  if (state !== "armed") return <p>New entries are {state}. No entry check is scheduled.</p>;
  if (expired) return <p>The forecast is past its deadline. Another check cannot fill this entry.</p>;
  if (!status) return <p>The first check needs an open market, current fees and fresh quotes for this forecast.</p>;
  if (reason !== "awaiting_post_intent_book")
    return <p>The missing condition is unknown. Refresh the run to check the latest decision.</p>;
  return <p>A fill needs a {provider === "kalshi" ? "Kalshi YES" : "Polymarket token"} book observed after the decision.
    It still needs enough size at the limit or better to fill in full. A book with the original timestamp cannot confirm a fill.</p>;
}

export function EventWaitGuide({ pinnedProvider }: { pinnedProvider?: Provider }) {
  const [selection, setProvider] = useState<Provider>("kalshi");
  const provider = pinnedProvider ?? selection;
  const { recording, strategy } = examples[provider];
  const first = recording.observations[0];
  const price = first.book.yes_asks[0].price;
  const [phase, setPhase] = useState<Phase>("ready");
  const [balance, setBalance] = useState<Balance>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const unit = provider === "kalshi" ? "USD" : "pUSD";

  function reset() {
    setError(false);
    setPhase("ready");
    setBalance(undefined);
  }
  async function step() {
    if (busy) return;
    setBusy(true);
    setError(false);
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
      if (!response.ok) throw new Error();
      const result = await response.json();
      const {account, events} = result;
      if (result.provider !== provider || result.market_id !== recording.market_id || result.source !== "Fixture" ||
          result.observation_count !== count || result.pending_at_end !== (count === 2) ||
          !Array.isArray(events) || events.length !== count ||
          !observations.every((frame,i) => events[i]?.at_ms === frame.captured_at_ms) ||
          !events.slice(0,2).every(e => e.status === "waiting" && e.reason === "awaiting_post_intent_book" && !e.order))
        throw new Error();
      if (count === 2) {
        if (account?.cash !== "100" || account.fees !== "0") throw new Error();
        setPhase("waiting");
      } else {
        const order = events[2].order;
        if (events[2].status !== "filled" || order?.filled !== "5" || order.intent !== "buy_yes" ||
            order.fee !== account?.fees || ![account.cash, account.fees].every(v =>
              typeof v === "string" && /^\d+(\.\d+)?$/.test(v) && Number(v) > 0) ||
            Number(account.cash) + Number(account.fees) !== 97.5) throw new Error();
        if (pinnedProvider && (account.cash !== pinned[provider].cash || account.fees !== pinned[provider].fees))
          throw new Error();
        setPhase("filled");
      }
      setBalance({cash:account.cash, fees:account.fees});
    } catch { setError(true); }
    finally { setBusy(false); }
  }

  return <details className="market-wait-guide">
    <summary>{pinnedProvider ? "Try the pinned " + PROVIDERS[provider] + " example" : "Why is the paper run waiting?"}</summary>
    <p>Try a synthetic replay offline. No provider calls or changes to paper holdings.</p>
    {!pinnedProvider && <label className="market-field">Example venue
      <select disabled={busy} value={provider} onChange={e=>{reset();setProvider(e.target.value as Provider);}}>
        <option value="kalshi">{PROVIDERS.kalshi}</option>
        <option value="polymarket">{PROVIDERS.polymarket}</option>
      </select>
    </label>}
    <p>Synthetic market · {first.market.title} · {recording.market_id}.
      This example uses its own forecast and does not edit your setup.</p>
    <p>Start with {strategy.capital} {unit}. The example estimates a {Number(strategy.probability_yes) * 100}% chance
      of YES and asks for {strategy.quantity} contracts at {price} each.</p>
    <p>Buy the side with the highest positive advantage after fees, at least {strategy.minimum_edge} per contract.
      A fill needs a later book with enough size before the forecast expires.</p>
    <p>If YES pays zero, the maximum loss is the purchase price plus fees.
      {pinnedProvider && <> This pinned purchase would cost {pinned[provider].total} {unit},
        including {pinned[provider].fees} {unit} in fees.</>}</p>
    <div role="status">
      {phase === "ready" && <p>First, see what happens when the second check returns the original book.</p>}
      {phase === "waiting" && <p>Both books have the same timestamp. The decision is waiting. No cash was spent.
        Next, check a book recorded two seconds after the decision.</p>}
      {phase === "filled" && <p>5 YES contracts filled on the later book. It still offered enough size at the limit.
        The position is open. Its settlement is unknown.</p>}
      {balance && <p>Remaining cash · {balance.cash} {unit} · Fees · {balance.fees} {unit}</p>}
    </div>
    <button type="button" disabled={busy} onClick={()=>phase === "filled" ? reset() : void step()}>
      {busy ? "Replaying…" : phase === "ready" ? "Replay the repeated book" :
        phase === "waiting" ? "Replay a later book" : "Restart the example"}
    </button>
    {error && <p role="alert">Example unavailable. The replay could not be verified.</p>}
  </details>;
}
