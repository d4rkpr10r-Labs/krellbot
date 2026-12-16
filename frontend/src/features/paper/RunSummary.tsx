import { useEffect, useState } from "react";
import { formatMarket } from "../../components/format/marketName";
import { PROVIDERS, type Provider } from "../markets/client";
import type { PredictionPack } from "../markets/PredictionPack";
import { conditionSentence, explainPack } from "../strategies/explainPack";
import type { OwnedRevisionBytes } from "../strategies/libraryClient";
import { paperCoverage } from "./marketAvailability";
import { forwardSummary } from "./ForwardSummary";
import { protectionText, scheduledSummary } from "./scheduledSummary";
import "./RunSummary.css";

type Market = { venue: string; pair: string };
type Summary = { market: string; trigger: string; size: string; loss: string; blocks: string; scheduled?: boolean };
const unavailable: Summary = {
  market: "Unknown", trigger: "Unknown", size: "Unknown", loss: "Unknown",
  blocks: "The rules could not be verified. Check this saved revision and its market before starting.",
};

function SummaryRows({ summary }: { summary: Summary }) {
  return <section className="kbot-run-summary" aria-label="Before this paper run" data-testid="paper-run-summary">
    <h4>Before this paper run</h4>
    <dl>
      <div><dt>Market</dt><dd>{summary.market}</dd></div>
      <div><dt>Trigger</dt><dd>{summary.trigger}</dd></div>
      <div><dt>Order size</dt><dd>{summary.size}</dd></div>
      <div><dt>Maximum loss</dt><dd>{summary.loss}</dd></div>
      <div><dt>What can block a trade</dt><dd>{summary.blocks}</dd></div>
    </dl>
    {summary.scheduled && (
      <details>
        <summary>What changes if I keep an open position?</summary>
        <p>The new interval uses the original schedule start. The first fill still starts the exit clock.
          The average buy price and completed sales carry over when the records agree.
          After a partial sale, you cannot add to that position until it is closed.
          Any waiting bid is cancelled.</p>
        <p>Missing or conflicting records can block buys and any timed or profit exit that needs them.
          Review the recorded fills and protection before continuing.</p>
      </details>
    )}
  </section>;
}

/** Read only declared rules. Titles and catalogue IDs cannot supply missing values. */
export function spotSummary(bytes: string, market?: Market): Summary {
  const rules = explainPack(bytes, null);
  if (!rules.parsed) return unavailable;
  const pack = JSON.parse(bytes);
  if (pack.schema_version !== 1 && pack.schema_version !== 1.1) return unavailable;
  const markets = rules.markets.filter(m => m.supported &&
    (!market || (m.venue === market.venue && m.pair === market.pair)));
  if (market && !markets.length) return { ...unavailable, blocks: "The revision does not name this market." };
  const labels = markets.map(m => formatMarket(m)).join(", ");
  const definitions = new Map(rules.indicators.filter(i => i.supported).map(i => [
    i.name, i.text.slice(i.name.length + 5).replace(/^sma /, "average ").replace(/^stdev /, "standard deviation "),
  ]));
  const words = (rule: typeof rules.entry) => conditionSentence(rule).replace(
    /the indicator "([^"]+)"/g, (_, name) => "the " + (definitions.get(name) ?? "unknown indicator"),
  );
  const coverage = markets.map(m => paperCoverage(m.venue, m.pair, pack.timeframe));
  const source = !markets.length || coverage.includes(null) ? "Scheduled coverage is unknown. "
    : coverage.some(m => m?.file_only) ? "File-only markets need an offline replay. " : "";
  const stop = rules.stop.supported
    ? rules.stop.text.replace(/^a/, "A").replace("entry price", "signal bar’s close")
    : "An unknown stop";
  if (pack.schema_version === 1.1) {
    if (rules.hasUnknowns || !labels || "venue_registry_version" in pack) return unavailable;
    const marketLabel = labels + " · " + rules.timeframe.text;
    if (pack.execution?.budget_schedule !== undefined) {
      return scheduledSummary(pack.execution, marketLabel, words(rules.entry), words(rules.exit),
        rules.allocation.text, stop, source, pack.risk?.protections) ?? unavailable;
    }
    return forwardSummary(pack, marketLabel, words(rules.entry), words(rules.exit)) ?? unavailable;
  }
  return {
    market: labels && rules.timeframe.supported ? labels + " · " + rules.timeframe.text : "Unknown",
    trigger: rules.hasUnknowns ? "Unknown" : "Buy when " + words(rules.entry) + " Sell when " + words(rules.exit),
    size: rules.allocation.supported ? rules.allocation.text.replace(/^at/, "At") + "." : "Unknown",
    loss: "The whole paper balance can be lost across trades. " + stop +
      " cannot guarantee an exit price or limit the loss to a fixed amount.",
    blocks: source + "Too few closed bars, a paused run, a loss limit or insufficient cash can prevent a buy." +
      protectionText(pack.risk?.protections),
  };
}

