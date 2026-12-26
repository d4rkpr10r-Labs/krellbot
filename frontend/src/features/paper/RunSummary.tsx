import { useEffect, useState } from "react";
import { formatMarket } from "../../components/format/marketName";
import { PROVIDERS, type Provider } from "../markets/client";
import type { PredictionPack } from "../markets/PredictionPack";
import { conditionSentence, explainPack } from "../strategies/explainPack";
import type { OwnedRevisionBytes } from "../strategies/libraryClient";
import { NUMBER_TOO_LARGE_IN_REVISION, REPEATED_FIELD_IN_REVISION } from "../strategies/packJson";
import { paperCoverage } from "./marketAvailability";
import { forwardSummary } from "./forwardSummary";
import { scheduledSummary } from "./scheduledSummary";
import "./RunSummary.css";

type Market = { venue: string; pair: string };
type Summary = { market: string; trigger: string; size: string; loss: string; blocks: string };
const unavailable: Summary = {
  market: "Unknown", trigger: "Unknown", size: "Unknown", loss: "Unknown",
  blocks: "The rules could not be verified. Check this saved revision and its market before starting.",
};
// Start reads the saved revision as the engine does, where JSON's last value wins (ADR 0720), so say so (ADR 1117).
const unstated = {
  "repeated field": { ...unavailable, blocks: `${REPEATED_FIELD_IN_REVISION} A paper run started from it uses the last value.` },
  "number too large": {
    ...unavailable,
    blocks: `${NUMBER_TOO_LARGE_IN_REVISION} A paper run started from it reads that number as infinity.`,
  },
} as const;

// A callout inside a host panel. Not a `kbot-` section, which the shell paints
// as a nested panel (shell.css). "Most you can lose" leaves a pack's own
// "Maximum loss" fact, its max_loss field, the only term of that name.
function SummaryRows({ summary }: { summary: Summary }) {
  return <div className="kbot-run-summary" role="region" aria-label="Before this paper run" data-testid="paper-run-summary">
    <h4>Before this paper run</h4>
    <dl>
      <div><dt>Market</dt><dd>{summary.market}</dd></div>
      <div><dt>Trigger</dt><dd>{summary.trigger}</dd></div>
      <div><dt>Order size</dt><dd>{summary.size}</dd></div>
      <div><dt>Most you can lose</dt><dd>{summary.loss}</dd></div>
      <div><dt>What can block a trade</dt><dd>{summary.blocks}</dd></div>
    </dl>
  </div>;
}

/**
 * Read only declared rules. Titles and catalogue IDs cannot supply missing values.
 * `balance` is the paper balance typed for this start; a scheduled plan's cap reads it.
 */
export function spotSummary(bytes: string, market?: Market, balance?: string): Summary {
  const rules = explainPack(bytes, null);
  if (!rules.parsed) return rules.unstated ? unstated[rules.unstated] : unavailable;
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
  if (pack.schema_version === 1.1) {
    if (rules.hasUnknowns || !labels || "venue_registry_version" in pack) return unavailable;
    return scheduledSummary(pack.execution, pack.risk.protections, {
      market: labels + " · " + rules.timeframe.text,
      entryRule: words(rules.entry),
      exitRule: words(rules.exit),
      stop: rules.stop.text,
      source,
      pct: pack.risk.max_account_pct,
      balance,
    }) ?? forwardSummary(pack, {
      // A basket trades every market it names together; a grid trades the one chosen at its start.
      markets: rules.markets,
      chosen: market,
      timeframe: rules.timeframe.text,
      entryRule: words(rules.entry),
      exitRule: words(rules.exit),
    }) ?? unavailable;
  }
  const stop = rules.stop.supported
    ? rules.stop.text.replace(/^a/, "A").replace("entry price", "signal bar’s close")
    : "An unknown stop";
  return {
    market: labels && rules.timeframe.supported ? labels + " · " + rules.timeframe.text : "Unknown",
    trigger: rules.hasUnknowns ? "Unknown" : "Buy when " + words(rules.entry) + " Sell when " + words(rules.exit),
    size: rules.allocation.supported ? rules.allocation.text.replace(/^at/, "At") + "." : "Unknown",
    loss: "The whole paper balance can be lost across trades. " + stop +
      " cannot guarantee an exit price or limit the loss to a fixed amount.",
    blocks: source + "Too few closed bars, a paused run, a loss limit or insufficient cash can prevent a buy.",
  };
}

export function SpotSummary({ bytes, market, balance }: { bytes?: string; market?: Market; balance?: string }) {
  return <SummaryRows summary={bytes ? spotSummary(bytes, market, balance) : unavailable} />;
}

type ReadRevision = (id: string) => Promise<OwnedRevisionBytes>;

/** Resume from the saved bytes even after the starter catalogue changes. */
export function SavedRunSummary({ read, revisionId, market, validated, balance }: {
  read?: ReadRevision;
  revisionId: string;
  market?: Market;
  validated?: OwnedRevisionBytes;
  balance?: string;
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
  return <SpotSummary bytes={ready ? revision.bytes : undefined} market={market} balance={balance} />;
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
