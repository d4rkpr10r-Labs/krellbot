import { useState } from "react";
import { candle, columns, depth, periods, rate, type NextInput } from "./observationInput";

export function ObservationFields({input,model,busy,send,borrow=false}:{
  input:NextInput; model:string; busy:boolean; send:(value:object)=>void; borrow?:boolean;
}) {
  const [fields,setFields]=useState<Record<string,string>>({});
  const [error,setError]=useState("");
  const {venue,timeframe,pairs,open_ms:stamp}=input;
  const margin=model==="isolated_mark";
  const depthMode=model==="depth_constrained";
  function bind(name:string) {
    return {value:fields[name]??"",onChange:(e:{target:{value:string}})=>{
      setFields({...fields,[name]:e.target.value});
      setError("");
    }};
  }
  function submit(){
    try {
      const bar=(label:string)=>candle(columns.map(key=>fields[label+" "+key]),stamp,label);
      if (model==="basket_next_open") {
        const series=Object.fromEntries(pairs.map(pair=>[pair,[bar(pair)]]));
        send({venue,timeframe,series});
        return;
      }
      const pair=pairs[0];
      const row=bar(pair);
      const frame=depthMode?{...row,book:depth(fields.Bids,fields.Asks,stamp+periods[timeframe])}:row;
      const extra=margin?{marks:[bar("Mark")],rates:input.rate_due?[rate(fields.rate,stamp,borrow)]:[]}:{};
      send({venue,timeframe,pair,frames:[frame],...extra});
    } catch (err) {
      setError(err instanceof Error?err.message:"Check all required values.");
    }
  }

  return <fieldset className="kbot-observation" disabled={busy}>
    <legend>Next observation · {venue} · {timeframe}</legend>
    <p>Bar opens {new Date(stamp).toISOString()}. Enter observed values, including volume.
      Submit after the bar closes.</p>
    {[...pairs,...(margin?["Mark"]:[])].map(label=>
      <div key={label} className="kbot-observation__fields">
        {columns.map(key=><label key={key}>{label} {key}
          <input type="text" maxLength={25} inputMode="decimal" autoComplete="off" {...bind(label+" "+key)}/>
        </label>)}
      </div>
    )}
    {margin && (input.rate_due ? <>
      <p>{borrow?"Borrow rate due. Use a nonnegative fraction.":"Funding rate due. Preserve the sign."}
        {" "}Enter 0.001 for 0.1%.</p>
      <label>Rate fraction<input maxLength={26} autoComplete="off" {...bind("rate")}/></label>
    </>:<p>No carrying rate due for this observation.</p>)}
    {depthMode && <>
      <p>Use the book observed at this close. Enter price and size separated by a space, one level per line,
        best first. Use up to 100 levels per side. Type none for a known empty side.</p>
      {["Bids","Asks"].map(name=><label key={name}>{name}
        <textarea maxLength={6000} rows={3} spellCheck={false} {...bind(name)}/>
      </label>)}
    </>}
    {error && <p role="alert">{error}</p>}
    <button type="button" className="kbot-strategy-editor__action" onClick={submit}>Process next close</button>
  </fieldset>;
}