export function SpotSummary({ bytes, market }: { bytes?: string; market?: Market }) {
  return <SummaryRows summary={bytes ? spotSummary(bytes, market) : unavailable} />;
}

type ReadRevision = (id: string) => Promise<OwnedRevisionBytes>;

/** Resume from the saved bytes even after the starter catalogue changes. */
export function SavedRunSummary({ read, revisionId, market, validated }: {
  read?: ReadRevision;
  revisionId: string;
  market?: Market;
  validated?: OwnedRevisionBytes;
}) {
  const [loaded, setLoaded] = useState<OwnedRevisionBytes>();
  const local = validated?.revision_id === revisionId ? validated : undefined;
  useEffect(() => {
    if (!read || !revisionId || local) return;
    let current = true;
    setLoaded(undefined);
    read(revisionId).then(value => {
      if (current && value.revision_id === revisionId) setLoaded(value);
    }, () => { /* The unreadable revision stays explicitly unknown. */ });
    return () => { current = false; };
  }, [read, revisionId, local]);
  const revision = local ?? loaded;
  const ready = revision?.revision_id === revisionId &&
    (revision.state === "validated" || revision.state === "deployed");
  return <SpotSummary bytes={ready ? revision.bytes : undefined} market={market} />;
}

type Risk = Omit<PredictionPack["risk"], "max_open_markets">;

// At most 10^12 millionths. Keep the original decimal text for the winning cap.
function amount(raw: string, min: number, max: number): string {
  return /^\d{1,7}(\.\d{1,6})?$/.test(raw) && Number(raw) >= min && Number(raw) <= max ? raw : "unknown";
}

export function EventSummary({ provider, market, probability, edge, risk, canArm }: {
  provider: Provider; market: string; probability: string; edge: string; risk: Risk; canArm: boolean;
}) {
  const caps = [risk.max_loss, risk.per_run_capital, risk.per_market_capital]
    .map(cap => amount(cap, 0.000001, 1000000));
  const loss = caps.includes("unknown") ? "unknown" : caps.reduce((a, b) => Number(a) < Number(b) ? a : b);
  const quantity = /^\d+(?:\.\d{1,2}0*)?$/.test(risk.per_order_contracts)
    ? amount(risk.per_order_contracts, 0.01, 1000000) : "unknown";
  return <SummaryRows summary={{
    market: PROVIDERS[provider] + " · " + market,
    trigger: "With a YES probability of " + amount(probability, 0, 1) +
      ", choose YES or NO with the best positive edge after fees, at least " + amount(edge, 0, 0.999999) + " per contract.",
    size: quantity === "unknown" ? "Unknown" : "Up to " + quantity + " contracts per order, subject to cash and depth.",
    loss: loss === "unknown" ? "Unknown" : loss + " in paper funds, the smallest market, run and loss cap.",
    blocks: (canArm ? "" : "Refresh the contract to check eligibility. ") +
      "No fill without a newer book. Expired forecasts, stale quotes, unknown fees or too little edge can prevent a buy.",
  }} />;
}
