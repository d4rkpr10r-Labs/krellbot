import { useState } from "react";

type Carry = { bar: number; mark: string; rate: string; cash_change: string };
type Decision = { bar: number; frozen: boolean; liquidation_price: string | null; maintenance: string };
export type Margin = {
  venue: string; pair: string; quote: string;
  side: "short" | "long"; leverage: number;
  product: "linear_perpetual" | "spot_margin_short";
  cash: string; equity: string; margin: string; carrying_cash: string;
  liquidated: boolean; uncovered: string; signed_quantity: string;
  funding: Carry[]; decisions: Decision[];
};

function amount(value: unknown) {
  return typeof value === "string" && /^-?[0-9]+(?:\.[0-9]+)?$/.test(value) && Number.isFinite(Number(value));
}

export function isMargin(data: { model: { id: string; size: string } } & Partial<Margin>) {
  return data.model?.id === "isolated_mark" && data.model.size === "unknown" &&
    typeof data.venue === "string" && typeof data.pair === "string" && typeof data.quote === "string" &&
    (data.product === "linear_perpetual" || (data.product === "spot_margin_short" && data.side === "short")) &&
    (data.side === "short" || data.side === "long") &&
    Number.isInteger(data.leverage) && Number(data.leverage) >= 1 && Number(data.leverage) <= 100 &&
    typeof data.liquidated === "boolean" &&
    [data.signed_quantity, data.margin, data.carrying_cash, data.uncovered, data.equity, data.cash].every(amount) &&
    Array.isArray(data.funding) && data.funding.every(row => Number.isInteger(row?.bar) &&
      [row.mark, row.rate, row.cash_change].every(amount)) &&
    Array.isArray(data.decisions) && data.decisions.length > 0 &&
    data.decisions.every(row => Number.isInteger(row?.bar) && typeof row.frozen === "boolean" &&
      (row.liquidation_price === null || amount(row.liquidation_price)) && amount(row.maintenance));
}

export function MarginSummary({ result }: { result: Margin }) {
  const [count, setCount] = useState(10);
  const end = result.decisions.at(-1)!;
  const open = Number(result.signed_quantity) !== 0;
  const product = result.product === "linear_perpetual" ? "Linear perpetual" : "Spot margin";
  const currency = result.quote;
  return <>
    <h4>{product} · {result.venue} · {result.pair} · {result.side} · {result.leverage}×</h4>
    <p><strong>{result.liquidated ? "Liquidated" : open ? "Open" : "Flat"}</strong> · Signed quantity {result.signed_quantity}</p>
    <p>Free cash {result.cash} {currency} · Equity {result.equity} {currency}</p>
    <p>Isolated collateral {result.margin} {currency} · Maintenance {end.maintenance} {currency}</p>
    {open && <p>{end.liquidation_price ? "Liquidation mark " + end.liquidation_price : "No positive liquidation mark"}</p>}
    {end.frozen && <p>Entries frozen at the last recorded bar.</p>}
    {Number(result.uncovered) > 0 && <p>Uncovered deficit {result.uncovered} {currency}. Other funds remained isolated.</p>}
    <h4>{result.product === "linear_perpetual" ? "Funding" : "Borrow charges"}</h4>
    <p>Net carry {result.carrying_cash} {currency} · {result.funding.length} events</p>
    <ol>{result.funding.slice(0, count).map(row => {
      const change = Number(row.cash_change);
      return <li key={row.bar}>
        Bar {row.bar} · Rate {row.rate} · Mark {row.mark} · {change < 0 ? "Debit" : change > 0 ? "Credit" : "No change"} {row.cash_change.replace(/^-/, "")} {currency}
      </li>;
    })}</ol>
    {count < result.funding.length && <button type="button" className="kbot-strategy-editor__action"
      onClick={() => setCount(n => n + 10)}>Show more events</button>}
  </>;
}
