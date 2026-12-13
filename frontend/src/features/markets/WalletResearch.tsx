import { useState, type ReactNode } from "react";
import { getCsrf } from "../../session";
import "./WalletResearch.css";

type Trade = {
  sha256:string; side:"BUY"|"SELL"; price:string; size:string; asset:string;
  timestamp:number; first_seen_ms:number; transactionHash:string; conditionId:string;
};
type Wallet = {
  address:string; history_sha256:string; last_read_ms:number|null; received:number; trades:Trade[];
};
type Settings = {
  market_id:string; timing:string; delay_seconds:number; fraction_percent:number;
  capital:number; limit_cents:number; history_sha256:string;
};
const reasons = {
  ambiguous_sequence:"Several trades in one second. Execution order unknown.",
  no_history:"No earlier recording. Add this market to your watchlist and capture books before refreshing trades.",
  no_later_book:"No later book yet. Record the next book and rerun.",
  gap:"A recording gap surrounds this trade.",
  rule_change:"The contract terms or recording source changed.",
  different_condition:"A different contract was traded.",
  unknown_token:"The token does not match either recorded outcome.",
  market_unavailable:"This market is closed or unavailable.",
  fees_unknown:"Unknown fee schedule.",
  missing_depth:"No recorded depth on this side.",
  stale_book:"The book was too early or too old.",
  below_minimum:"Order size would be below the market minimum.",
  limit_exceeded:"The price moved beyond your limit.",
  pending_fill:"Another order still held the required cash or contracts.",
  invalid_book:"The recorded book could not be verified.",
  depth_exhausted:"The available depth was already used.",
  insufficient_depth:"Only part of the order could fill.",
  other_leg_held:"This account already holds the other outcome.",
  insufficient_owned_contracts:"Not enough contracts in this paper account.",
  insufficient_available_cash:"Not enough unreserved paper cash.",
  off_grid_depth:"The recorded book used invalid price steps.",
};
type Receipt = {
  trade_sha256:string; status:"filled"|"skipped"|"partial"; reason:keyof typeof reasons|null;
  leg:"yes"|"no"|null; side:string; source_price:string; source_quantity:string; source_ms:number;
  eligible_ms:number; book_ms:number|null; filled:string; fee:string; requested?:string; source?:string;
  fills?:{quantity:string;price:string;fee:string}[];
};
type Report = Settings & {
  basis:string; cash_currency:string; cash:string; fees:string; position:null|{quantity:string;leg:string};
  receipts:Receipt[]; recording_sha256:string; result_sha256:string;
};

const hash = (v:string) => typeof v==="string" && /^[a-f0-9]{64}$/.test(v);
const amount = (v:string) => typeof v==="string" && /^\d+(\.\d+)?$/.test(v);
const validAddress = (v:string) => typeof v==="string" && /^0x[0-9a-fA-F]{40}$/.test(v);
const moment = (v:number) => Number.isSafeInteger(v) && v>0 && v<=253402300799999;
const stamp = (ms:number) => new Date(ms).toISOString();

function validWallet(w:Wallet) {
  return validAddress(w.address) && hash(w.history_sha256) && Number.isInteger(w.received)
    && w.received>=0 && w.received<=100 && Array.isArray(w.trades) && w.trades.length<=500
    && (w.last_read_ms===null ? !w.trades.length && !w.received : moment(w.last_read_ms))
    && new Set(w.trades.map(t=>t.sha256)).size===w.trades.length
    && w.trades.every(t=>hash(t.sha256) && ["BUY","SELL"].includes(t.side)
      && amount(t.price) && amount(t.size) && moment(t.timestamp*1000) && moment(t.first_seen_ms)
      && typeof t.asset==="string" && /^\d+$/.test(t.asset)
      && [t.transactionHash,t.conditionId].every(v=>typeof v==="string" && /^0x[a-f0-9]{64}$/.test(v)));
}

function validReport(r:Report, settings:Settings, wallet:Wallet) {
  const expected=new Map(wallet.trades.map(t=>[t.sha256,t]));
  return r.basis==="paper_copy_v1" && r.cash_currency==="pUSD" && amount(r.cash) && amount(r.fees)
    && (r.position===null || (amount(r.position.quantity) && ["yes","no"].includes(r.position.leg)))
    && hash(r.recording_sha256) && hash(r.result_sha256)
    && (Object.keys(settings) as (keyof Settings)[]).every(k=>r[k]===settings[k])
    && Array.isArray(r.receipts) && r.receipts.length===expected.size
    && r.receipts.every(row=>{
      const trade=expected.get(row.trade_sha256);
      if (!trade) return false;
      const earliest = Math.max(trade.timestamp*1000+999,settings.timing==="observed" ? trade.first_seen_ms : 0);
      return row.eligible_ms===earliest+settings.delay_seconds*1000 && expected.delete(row.trade_sha256) && trade.side===row.side
        && trade.price===row.source_price && trade.size===row.source_quantity && trade.timestamp*1000===row.source_ms
        && ["yes","no",null].includes(row.leg) && moment(row.eligible_ms)
        && (row.book_ms===null || moment(row.book_ms)) && amount(row.filled) && amount(row.fee)
        && (row.source===undefined || typeof row.source==="string")
        && (row.requested===undefined || amount(row.requested))
        && (row.status==="filled" ? row.reason===null : row.reason && Object.hasOwn(reasons,row.reason))
        && (row.status==="skipped"
          ? row.filled==="0" && row.fee==="0" && !row.fills
          : ["filled","partial"].includes(row.status) && row.leg && row.book_ms && row.book_ms>row.eligible_ms
            && Array.isArray(row.fills) && row.fills.length>0 && row.fills.every(fill=>
              amount(fill.quantity) && amount(fill.price) && amount(fill.fee)));
    });
}

