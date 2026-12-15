import { useEffect, useRef, useState } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { useDisclosureOpen } from "./AssetExposurePanel";
import "./CapitalPools.css";

type Mark = {
  state: "fresh" | "stale" | "unknown"; source: "closed_candle" | "held_bid" | "submitted_close" | "submitted_mark" | "spot_bid";
  price: string | null; observed_ms: number | null; fresh_for_ms: number;
};
type Position = { valuation?: Mark; owner: string; market: string; quantity: string | null; side: string; status: string };
type Pool = {
  pool_id: string; currency: string; venue: string; status: string;
  available: string | null; open_cost: string | null; reserved: string | null;
  positions: Position[];
  valuation?: { state: string; open_value: string | null; net_after_fees: string | null };
};
type Exposure = { requested: number; sources: { spot: string; events: string }; pools: Pool[] };

function amount(value: string | null, unit: string, signed = false) {
  const pattern = signed ? /^-?\d+(\.\d+)?$/ : /^\d+(\.\d+)?$/;
  return typeof value === "string" && pattern.test(value) ? value + " " + unit : "Unknown";
}

function current(mark: Mark | undefined, age: number) {
  return mark?.state === "fresh" && Number.isSafeInteger(mark.fresh_for_ms) && age < mark.fresh_for_ms &&
    typeof mark.price === "string" && /^\d+(\.\d+)?$/.test(mark.price) &&
    typeof mark.observed_ms === "number" && Number.isSafeInteger(mark.observed_ms) && mark.observed_ms > 0;
}

function Observation({ mark, unit, age }: { mark?: Mark; unit: string; age: number }) {
  const source = mark?.source === "spot_bid" ? "Recorded spot bid" : mark?.source === "held_bid" ? "Bid" : mark?.source === "submitted_close" ? "Submitted close"
    : mark?.source === "submitted_mark" ? "Submitted mark" : "Closed candle";
  if (!current(mark, age)) {
    return <span>{mark?.state === "stale" || mark?.state === "fresh"
      ? "Stale observation · refresh after a new market check" : source + " unknown"}</span>;
  }
  return <span>{source} · {amount(mark!.price, unit)} · {new Date(mark!.observed_ms!).toLocaleString()}</span>;
}

function PoolRow({ pool, requested }: { pool: Pool; requested: number }) {
  const [, refresh] = useState(0);
  const age = Math.max(0, Date.now() - requested);
  const valid = pool.valuation?.state === "fresh" && pool.positions.every(row => current(row.valuation, age));
  useEffect(() => {
    // Expire quotes in an open panel even if no other command arrives.
    const future = pool.positions.flatMap(row => current(row.valuation, age) ? [row.valuation!.fresh_for_ms] : []);
    if (!future.length) return;
    const check = () => refresh(n => n + 1);
    const timer = window.setTimeout(check, Math.min(...future) - age);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [pool, age]);

  const spot = pool.pool_id.startsWith("spot:");
  const forward = pool.pool_id.startsWith("forward:");
  const grid = pool.pool_id.startsWith("forward:grid:");
  const margin = pool.pool_id.startsWith("forward:margin:");
  const label = forward ? pool.venue + " · " + pool.pool_id.split(":")[1] + " · " + pool.pool_id.split(":")[2]?.slice(0,12)
    : spot ? pool.venue + " wallet" : pool.venue + " · " + pool.pool_id.split(":").slice(2).join(":");
  return <article className="kbot-pools__row" aria-label={label + " · " + pool.currency}>
    <h3>{label} · {pool.currency}</h3>
    <dl>
      <div><dt>Available</dt><dd>{amount(pool.available, pool.currency)}</dd></div>
      {!spot && <div><dt>{grid ? "Planned for bids" : "Reserved for orders"}</dt><dd>{amount(pool.reserved, pool.currency)}</dd></div>}
      <div><dt>{margin ? "Isolated collateral" : "Open cost"}</dt><dd>{amount(pool.open_cost, pool.currency, margin)}</dd></div>
      <div><dt>Observed open value</dt><dd>{amount(valid ? pool.valuation!.open_value : null, pool.currency)}</dd></div>
      <div><dt>Paper result after fees</dt><dd>{valid && typeof pool.valuation!.net_after_fees === "string" &&
        /^-?\d+(\.\d+)?$/.test(pool.valuation!.net_after_fees) ? pool.valuation!.net_after_fees + " " + pool.currency : "Unknown"}</dd></div>
    </dl>
    {pool.pool_id.startsWith("forward:maker:") ? <p>Forward quotes · Record and check the newest book in Run.
      Gains in this account cannot offset another account’s loss.</p> :
      forward && <p>Forward paper · Submit the next observation in Strategies. Gains in this account cannot offset another account’s loss.</p>}
    {grid && <p>Planned bids include the fee. Each purchase still needs a new check.</p>}
    {margin && <p>Collateral reflects carrying charges before open price changes. It can be negative while the marked position still covers maintenance.</p>}
    {pool.status === "mismatch" && <p>Wallet and ledger differ. Review this pool before relying on it.</p>}
    {pool.status === "unchecked" && <p>Some holdings could not be verified.</p>}
    {pool.status === "unresolved" && <p>Waiting for a confirmed outcome.</p>}
    {pool.positions.length > 0 && <ul>
      {pool.positions.map((p, index) => <li key={index}>
        {p.market} · {p.owner} · {amount(p.quantity, p.side)}<br />
        <Observation mark={p.valuation} unit={pool.currency} age={age} />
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
      <button type="button" disabled={report === undefined} onClick={() => setRetry(n => n + 1)}>Refresh pools</button>
      {report === undefined ? <p role="status">Reading paper accounts…</p> : !report ?
        <p role="alert">Paper exposure unavailable.</p> : <>
          {report.sources.spot !== "available" && <p role="alert">Spot wallets unavailable.</p>}
          {report.sources.events !== "available" && <p role="alert">Event accounts unavailable.</p>}
          {!report.pools.length && report.sources.spot === "available" && report.sources.events === "available" &&
            <p>No paper accounts found.</p>}
          {report.pools.map(pool => <PoolRow key={pool.pool_id + "/" + pool.currency} pool={pool} requested={report.requested} />)}
        </>}
      {open && Controls && <Controls refreshKey={refreshKey} onChange={()=>setRetry(n=>n+1)} />}
    </div>
  </DisclosureSection>;
}
