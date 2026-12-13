import { PinnedPlanTrial } from "./PinnedPlanTrial";
import { useState } from "react";
import type { StarterExample } from "./StarterPicker.client";
import plans from "./paperPlanExamples.json";

type Choice = keyof typeof plans;
const descriptions: Record<Choice,string> = {
  recurring: "Buy up to 25 USD per eligible close. With 1,000 USD, look for a second buy, a smaller third buy and then a skip at the 60 USD cap.",
  scaled: "Buy up to 40 then 60 USD on consecutive eligible closes. Sell 30% at a 5% gain and the rest at 10%. A 2% trailing stop can tighten protection sooner.",
  timed: "Try up to 25 USD every five bars, with a 100 USD cap. A buy at or below 10 USD can fill through two more closes. Exit six bars after the first fill.",
  grid: "Split the budget equally across 10 and 8 USD bids. Offer at 12 and 10 respectively. A candle must cross a price. Size available is unknown.",
  depth: "Split the budget equally across 10 and 8 USD bids. Offer at 12 and 10 respectively. Supply both sides of the book at every close. Depth can limit fills.",
  basket: "Aim for 50% BTC, 30% ETH and 20% USD. Rebalance beyond 0.05 percentage points of drift. Supply aligned candles for both assets.",
  short: "Borrow to sell short at 2× isolated leverage. Supply public terms, mark candles and borrow rates. An adverse mark can trigger liquidation.",
  perpetualLong: "Open a long perpetual at 2× isolated leverage. Supply public terms, mark candles and signed funding rates. A falling mark can trigger liquidation.",
  perpetualShort: "Open a short perpetual at 2× isolated leverage. Supply public terms, mark candles and signed funding rates. A rising mark can trigger liquidation.",
};

type EditorState = { occupied: boolean; unsaved: string | null };

export function PaperPlanExamples({ editor, onPick }: {
  editor: EditorState;
  onPick: (example: StarterExample) => void;
}) {
  const [choice, setChoice] = useState<Choice>("recurring");
  // The editor changes identity on every edit, including unfinished form input.
  const [replacing, setReplacing] = useState<EditorState|null>(null);
  const [loaded, setLoaded] = useState(false);
  const plan = plans[choice];
  const scheduled = "budget_schedule" in plan.execution;
  function copy() {
    setReplacing(null);
    setLoaded(true);
    onPick({id:plan.id,label:plan.label,description:descriptions[choice],pack:plan});
  }
  return <details className="kbot-paper-plans" data-testid="paper-plans"
    onToggle={e=>{if (!e.currentTarget.open) setReplacing(null);}}>
    <summary><strong>Paper plan examples</strong> · Recurring buys, grids, baskets and margin</summary>
    <div className="kbot-strategy-editor__group-body">
      <label className="kbot-strategy-editor__field">Example plan
        <select className="kbot-strategy-editor__input" value={choice} onChange={e=>{
          setChoice(e.target.value as Choice);
          setReplacing(null);
          setLoaded(false);
        }}>
          {Object.entries(plans).map(([key,value])=><option key={key} value={key}>{value.label}</option>)}
        </select>
      </label>
      <div data-testid="paper-plan-terms" aria-live="polite" className="kbot-strategy-editor__hint">
        <p>{plan.markets[0].venue} · {plan.markets.map(m=>m.pair).join(" and ")} · hourly bars.
          {" "}The last two closes must average above zero. Account cap {plan.risk.max_account_pct}%.
          {" "}Initial stop {plan.risk.stop.pct}%.</p>
        <p>{descriptions[choice]}</p>
        {scheduled ? <p>After validation, choose Open in Run. Check fees and the scheduler.
          A smaller balance can reduce the budget. Order minimums can prevent a buy. Check Operations → Journal for fills and skips.</p>
          : <p>After validation, choose Forward paper account. Supply the data yourself, including every new
            observation needed to exit. To return, reopen the same revision in the Library and read its account.</p>}
      </div>
      <PinnedPlanTrial key={choice} plan={choice} />
      <p className="kbot-strategy-editor__hint">Illustrative settings for paper only. Starting a draft makes no trades.</p>
      {replacing === editor ? <>
        <p role="alert">Replace the editor with {plan.label}? Unsaved edits will be lost. Saved versions stay in the Library.</p>
        <div className="kbot-strategy-editor__actions">
          <button type="button" className="kbot-strategy-editor__action" onClick={()=>setReplacing(null)}>Keep editing</button>
          <button type="button" className="kbot-strategy-editor__action" onClick={copy}>Replace editor contents</button>
        </div>
      </> : <>
        <button type="button" className="kbot-strategy-editor__action"
          onClick={()=>editor.occupied ? setReplacing(editor) : copy()}>Use as new draft</button>
        {loaded && editor.unsaved === JSON.stringify(plan, null, 2) && <p role="status">Example copied. Review the rules, then Save and Validate. Identical drafts reuse
          a saved revision. To create a separate forward account, change the label before saving.</p>}
      </>}
    </div>
  </details>;
}
