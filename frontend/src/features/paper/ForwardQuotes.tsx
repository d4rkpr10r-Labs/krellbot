import { useState } from "react";
import { getCsrf } from "../../session";
import "./MakerReplay.signal.css";

type Market = { venue: string; pair: string };
const labels = {
  cash: "Quote cash", quantity: "Quote size", max_inventory: "Maximum holding",
  lifetime: "Checks before expiry", reprice_bps: "Reprice movement (bps)",
};
type Settings = Record<keyof typeof labels, string>;
type Row = {
  market: Market; receipt: string; status: "active" | "closing" | "closed";
  committed_ms?: number; frozen?: boolean;
  sequence: number; observed_ms: number; fee_bps: number; bid: string;
  settings: Omit<Settings, "lifetime" | "reprice_bps"> & { lifetime: number; reprice_bps: number };
  cash: string; inventory: string; reserved_cash: string; reserved_units: string;
  orders: { number: number; side: string; left: string; price: string }[];
  events: { order: number; side: string; status: string; reason: string }[];
  fills: { side: string; quantity: string; price: string; fee: string }[];
};

const button = "kbot-paper-runs__action";
const money = (v: unknown) => typeof v === "string" && /^\d+(\.\d+)?$/.test(v);
const side = (s: string) => s === "buy" || s === "sell";
const integer = (v: number) => Number.isSafeInteger(v) && v >= 0;

function verified(row: Row, venue: string, pair: string) {
  return row?.market?.venue === venue && row.market.pair === pair &&
    typeof row.receipt === "string" && /^[0-9a-f]{64}$/.test(row.receipt) &&
    ["active", "closing", "closed"].includes(row.status) &&
    integer(row.observed_ms) && row.observed_ms > 0 && row.observed_ms <= 8.64e15 &&
    integer(row.sequence) && integer(row.fee_bps) && row.fee_bps <= 10000 &&
    integer(row.settings?.lifetime) && integer(row.settings?.reprice_bps) &&
    [row.cash, row.inventory, row.reserved_cash, row.reserved_units, row.bid, row.settings.quantity,
      row.settings.cash, row.settings.max_inventory].every(money) &&
    Array.isArray(row.orders) && row.orders.every(o =>
      side(o?.side) && integer(o.number) && money(o.left) && money(o.price)) &&
    Array.isArray(row.events) && row.events.every(e => side(e?.side) && integer(e.order) &&
      ["cancelled", "open", "partial", "filled"].includes(e.status) &&
      ["gap", "join", "cross", "expired", "reprice", "frozen", "manual_exit"].includes(e.reason)) &&
    Array.isArray(row.fills) && row.fills.every(f => side(f?.side) && [f.quantity, f.price, f.fee].every(money));
}

