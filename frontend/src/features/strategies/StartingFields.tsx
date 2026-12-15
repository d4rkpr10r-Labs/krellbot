import {useState} from "react";
import {warmup,type StartShape} from "./startingInput";

export function StartingFields({shape,busy,send}:{
  shape:StartShape; busy:boolean; send:(observation:object)=>void;
}) {
  const [fields,setFields]=useState<Record<string,string>>({});
  const [verified,setVerified]=useState(false);
  const [error,setError]=useState("");
  const {markets,kind}=shape;
  const [index,setIndex]=useState(kind==="grid" && markets.length>1?-1:0);
  const market=markets[index];
  const change=(key:string)=> (e:{target:{value:string}})=>{
    setFields({...fields,[key]:e.target.value});
    setVerified(false);
    setError("");
  };
  function line(key:string,label:string) {
    return <label>{label}<input type="text" autoComplete="off" maxLength={25}
      value={fields[key]??""} onChange={change(key)}/></label>;
  }
  function rows(key:string,label:string) {
    return <label key={key}>{label}<textarea rows={4} maxLength={1048576} spellCheck={false}
      value={fields[key]??""} onChange={change(key)}/></label>;
  }
  function submit(){
    if (!market) return setError("Choose a market for this account.");
    try {
      send(warmup(shape,market,fields,verified));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Check starting data.");
    }
  }
  return <fieldset className="kbot-observation" disabled={busy}>
    <legend>Starting data · {market?.venue??"select market"} · {shape.timeframe}</legend>
    <p>One independent balance per saved revision. Cash, trading fees and market stay fixed.
      A warm-up initializes signals. Only later bars can add exposure.</p>
    {kind==="grid" && markets.length>1 &&
      <label>Grid market<select value={index} onChange={e=>{
        setFields({});setError("");setIndex(Number(e.target.value));
      }}><option value={-1} disabled>Choose a market</option>{markets.map((m,i)=><option key={i} value={i}>{m.venue} · {m.pair}</option>)}</select></label>}
    <div className="kbot-observation__fields">
      {line("cash","Initial cash")}
      {line("fee","Trading fee (bps)")}
    </div>
    <p>Paste 2–2048 consecutive candles ending at the latest close. Use one line per bar with no heading.
      Enter opening time in UTC milliseconds, open, high, low, close and volume, separated by commas.</p>
    {market && (kind==="basket"?markets:[market]).map(m=>rows(m.pair,m.pair+" candles"))}
    {shape.books && <>
      <p>For each candle close, enter both sides with one level per line.
        Use UTC close milliseconds, bid or ask, price and size separated by commas.
        Sort best first. For a known empty side, replace price and size with none.</p>
      {rows("books","Book levels")}
    </>}
    {kind==="margin" && <>
      <p>Use the same opening timestamps and six columns for the independent mark.</p>
      {rows("marks","Mark candles")}
      <div className="kbot-observation__fields">
        {line("quote","Quote currency")}{line("lot","Contract lot")}
        {line("leverage","Maximum leverage")}{line("maintenance","Maintenance (bps)")}
        {line("liquidation","Liquidation fee (bps)")}{line("period","Bars between rates")}
      </div>
      <p>Enter every rate due during warm-up. Separate UTC opening milliseconds and the
        {shape.product==="linear_perpetual"?" signed funding fraction":" nonnegative borrow fraction"} with a comma.
        The first row anchors the calendar. Include at least one due rate.</p>
      {rows("rates","Rate history")}
      <label className="kbot-observation__confirm">
        <input type="checkbox" checked={verified} onChange={e=>setVerified(e.target.checked)}/>
        I checked the public contract terms and rates
      </label>
    </>}
    {error && <p role="alert">{error}</p>}
    <button disabled={!market} className="kbot-strategy-editor__action" type="button" onClick={submit}>Start forward paper</button>
  </fieldset>;
}
