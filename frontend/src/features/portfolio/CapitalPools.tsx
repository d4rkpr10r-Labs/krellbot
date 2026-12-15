import { useEffect, useRef, useState } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { useDisclosureOpen } from "./AssetExposurePanel";
import "./CapitalPools.css";

type Mark = {
  state: "fresh" | "stale" | "unknown"; source: "closed_candle" | "held_bid";
  price: string | null; observed_ms: number | null; fresh_for_ms: number;
};
type Position = { valuation?: Mark; owner: string; market: string; quantity: string | null; side: string; status: string };
type Pool = {
  pool_id: string; currency: string; venue: string; status: string;
  available: string | null; open_cost: string | null; reserved: string | null;
  positions: Position[];
  collateral_before_mark?: string;
  valuation?: { state: string; open_value: string | null; net_after_fees: string | null };
};
// A home with forward paper accounts also reports them as a source.
type Exposure = { requested: number; sources: { spot: string; events: string; forward?: string }; pools: Pool[] };

function amount(value: string | null | undefined, unit: string, signed = false) {
  const decimal = signed ? /^-?\d+(\.\d+)?$/ : /^\d+(\.\d+)?$/;
  return typeof value === "string" && decimal.test(value) ? value + " " + unit : "Unknown";
}

function current(mark: Mark | undefined, age: number) {
  return mark?.state === "fresh" && Number.isSafeInteger(mark.fresh_for_ms) && age < mark.fresh_for_ms &&
    typeof mark.price === "string" && /^\d+(\.\d+)?$/.test(mark.price) &&
    typeof mark.observed_ms === "number" && Number.isSafeInteger(mark.observed_ms) && mark.observed_ms > 0;
}

function expired(mark: Mark | undefined, age: number) {
  return mark?.state === "stale" ||
    (mark?.state === "fresh" && Number.isSafeInteger(mark.fresh_for_ms) && age >= mark.fresh_for_ms);
}

function Observation({ mark, spot, forward, margin, maker, unit, age }: {
  mark?: Mark; spot: boolean; forward: boolean; margin: boolean; maker: boolean; unit: string; age: number;
}) {
  // Without a valuation the pool decides, so an event row never reads as a closed candle.
  const bid = mark?.source === "held_bid" || (mark?.source !== "closed_candle" && !spot);
  // A forward margin account's position is priced at the close of its last mark bar, not of a trade bar.
  const source = bid ? "Bid" : margin ? "Mark" : "Closed candle";
  if (current(mark, age)) {
    return <span>{source} · {amount(mark!.price, unit)} · {new Date(mark!.observed_ms!).toLocaleString()}</span>;
  }
  if (!expired(mark, age)) return <span>{source} unknown</span>;
  const from = Number.isSafeInteger(mark!.observed_ms) && mark!.observed_ms! > 0
    ? " · " + source.toLowerCase() + " from " + new Date(mark!.observed_ms!).toLocaleString() : "";
  // A forward paper account is priced only by the bars sent to it, and a maker account only by the books it steps on.
  const next = maker ? "a step reads a newer book" : bid ? "a new market check"
    : forward ? "the next bar is sent" : "the next bar closes";
  return <span>Stale observation{from} · refresh after {next}</span>;
}

const KINDS: Record<string, string> = { grid: "Grid", basket: "Basket", margin: "Margin", maker: "Maker" };

/**
 * A forward paper account's kind and a name a person can read: the plan's id, which every holding of the account carries,
 * and the start of its revision. The pool names no plan label, and a flat account holds nothing to name it by.
 * A maker account belongs to a market, not a revision: the start of the account id its answers carry names it.
 */
function account(pool: Pool) {
  const [source, kind, id] = pool.pool_id.split(":");
  if (source !== "forward" || !Object.hasOwn(KINDS, kind) || !/^[a-f0-9]{64}$/.test(id ?? "")) return null;
  const owner = pool.positions[0]?.owner;
  const name = kind === "maker" ? "account " + id.slice(0, 12)
    : (owner ? owner + " · " : "") + "revision " + id.slice(0, 12);
  return { kind, label: KINDS[kind] + " forward paper account · " + name };
}

