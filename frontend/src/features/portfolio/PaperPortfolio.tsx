import { useId, useState } from "react";
import { formatMoney, formatQuantity } from "../../components/format/decimalFormat";
import { formatMarket, formatVenueName } from "../../components/format/marketName";
import { formatStrategyName } from "../../components/format/strategyName";
import { PROVIDERS, type Provider } from "../markets/client";
import { useSnapshot } from "../markets/useSnapshot";
import "./PaperPortfolio.signal.css";

type Amounts = { quote: string; cost_basis: string | null; realized_pnl: string | null; fees: string | null };
type Position = Amounts & {
  kind: "event_contract" | "spot";
  venue: string;
  market: string;
  run_id: string;
  state: string;
  status: string;
  quantity: string;
  unit: string;
  confirmed: boolean;
};
type Portfolio = { mode: "paper"; positions: Position[]; incomplete: string[]; totals: Amounts[] };
type Props = {
  refreshKey: number;
  onOpenSpot: (href: string, venue: string, pair: string) => void;
  onOpenContract: (href: string) => void;
};

function readable(data: Portfolio) {
  const decimal = (n: unknown) => typeof n === "string" && /^-?\d+(?:\.\d+)?$/.test(n);
  const amounts = (row: Amounts) => typeof row?.quote === "string" && row.quote &&
    [row.cost_basis, row.fees, row.realized_pnl].every(n => n === null || decimal(n));
  return data?.mode === "paper" && Array.isArray(data.totals) && data.totals.every(amounts)
    && Array.isArray(data.incomplete) && data.incomplete.every(s => typeof s === "string")
    && Array.isArray(data.positions) && data.positions.every(p => amounts(p) && decimal(p.quantity)
      && [p.venue, p.market, p.run_id, p.state, p.status, p.unit].every(s => typeof s === "string" && s)
      && typeof p.confirmed === "boolean"
      && (p.kind === "spot" || (p.kind === "event_contract" && Object.hasOwn(PROVIDERS, p.venue))));
}

function Figures({ row }: { row: Amounts }) {
  return <dl className="market-facts portfolio-figures">
    {([["Open cost", row.cost_basis], ["Realized P&L", row.realized_pnl], ["Fees", row.fees]] as const)
      .map(([label, value]) => <div key={label}>
        <dt>{label}</dt>
        <dd title={value === null ? undefined : value + " " + row.quote}>
          {value === null ? "Unknown" : formatMoney(value, row.quote)}
        </dd>
      </div>)}
  </dl>;
}

function Holding({ row, onOpenContract, onOpenSpot }: { row: Position } & Pick<Props, "onOpenContract" | "onOpenSpot">) {
  const contract = row.kind === "event_contract";
  const name = contract ? PROVIDERS[row.venue as Provider] + " · " + row.market
    : formatMarket({ venue: row.venue, pair: row.market });
  const href = "/?" + new URLSearchParams(contract
    ? { view: "markets", provider: row.venue, market: row.market }
    : { view: "workstation", venue: row.venue, pair: row.market });
  const caution = !row.confirmed || row.status === "unresolved" || (row.status === "open" && row.state === "stopped");
  return <li>
    <div className="market-heading">
      <div>
        {contract || row.state !== "stopped" ? (
          <a href={href} onClick={event => {
            if (event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
              event.preventDefault();
              if (contract) onOpenContract(href);
              else onOpenSpot(href, row.venue, row.market);
            }
          }}>{name}</a>
        ) : <strong>{name}</strong>}
        <p className="market-note">{contract ? row.run_id : formatStrategyName(row.run_id)}</p>
      </div>
      <div>
        <strong title={row.quantity + " " + row.unit}>{formatQuantity(row.quantity, row.unit)}</strong>
        <p className={caution ? "market-caution" : "market-note"}>
          {row.status} · Run {row.state}{!row.confirmed && " · Excluded from totals"}
        </p>
      </div>
    </div>
    <Figures row={row} />
  </li>;
}

function Overview({ refreshKey, ...links }: Props) {
  const [revision, setRevision] = useState(0);
  const result = useSnapshot<Portfolio>("/api/v1/portfolio/positions", refreshKey + revision);
  const value = "value" in result && readable(result.value) ? result.value : null;
  const open = value?.positions.filter(p => p.status !== "settled" && p.status !== "closed") ?? [];
  const closed = value?.positions.filter(p => p.status === "settled" || p.status === "closed") ?? [];
  const positions = (rows: Position[]) => <ul className="portfolio-positions">
    {rows.map(p => <Holding key={JSON.stringify([p.kind, p.venue, p.market, p.run_id])} row={p} {...links} />)}
  </ul>;
  return <>
    <div className="market-heading">
      <p className="market-note">Simulated positions owned by strategies, including stopped runs.</p>
      <button type="button" disabled={result.loading} onClick={() => setRevision(n => n + 1)}>Refresh portfolio</button>
    </div>
    {result.loading ? <p role="status">Reading paper positions…</p> : !value ? (
      <p role="alert">Could not read the paper portfolio. Check the local session and refresh.</p>
    ) : <>
      {value.incomplete.length > 0 && <p role="status" className="market-caution">
        Incomplete records for {value.incomplete.map(v => v === "prediction_markets"
          ? "prediction markets" : formatVenueName(v)).join(", ")}. Totals include confirmed positions only.
      </p>}
      {value.totals.length > 0 && <>
        <h3>Exposure by currency</h3>
        {value.totals.map(row => <Figures key={row.quote} row={row} />)}
        <p className="market-note">Open cost is what you paid for holdings still in the account.
          Realized P&amp;L includes closed positions. Both exclude fees, which are shown separately.</p>
      </>}
      {open.length > 0 ? <><h3>Open and pending ({open.length})</h3>{positions(open)}</>
        : value.incomplete.length === 0 && <p>No open paper positions.</p>}
      {closed.length > 0 && <details>
        <summary>Closed and settled ({closed.length})</summary>{positions(closed)}
      </details>}
    </>}
  </>;
}

/** KRELL-SIGNAL-20261010. Reading local ledgers can be expensive. Keep closed views idle. */
export function PaperPortfolio(props: Props) {
  const id = useId();
  const [open, setOpen] = useState(false);
  return <section className="market-panel market-paper paper-portfolio" aria-label="Paper portfolio">
    <div className="market-heading">
      <h2><button type="button" aria-expanded={open} aria-controls={id}
        onClick={() => setOpen(!open)}>Paper portfolio</button></h2>
      <span className="market-note">Crypto and prediction markets</span>
    </div>
    <div id={id} className="market-paper-body" hidden={!open}>
      {open && <Overview {...props} onOpenSpot={(href, venue, pair) => {
        setOpen(false);
        props.onOpenSpot(href, venue, pair);
      }} />}
    </div>
  </section>;
}