export function ForwardQuotes({venue, pair}: Market) {
  const [input, setInput] = useState<Settings>({
    cash: "1000", quantity: "1", max_inventory: "2", lifetime: "3", reprice_bps: "40",
  });
  const [row, setRow] = useState<Row | null>(null);
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function command(action: "start" | "read" | "advance" | "close") {
    if (busy || (action === "close" && confirmation !== "CLOSE")) return;
    setConfirmation("");
    setError("");
    if (action === "start" && ![input.lifetime, input.reprice_bps].every(v => /^\d+$/.test(v))) {
      setError("Use whole numbers for the expiry and price movement.");
      return;
    }
    const settings = {...input, lifetime: Number(input.lifetime), reprice_bps: Number(input.reprice_bps)};
    const fields = action === "start" ? {settings} : action === "read" ? {} : {receipt: row?.receipt};
    setBusy(true);
    const controller = new AbortController();
    const deadline = window.setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch("/api/v1/paper/forward-maker", {
        method: "POST", credentials: "same-origin", redirect: "error", cache: "no-store", signal: controller.signal,
        headers: {"Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf()},
        body: JSON.stringify({action, venue, pair, ...fields}),
      });
      if (!response.ok) throw new Error();
      const data: Row = await response.json();
      if (!verified(data, venue, pair)) throw new Error();
      setRow(data);
    } catch {
      setRow(null);
      setError("Account unverified. Read the quote account before retrying. Check settings, entry freeze and the latest recording.");
    } finally {
      window.clearTimeout(deadline);
      setBusy(false);
    }
  }

  return <details className="kbot-maker">
    <summary>Forward quotes for {venue} {pair}</summary>
    <p>One continuing paper account for this pair. Watch it and record due books before each check.
      New bids require a newer snapshot under 30 seconds old through the end of the check.
      If it expires during the check, sales can still reduce inventory. Skips cancel old quotes.
      Fills need visible depth across the limit. Queue priority is unknown.</p>
    <button type="button" className={button} disabled={busy} onClick={() => command("read")}>Read quote account</button>
    {busy && <p role="status">Checking quote account…</p>}
    {error && <p role="alert">{error}</p>}
    {!row ? <>
      <p>Starts with zero units. Rest bids and offers within the inventory cap.
        A closed account cannot restart. Use read to recover an existing account.</p>
      <div className="kbot-maker__fields">
        {(Object.keys(labels) as (keyof Settings)[]).map(k => <label key={k}>{labels[k]}
          <input value={input[k]} disabled={busy} onChange={e => setInput({...input,[k]:e.target.value})}/>
        </label>)}
      </div>
      <button type="button" disabled={busy} className={button} onClick={() => command("start")}>Start paper quotes</button>
    </> : <>
      <p role="status">Account {row.status} · Book #{row.sequence} · {new Date(row.observed_ms).toISOString()}</p>
      <p>Cash {row.cash} ({row.reserved_cash} reserved) · Units {row.inventory} ({row.reserved_units} reserved)
        · Bid {row.bid} · Fee {row.fee_bps} bps</p>
      <p>Size {row.settings.quantity} · Cap {row.settings.max_inventory} · Lifetime {row.settings.lifetime} checks
        · Reprice movement {row.settings.reprice_bps} bps</p>
      <ul>{row.orders.map(o => <li key={o.number}>Order {o.number} · {o.side} {o.left} at {o.price}</li>)}</ul>
      <h5>Last check</h5>
      {row.status === "active" && row.frozen === true && <p>
        {typeof row.committed_ms === "number" && integer(row.committed_ms) &&
          row.committed_ms - row.observed_ms >= 30000
          ? "Book expired before the check finished. Record a fresh book before bidding."
          : "Bids blocked. Check the recording time, available cash and entry freeze."}
      </p>}
      {row.events.length + row.fills.length === 0 && <p>No order changes or fills.</p>}
      <ul>{row.events.map((e,i) => <li key={i}>#{e.order} · {e.side} · {e.status} · {e.reason === "frozen" ? "bids blocked" : e.reason.replaceAll("_"," ")}</li>)}</ul>
      <ul>{row.fills.map((f,i) => <li key={i}>{f.side} {f.quantity} at {f.price} · Fee {f.fee}</li>)}</ul>
      {row.status === "closing" && <p>Keep checking until all inventory sells into observed bids.</p>}
      {row.status !== "closed" &&
        <button type="button" disabled={busy} className={button} onClick={() => command("advance")}>Check newest book</button>}
      {row.status === "active" && <>
        <p>Cancel both quotes immediately. The next checks will sell remaining units at available bids.</p>
        <div className="kbot-maker__fields">
          <label>Type CLOSE to exit quotes<input value={confirmation} disabled={busy}
            onChange={e => setConfirmation(e.target.value)}/></label>
        </div>
        <button type="button" disabled={busy || confirmation !== "CLOSE"} className={button}
          onClick={() => command("close")}>Cancel quotes and exit</button>
      </>}
    </>}
  </details>;
}