function PoolRow({ pool, requested }: { pool: Pool; requested: number }) {
  const [, refresh] = useState(0);
  const age = Math.max(0, Date.now() - requested);
  const valid = pool.valuation?.state === "fresh" && pool.positions.every(row => current(row.valuation, age));
  useEffect(() => {
    // Expire quotes in an open panel even if no other command arrives. Timers can stop while the
    // computer sleeps, so the wall clock is read again each second and when the page returns.
    const future = pool.positions.flatMap(row => current(row.valuation, age) ? [row.valuation!.fresh_for_ms] : []);
    if (!future.length) return;
    const check = () => refresh(n => n + 1);
    const timer = window.setTimeout(check, Math.min(1000, Math.min(...future) - age));
    document.addEventListener("visibilitychange", check);
    window.addEventListener("focus", check);
    window.addEventListener("pageshow", check);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", check);
      window.removeEventListener("focus", check);
      window.removeEventListener("pageshow", check);
    };
  }, [pool, age]);

  const spot = pool.pool_id.startsWith("spot:");
  const forward = account(pool);
  const margin = forward?.kind === "margin";
  const grid = forward?.kind === "grid";
  const label = spot ? pool.venue + " wallet" : forward ? pool.venue + " · " + forward.label
    : pool.venue + " · " + pool.pool_id.split(":").slice(2).join(":");
  return <article className="kbot-pools__row" aria-label={label + " · " + pool.currency}>
    <h3>{label} · {pool.currency}</h3>
    <dl>
      <div><dt>Available</dt><dd>{amount(pool.available, pool.currency)}</dd></div>
      {!spot && <div><dt>{grid ? "Planned for bids" : "Reserved for orders"}</dt><dd>{amount(pool.reserved, pool.currency)}</dd></div>}
      <div><dt>{margin ? "Margin posted" : "Open cost"}</dt><dd>{amount(pool.open_cost, pool.currency)}</dd></div>
      {margin && pool.positions.length > 0 && <div><dt>Collateral after carrying charges</dt>
        <dd>{amount(pool.collateral_before_mark, pool.currency, true)}</dd></div>}
      <div><dt>{margin ? "Collateral at last mark" : "Observed open value"}</dt>
        <dd>{amount(valid ? pool.valuation!.open_value : null, pool.currency)}</dd></div>
      <div><dt>Paper result after fees</dt><dd>{valid && typeof pool.valuation!.net_after_fees === "string" &&
        /^-?\d+(\.\d+)?$/.test(pool.valuation!.net_after_fees) ? pool.valuation!.net_after_fees + " " + pool.currency : "Unknown"}</dd></div>
    </dl>
    {grid && <p>Planned bids include fees. A new check is required before any purchase.</p>}
    {pool.status === "mismatch" && <p>Wallet and ledger differ. Review this pool before relying on it.</p>}
    {pool.status === "unchecked" && <p>Some holdings could not be verified.</p>}
    {pool.status === "unresolved" && <p>Waiting for a confirmed outcome.</p>}
    {pool.positions.length > 0 && <ul>
      {pool.positions.map((p, index) => <li key={index}>
        {p.market} · {p.owner} · {amount(p.quantity, p.side)}<br />
        <Observation mark={p.valuation} spot={spot} forward={forward !== null} margin={margin}
          maker={forward?.kind === "maker"} unit={pool.currency} age={age} />
      </li>)}
    </ul>}
  </article>;
}

export function CapitalPools({ refreshKey, Controls }: {
  refreshKey: number;
  Controls?: React.ComponentType<{refreshKey: number; onChange: () => void}>;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const open = useDisclosureOpen(ref);
  const [report, setReport] = useState<Exposure | null>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!open) return;
    setReport(undefined);
    const controller = new AbortController();
    const requested = Date.now();
    let active = true;
    const deadline = window.setTimeout(() => controller.abort(), 10_000);
    void fetch("/api/v1/paper/exposure", {
      credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal,
    }).then(async response => {
      if (!response.ok) throw new Error("Request failed");
      const body = await response.json();
      if (body?.schema_version !== "1" || body.mode !== "paper" || !body.sources ||
          !Array.isArray(body.pools) || !body.pools.every((p: Pool) =>
            typeof p?.pool_id === "string" && typeof p.venue === "string" &&
            typeof p.currency === "string" && Array.isArray(p.positions) &&
            p.positions.every((row: Position) => typeof row?.owner === "string" &&
              typeof row.market === "string" && typeof row.side === "string"))) {
        throw new Error("Invalid exposure");
      }
      if (active) setReport({...body, requested});
    }).catch(() => { if (active) setReport(null); })
      .finally(() => window.clearTimeout(deadline));
    return () => { active = false; controller.abort(); window.clearTimeout(deadline); };
  }, [open, refreshKey, retry]);

  return <DisclosureSection title="Paper risk dashboard"
    badge="Advanced" badgeTone="advanced" data-testid="capital-pools"
    summary="Check exposure, loss limits, event families and spot entry protections.">
    <div ref={ref} className="kbot-pools">
      <h3>Paper exposure by capital pool</h3>
      <p>Each spot wallet shares cash across its runs. Each prediction run has its own allocation.
        Open cost excludes fees and reflects what was paid for remaining holdings. Currencies stay separate.</p>
      <p>Values use the latest observed closed candle or bid for the held outcome. The paper result includes
        sales and open gains or losses, less recorded fees. Actual sale prices and available size can differ.</p>
      <p>A forward paper account has its own cash and is valued only from the bars sent to it. A maker account is
        valued instead at the best bid of the last recorded book a step read. A margin account is
        worth its collateral at its last mark, before fees, and posts margin rather than paying for its position.</p>
      <button type="button" disabled={report === undefined} onClick={() => setRetry(n => n + 1)}>Refresh pools</button>
      {report === undefined ? <p role="status">Reading paper accounts…</p> : !report ?
        <p role="alert">Paper exposure unavailable.</p> : <>
          {report.sources.spot !== "available" && <p role="alert">Spot wallets unavailable.</p>}
          {report.sources.events !== "available" && <p role="alert">Event accounts unavailable.</p>}
          {(report.sources.forward ?? "available") !== "available" &&
            <p role="alert">Forward paper accounts unavailable.</p>}
          {!report.pools.length && report.sources.spot === "available" && report.sources.events === "available" &&
            (report.sources.forward ?? "available") === "available" && <p>No paper accounts found.</p>}
          {report.pools.map(pool => <PoolRow key={pool.pool_id + "/" + pool.currency} pool={pool} requested={report.requested} />)}
        </>}
      {open && Controls && <Controls refreshKey={refreshKey} onChange={()=>setRetry(n=>n+1)} />}
    </div>
  </DisclosureSection>;
}
