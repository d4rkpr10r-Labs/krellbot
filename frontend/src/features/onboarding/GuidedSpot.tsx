import { useState } from "react";
import { formatMoney, formatPrice } from "../../components/format/decimalFormat";
import { SpotSummary } from "../paper/RunSummary";
import example from "./ethStopExample.json";
import "./GuidedSpot.signal.css";

const { scenarios, bars } = example;
type Trial = typeof scenarios[number]["fixed" | "ratchet"];

function Outcome({ run, title }: { run: Trial; title: string }) {
  const { first_stop: stop, selected } = run;
  return <section>
    <h4>{title}</h4>
    <p>{run.stop_model.assumptions}</p>
    <p>Stop before bar 11 · {formatPrice(selected.stop_before, "USD")}</p>
    <p>{selected.position_after === "long"
      ? "The low stayed above the stop. The close signaled a sale for the next open."
      : "The bar opened below the stop. The simulation sold at the open with slippage."}</p>
    <strong>First stop sale · bar {stop.index + 1} at {formatPrice(stop.price, "USD")}</strong>
    <p>Balance at the last close · {formatMoney(run.final_equity, "USD")}</p>
  </section>;
}

export function GuidedSpot() {
  const [width, setWidth] = useState(2);
  const { pack, fixed, ratchet } = scenarios.find(s => s.pack.risk.stop.mult === width)!;
  const bar = bars[fixed.selected.index];
  return <section id="guided-spot-example" aria-label="ETH stop example" className="kbot-guided-spot">
    <h3>What happens when ETH opens below a stop?</h3>
    <p>Offline example · Coinbase ETH-USD · {bars.length} synthetic hourly bars.
      These saved simulations cannot change your paper account or place orders.</p>
    <p>The breakout strategy buys after a rise on high volume. On bar 11 the price drops from
      {" "}{formatPrice(bars[9].close)} to an opening price of {formatPrice(bar.open)} USD.
      The low is {formatPrice(bar.low)} USD. Would a higher stop have sold sooner?</p>
    <p>Try a wider stop. Distance is measured in multiples of average true range (ATR), a measure of recent price movement.
      A wider stop can ride out a dip, but it can also allow a larger loss.</p>
    <div className="kbot-guided-spot__controls">
      <label>Stop distance
        <select value={width} onChange={event => setWidth(Number(event.target.value))}>
          {scenarios.map(({ pack }) => {
            const mult = pack.risk.stop.mult;
            return <option key={mult} value={mult}>{mult} × ATR{mult === 2 ? " (original)" : ""}</option>;
          })}
        </select>
      </label>
      <button type="button" onClick={() => setWidth(2)} disabled={width === 2}>Reset stop distance</button>
    </div>
    <p role="status">{width} × ATR · {ratchet.selected.position_after === "flat"
      ? "Only the ratcheted stop sold on bar 11."
      : "Both rules kept holding on bar 11. Both stops sold on bar 12."}</p>
    <div className="kbot-guided-spot__outcomes">
      <Outcome run={fixed} title="Static stop · v1" />
      <Outcome run={ratchet} title="Ratcheted stop · v1" />
    </div>
    <p>Stops can fill below their trigger. A candle cannot tell us how much ETH was available.
      Each replay starts with {formatMoney(fixed.starting_cash, "USD")}, charges a {fixed.fee_bps / 100}%
      fee and assumes {fixed.slippage_bps / 100}% slippage per fill.</p>
    <details>
      <summary>Rules and evidence for this distance</summary>
      <SpotSummary bytes={JSON.stringify(pack)} />
      <p>{fixed.fill_model.assumptions}</p>
      <p>Engine {fixed.engine_version} · Pack SHA-256 <code>{fixed.pack_sha256}</code></p>
      <p>Candles SHA-256 <code>{fixed.data_manifest_sha256}</code></p>
      {[fixed, ratchet].map(run => <p key={run.stop_model.id}>
        {run.stop_model.id} · Scenario SHA-256 <code>{run.scenario_sha256}</code>
        {" "}· Ordered decisions SHA-256 <code>{run.ordered_decision_sha256}</code>
        {" "}· Ledger SHA-256 <code>{run.cash_sha256}</code>
      </p>)}
    </details>
  </section>;
}