async function request(body?:object, path=""){
  const response = await fetch("/api/v1/prediction-wallets"+path,{
    cache:"no-store", redirect:"error", credentials:"same-origin",
    ...(body && {method:"POST",body:JSON.stringify(body),
      headers:{"Content-Type":"application/json","X-Krellbot-CSRF":getCsrf()}}),
  });
  if(!response.ok) throw new Error(String(response.status));
  return response.json();
}

function Pages<T>({items,render}:{items:T[];render:(item:T)=>ReactNode}){
  const [offset,set] = useState(0);
  return <>
    <ol className="market-list" start={offset+1}>{items.slice(offset,offset+10).map(render)}</ol>
    {items.length>10 && <div className="market-controls">
      <button type="button" disabled={offset===0} onClick={()=>set(offset-10)}>Previous</button>
      <span>{offset+1}–{Math.min(offset+10,items.length)} of {items.length}</span>
      <button type="button" disabled={offset+10>=items.length} onClick={()=>set(offset+10)}>Next</button>
    </div>}
  </>;
}

function Results({report:r}:{report:Report}) {
  const skips = r.receipts.filter(row=>row.status==="skipped").length;
  return <section aria-label="Paper copy results">
    <h4>Market {r.market_id} · {r.timing==="observed" ? "First observed" : "Assumed immediate visibility"}</h4>
    <p role="status">{r.receipts.length-skips} {r.receipts.length-skips===1 ? "trade" : "trades"} with a fill · {skips} skipped</p>
    <p>Cash {r.cash} pUSD · Fees {r.fees} pUSD · {r.position && Number(r.position.quantity)>0
      ? "Open "+r.position.quantity+" "+r.position.leg.toUpperCase()+" · Value unknown"
      : "No open contracts"}</p>
    <p className="market-note">These results omit settlement. Cash alone cannot establish profit.</p>
    <details>
      <summary>Evidence fingerprints</summary>
      <p>History {r.history_sha256}</p><p>Recording {r.recording_sha256}</p><p>Result {r.result_sha256}</p>
    </details>
    <Pages items={r.receipts} render={item=><li key={item.trade_sha256}>
      <strong>{item.side} {item.leg?.toUpperCase() ?? "unknown outcome"} · {item.status}</strong>
      {item.reason && <span>{reasons[item.reason]}</span>}
      <span>Source {item.source_quantity} at {item.source_price} · {stamp(item.source_ms)}</span>
      <span>Eligible {stamp(item.eligible_ms)} · Book {item.book_ms ? stamp(item.book_ms) : "unknown"}</span>
      <span>Filled {item.filled} of {item.requested ?? "unknown"} · Fees {item.fee} pUSD</span>
      {item.fills?.map((fill,i)=><span key={i}>{fill.quantity} at {fill.price} · Fee {fill.fee} pUSD</span>)}
      <small>{item.source ?? "Source unknown"} · Trade {item.trade_sha256}</small>
    </li>}/>
  </section>;
}

function Experiment({wallet,market}:{wallet:Wallet;market:string}){
  const [result,set]=useState<Report>();
  const [failed,warn]=useState(false);
  const [busy,wait]=useState(false);
  const [timing,select]=useState("observed");

  async function run(form:HTMLFormElement){
    const values=new FormData(form);
    const settings:Settings={market_id:String(values.get("market")), timing,
      capital:Number(values.get("capital")),fraction_percent:Number(values.get("fraction")),
      limit_cents:Number(values.get("limit")),delay_seconds:Number(values.get("delay")),
      history_sha256:wallet.history_sha256};
    set(undefined); warn(false); wait(true);
    try{
      const report:Report = await request({...settings,address:wallet.address},"/copy");
      if(!validReport(report,settings,wallet)) throw new Error();
      set(report);
    }catch{warn(true);}finally{wait(false);}
  }
  return <>
    <h4>Paper copy experiment</h4>
    <p>Use the latest 500 local captures for one market. This isolated simulation cannot place real orders.
      Each trade needs an earlier recording and a later book.</p>
    <form onSubmit={event=>{event.preventDefault();if(!busy)void run(event.currentTarget);}}
      onChange={()=>{set(undefined);warn(false);}}>
      <fieldset disabled={busy} className="market-controls">
        <legend>Simulation settings</legend>
        <label className="market-field">Numeric market ID
          <input name="market" required inputMode="numeric" pattern="[1-9][0-9]{0,19}" defaultValue={market}/>
        </label>
        <label className="market-field">Trade visibility
          <select value={timing} onChange={e=>select(e.target.value)}>
            <option value="observed">First seen locally</option>
            <option value="historical">Assume immediate visibility</option>
          </select>
        </label>
        <label className="market-field">Paper pUSD<input type="number" required name="capital" min={1} max={1000000} defaultValue={100}/></label>
        <label className="market-field">Copy size (%)<input type="number" required name="fraction" min={1} max={100} defaultValue={100}/></label>
        <label className="market-field">Delay (seconds)<input type="number" required name="delay" min={0} max={3600} defaultValue={1}/></label>
        <label className="market-field">Price tolerance (cents)<input type="number" required name="limit" min={0} max={25} defaultValue={1}/></label>
        <button type="submit">{busy ? "Replaying…" : "Run paper copy"}</button>
      </fieldset>
    </form>
    {timing==="historical" && <p className="market-caution">Assumes visibility at the end of the trade second,
      even before your refresh. Actual publication delay is unknown.</p>}
    {failed && <p role="alert">Experiment unavailable. Reload wallet history and check your local recording.</p>}
    {result && <Results report={result}/>}
  </>;
}

