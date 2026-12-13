type Weight = {
  symbol: string;
  quantity: string;
  weight_pct: string | null;
  target_pct: string;
  stop: string | null;
};
export type Basket = {
  weights: Weight[];
  decisions: { bar: number; reason: string; max_drift_pct: string | null }[];
  within_tolerance: boolean;
  equity: string;
  cash: string;
  quote: string;
};

function percent(value: string | null) {
  if (value === null || !Number.isFinite(Number(value))) return "unknown";
  return Number(value).toLocaleString(undefined, { maximumFractionDigits: 5 }) + "%";
}

export function BasketSummary({ result }: { result: Basket }) {
  const decision = result.decisions.at(-1);
  return <>
    <h4>Shared wallet</h4>
    <p>Remaining cash {result.cash} {result.quote} · Equity {result.equity} {result.quote}</p>
    <p>{result.weights.some(row => row.weight_pct === null) ? "Allocation unknown"
      : result.within_tolerance ? "Inside the drift band" : "Outside the drift band"}</p>
    {decision && <p>Bar {decision.bar} · {decision.reason.replaceAll("_", " ")} · Maximum drift {percent(decision.max_drift_pct)}</p>}
    <h4>Closing allocation</h4>
    <ul>{result.weights.map(row => <li key={row.symbol}>
      <strong>{row.symbol} · {percent(row.weight_pct)} · Target {percent(row.target_pct)}</strong>
      <p>Quantity {row.quantity}{row.stop && " · Stop " + row.stop}</p>
    </li>)}</ul>
    <p>Available size unknown. Replay downloads include exact weights and earlier decisions.</p>
  </>;
}
