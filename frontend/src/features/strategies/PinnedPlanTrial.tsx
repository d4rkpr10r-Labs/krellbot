import { useState } from "react";
import runs from "./paperPlanRuns.json";

type Plan = keyof typeof runs;

function assumptions(plan: Plan) {
  if (plan === "grid" || plan === "depth") return {
    market: "Kraken SUI/USD", asset: "SUI", currency: "USD",
    inputs: "400 USD, seven bars and zero fees. " + (plan === "depth"
      ? "Only one book has available asks. Both bids share those five units."
      : "Crossings assume sufficient size, which candles cannot prove."),
  };
  if (plan === "basket") return {
    market: "Kraken BTC/USD and ETH/USD", asset: "BTC", currency: "USD",
    inputs: "1,000 USD and five bars per asset. Fees are 0.4%. BTC doubles on the last bar. ETH stays at 30% of the target.",
  };
  if (plan === "short" || plan === "perpetualLong" || plan === "perpetualShort") return {
    market: "Binance BTC/USDT", asset: "BTC", currency: "USDT",
    inputs: "1,000 USDT and five flat bars. Zero trading fees. " +
      (plan === "short" ? "Borrowing costs" : "Funding at") + " 0.1% per hour affect isolated margin.",
  };
  return {
    market: "Kraken SUI/USD", asset: "SUI", currency: "USD",
    inputs: "1,000 USD, 0.4% fee and 0.05% slippage before rounding. The fixture minimum is 0.01 SUI and 1 USD. " +
      (plan === "recurring" ? "Four checks at 1 USD." : plan === "scaled"
        ? "Four checks at 10, 10, 10.60 and 11.30 USD." : "Seven checks at 9 USD."),
  };
}

/** Only bundled examples. An edited revision never supplies a key or inherits the receipt. */
export function PinnedPlanTrial({ plan }: {plan: Plan}) {
  const [version, setVersion] = useState(0);
  const trial = runs[plan][version];
  const {market, inputs, asset, currency} = assumptions(plan);
  return <details data-testid="paper-plan-trial" className="kbot-strategy-editor__hint">
    <summary>Compare two pinned runs</summary>
    <p>Synthetic hourly data · {market} · {inputs}</p>
    <p>A smaller first order reduces both possible gains and losses on that order.
      This comparison leaves your editor and paper account unchanged.</p>
    <label className="kbot-strategy-editor__field">Example size
      <select className="kbot-strategy-editor__input" value={version}
        onChange={e => setVersion(Number(e.currentTarget.value))}>
        {runs[plan].map((row, i) => <option key={i} value={i}>{row.choice}</option>)}
      </select>
    </label>
    <p role="status">{version ? "Smaller" : "Original"} · First {trial.side} of {trial.quantity} {asset} at
      {" "}{trial.price} {currency}. Fee {trial.fee} {currency}. Total fills {trial.count}.
      {" "}Cash at the end {trial.cash} {currency}, excluding open positions and collateral.</p>
    <p>These saved simulations cannot predict returns. Use as new draft copies the original settings.</p>
    <details>
      <summary>Trial evidence</summary>
      {Object.entries(trial.hashes).map(([name, value]) =>
        <p key={name}>{name} SHA-256 <code>{value}</code></p>)}
    </details>
  </details>;
}