type Change = {action:"track"|"remove"|"refresh";address:string};

export function WalletResearch({market}:{market:string}){
  const [wallets,show]=useState<Wallet[]>();
  const [busy,wait]=useState(false);
  const [error,warn]=useState("");
  const [address,edit]=useState("");
  const [remove,confirm]=useState("");
  const [generation,bump]=useState(0);
  async function update(body?:Change){
    if (busy) return;
    wait(true);warn("");confirm("");
    try{
      const response:{version:number;wallets:Wallet[]}=await request(body);
      const next=response.wallets;
      if(response.version!==1 || !Array.isArray(next) || next.length>8 || !next.every(validWallet)
          || new Set(next.map(w=>w.address)).size!==next.length) throw new Error();
      show(next); bump(n=>n+1);
      if(body?.action==="track")edit("");
    } catch(e){
      warn(e instanceof Error && e.message==="409"
        ? "Wallet busy, full or recently refreshed. Reload and allow 15 seconds between reads."
        : "Wallet request failed. Previous readings may be stale. Check offline mode and reload.");
    } finally {wait(false);}
  }
  return <section className="market-panel wallet-research" aria-label="Wallet research" data-market-tool="wallets" tabIndex={-1} aria-busy={busy}>
    <div className="market-heading">
      <h2>Polymarket wallet research</h2>
      <button type="button" disabled={busy} onClick={()=>update()}>
        {wallets ? "Reload wallet history" : "Open wallet research"}
      </button>
    </div>
    <p>Track public trades and simulate a delayed copy with paper funds. No account connection or automatic trading.</p>
    {busy && <p role="status">Reading wallet data…</p>}
    {error && <p role="alert">{error}</p>}
    {wallets && <>
      <div className="market-controls">
        <label className="market-field">Public proxy address<input value={address} autoComplete="off" spellCheck={false}
          onChange={e=>edit(e.target.value)} placeholder="0x followed by 40 hex digits"/></label>
        <button type="button" disabled={busy || !validAddress(address) || wallets.length>=8}
          onClick={()=>update({action:"track",address})}>Track locally</button>
      </div>
      <p className="market-note">Up to eight addresses. Never paste a private key or seed phrase.
        Public history is partial and cannot establish holdings or performance.</p>
      {wallets.length===0 && <p>No tracked wallets.</p>}
      {wallets.map(w=><article key={w.address+generation}>
        <h3>{w.address}</h3>
        <p>Refresh sends this public address to Polymarket for up to 100 trades.</p>
        <div className="market-controls">
          <button type="button" disabled={busy} onClick={()=>update({action:"refresh",address:w.address})}>Refresh public trades</button>
          {remove===w.address ? <>
            <p>Erase this local address and its retained history?</p>
            <button type="button" disabled={busy} onClick={()=>update({action:"remove",address:w.address})}>Confirm removal</button>
            <button type="button" onClick={()=>confirm("")}>Cancel</button>
          </> : <button type="button" disabled={busy} onClick={()=>confirm(w.address)}>Remove history</button>}
        </div>
        <p>{w.last_read_ms ? stamp(w.last_read_ms)+" · "+w.received+" received" : "No public read yet"} · {w.trades.length}
          {w.trades.length===1 ? " trade retained" : " trades retained"} of 500 maximum. Identical legs collapse.</p>
        {w.trades.length>0 && <>
          <details>
            <summary>Observed trades</summary>
            <Pages items={w.trades} render={t=><li key={t.sha256}>
              <strong>{t.side} {t.size} at {t.price}</strong>
              <span>Trade {stamp(t.timestamp*1000)} · First seen {stamp(t.first_seen_ms)}</span>
              <small>Token {t.asset}</small><small>Condition {t.conditionId}</small>
              <small>Transaction {t.transactionHash}</small><small>Trade fingerprint {t.sha256}</small>
            </li>}/>
          </details>
          <Experiment wallet={w} market={market} key={market}/>
        </>}
      </article>)}
    </>}
  </section>;
}
