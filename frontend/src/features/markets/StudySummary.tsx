const modes = ["market","spot","removed"] as const;
const names = {market:"Market midpoint",spot:"Spot blend",removed:"Without spot"};
type Mode = typeof modes[number];
type Score = {
  available:number;
  brier?:string;
  difference?:string;
  interval?:[string,string];
};
type Case = {
  input_sha256:string;
  cutoff_ms:number;
  target_yes:"1"|"0"|null;
  effect:string;
  probabilities:Record<Mode,string|null>;
  skips:Record<Mode,string|null>;
};
export type Summary = {
  status:"compared";
  study_sha256:string;
  coverage_only:boolean;
  common:number;
  clusters:number;
  scores:Record<Mode,Score>;
  decisions:Case[];
};

const hash = (v:unknown)=>typeof v==="string" && /^[0-9a-f]{64}$/.test(v);
const unit = (v:unknown)=>typeof v==="string" && /^(0(\.\d+)?|1(\.0+)?)$/.test(v);
const forecast = (v:unknown)=>unit(v) && String(v).length<=8;
const change = (v:unknown)=>typeof v==="string" && unit(v.startsWith("-")?v.slice(1):v);
const skips = new Set(["missing_decision_depth","missing_later_depth","too_late"]);
const count = (n:number,label:string)=>n+" "+label+(n===1?"":"s");

function validCase(row:Case){
  if(!hash(row.input_sha256) || ![null,"1","0"].includes(row.target_yes)
    || !Number.isSafeInteger(row.cutoff_ms) || row.cutoff_ms<1 || row.cutoff_ms>=253402300800000) return false;
  const {spot,removed}=row.probabilities;
  if(!forecast(removed)) return false;
  if(spot===null){
    if(!["too_late","unavailable"].includes(row.effect)) return false;
  }else{
    if(!forecast(spot)) return false;
    // Bounded to six decimals. A binary YES favors the larger probability.
    const towardYes=Number(spot)-Number(removed);
    const expected=row.target_yes===null?"unknown":towardYes===0?"unchanged":
      ((towardYes>0)===(row.target_yes==="1")?"helped":"failed");
    if(row.effect!==expected) return false;
  }
  return modes.every(mode=>{
    const p=row.probabilities[mode], skip=row.skips[mode];
    if(p===null) return mode==="market"?skip==="missing_midpoint":
      mode==="spot" && ["past_cutoff","no_available_close","stale_close"].includes(skip??"");
    return unit(p) && (skip===null || skips.has(skip));
  });
}

export function validSummary(result:Summary) {
  const {decisions,common,clusters,scores,coverage_only}=result;
  if(result.status!=="compared" || !hash(result.study_sha256)
    || !Array.isArray(decisions) || !decisions.length || decisions.length>128
    || !decisions.every(validCase) || new Set(decisions.map(row=>row.input_sha256)).size!==decisions.length)
    return false;
  const resolved=decisions.filter(row=>row.target_yes!==null);
  const paired=resolved.filter(row=>modes.every(mode=>row.probabilities[mode]!==null));
  if(common!==paired.length || clusters!==new Set(paired.map(row=>row.cutoff_ms)).size
    || coverage_only!==(common<100 || clusters<30 || 5*common<4*resolved.length)) return false;
  return modes.every(mode=>{
    const {available,brier,difference,interval}=scores[mode];
    if(available!==resolved.filter(row=>row.probabilities[mode]!==null).length) return false;
    if(coverage_only) return Object.keys(scores[mode]).length===1;
    if(!unit(brier) || !change(difference) || !Array.isArray(interval) || interval.length!==2
      || !interval.every(change) || Number(interval[0])>Number(interval[1])) return false;
    if(mode==="market") return Number(difference)===0 && interval.every(v=>Number(v)===0);
    return true;
  });
}

export function StudySummary({result}:{result:Summary}) {
  const {decisions,scores,common,clusters,coverage_only}=result;
  return <section data-testid="btc-score" className="market-result">
    <h3>Local comparison</h3>
    <p role="status">{common?count(common,"common resolved case"):"No common resolved cases"} of {decisions.length}
      {" · "}{count(clusters,"cutoff group")}</p>
    {coverage_only?<p className="market-caution">Coverage only. Comparing errors needs 100 common resolved cases
      across at least 30 distinct BTC cutoffs, covering at least 80% of resolved prior forecasts.</p>
      :<p>Lower Brier scores mean smaller probability errors. The difference subtracts each score from the midpoint
        score. Scores use only resolved cases with all three forecasts. The 95% intervals resample cutoff groups
        to estimate uncertainty in the difference.</p>}
    <dl className="market-facts">{modes.map(mode=>{
      const s=scores[mode];
      return <div key={mode}>
        <dt>{names[mode]}</dt>
        <dd>Resolved forecasts · {s.available} of {decisions.length}</dd>
        {!coverage_only && <>
          <dd>Brier · {s.brier}</dd>
          <dd>Difference · {s.difference}</dd>
          <dd>95% interval · {s.interval?.join(" to ")}</dd>
        </>}
      </div>;
    })}</dl>
    <p>Each decision compares the blend with the prior forecast without spot.
      A lower error counts as helped. User-selected cases cannot establish skill or trading profit.</p>
    {decisions.map((row,i)=><details key={row.input_sha256}>
      <summary>Decision {i+1} · {row.effect.replaceAll("_"," ")}</summary>
      <p>UTC cutoff · {new Date(row.cutoff_ms).toISOString()}</p>
      <p>Outcome · {row.target_yes===null?"Unknown":row.target_yes==="1"?"YES":"NO"}</p>
      <ul>{modes.map(mode=>{
        const skip=row.skips[mode];
        return <li key={mode}>{names[mode]} · YES {row.probabilities[mode]??"Unknown"}
          {skip?" · Skipped · "+skip.replaceAll("_"," "):" · Replay evaluated"}</li>;
      })}</ul>
      <p className="market-note">Input SHA-256 · {row.input_sha256}</p>
    </details>)}
    <p className="market-note">Study SHA-256 · {result.study_sha256}</p>
    <p className="market-note">This uses only the local cases. Verify any detached draft separately.</p>
  </section>;
}
