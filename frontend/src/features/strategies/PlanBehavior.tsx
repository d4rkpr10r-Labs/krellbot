/** Describe the saved paper instructions without inferring orders from a mode name. */
type Entry = { weight_bps: number };
type Plan = {
  entries: Entry[];
  budget_schedule?: { every_bars: number; installment_quote: string; cap_quote: string };
  take_profits?: { gain_bps: number; weight_bps: number }[];
  trailing_stop_bps?: number;
};

const percent = (bps: number) => bps / 100 + "%";

export function PlanBehavior({ execution }: { execution: unknown }) {
  const plan = execution as Plan | undefined;
  const budget = plan?.budget_schedule;
  if (!plan || !budget || !Array.isArray(plan.entries)) return null;
  const interval = budget.every_bars === 1 ? "every bar" : "every " + budget.every_bars + " bars";
  return <section aria-label="Recurring order details">
    <p>Review a buy {interval}. Cycle budget {budget.installment_quote} quote units.
      Total cap {budget.cap_quote} quote units. The account cap can reduce it.</p>
    <p>Entry weights split each cycle in order. {plan.entries.map(e => percent(e.weight_bps)).join(" then ")}.
      Missed bars do not queue extra buys.</p>
    {plan.take_profits?.length ? <>
      <h4>Take-profit sales</h4>
      <ul>{plan.take_profits.map(target => <li key={target.gain_bps}>
        Sell {percent(target.weight_bps)} at a gain of {percent(target.gain_bps)} from the average buy price.
      </li>)}</ul>
      <p>One stop protects the remaining units.</p>
    </> : null}
    {plan.trailing_stop_bps != null && <p>Trailing stop {percent(plan.trailing_stop_bps)} below the highest observed mark.
      The stop can only rise.</p>}
  </section>;
}
