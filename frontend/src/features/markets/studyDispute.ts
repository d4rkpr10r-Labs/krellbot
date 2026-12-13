// Project only the typed, non-text evidence admitted by the frozen study format.
type Fill = { side:string; quantity:string; price:string; fee:string; is_stop:false };
type Step = {
  at_ms:number; status:string; intent:string|null; limit:string|null; requested:string|null; stop:null;
  cash:string; quantity:string; fees:string; payout:string; fills:Fill[]; reason_sha256:string;
};
type Path = {
  skip:string|null; sequence:Step[]; pack_sha256?:string; ledger_sha256?:string; sequence_sha256?:string;
  costs?:{execution:null; fee_model:string; fill_model:string};
};
export type Decision = {
  input_sha256:string; decision_sha256:string; effect:string; executions:Record<string,Path>;
};
export type Difference = {name:string; draft:string; local:string};

const names = {market:"Market midpoint",spot:"Spot blend",removed:"Without spot"};
const statuses = ["waiting","holding","refused","no_trade","filled","partial","cancelled","unresolved","pending","settled"];
const skips = ["missing_decision_depth","missing_later_depth","missing_midpoint","too_late","past_cutoff","no_available_close","stale_close"];
const fees = ["kalshi-fees-2026-11-30","kalshi-fees-2026-12-13","polymarket-usdc-taker-v1","unknown"];

function allowed(value:string,choices:string[]){
  if(!choices.includes(value)) throw new Error();
  return value.replaceAll("_"," ");
}
function amount(value:string){
  if(typeof value!=="string" || !/^(0|[1-9]\d{0,35})(\.\d{1,60})?$/.test(value)) throw new Error();
  return value;
}
function digest(value?:string){
  if(typeof value!=="string" || !/^[0-9a-f]{64}$/.test(value)) throw new Error();
  return value;
}

function fields(row:Decision,input:string) {
  if(row.input_sha256!==input) throw new Error();
  const values=new Map<string,string>();
  for(const [mode,title] of Object.entries(names)){
    const path=row.executions[mode];
    if(!Array.isArray(path.sequence)) throw new Error();
    values.set(title+" · Skip",path.skip===null?"none":allowed(path.skip,skips));
    if(path.skip!==null){
      if(path.sequence.length) throw new Error();
      continue;
    }
    const {sequence,costs}=path;
    if(sequence.length<2 || sequence.length>3 || !costs || costs.execution!==null ||
      costs.fill_model!=="prediction-paper-ioc-v1") throw new Error();
    sequence.forEach((step,index)=>{
      const key=title+" · step "+(index+1)+" · ";
      if(!Number.isSafeInteger(step.at_ms) || step.at_ms<0 || step.at_ms>=253402300800000 ||
        (index && step.at_ms<=sequence[index-1].at_ms) || step.stop!==null ||
        !Array.isArray(step.fills) || step.fills.length>50) throw new Error();
      values.set(key+"Fills",String(step.fills.length));
      step.fills.forEach((fill,i)=>{
        if(fill.is_stop!==false) throw new Error();
        const f=key+"fill "+(i+1)+" · ";
        values.set(f+"Side",allowed(fill.side,["buy_yes","buy_no"]));
        values.set(f+"Quantity",amount(fill.quantity));
        values.set(f+"Price",amount(fill.price));
        values.set(f+"Fee",amount(fill.fee));
      });
      values.set(key+"Observation (ms UTC)",String(step.at_ms));
      values.set(key+"Status",allowed(step.status,statuses));
      values.set(key+"Intent",step.intent===null?"none":allowed(step.intent,["buy_yes","buy_no"]));
      values.set(key+"Limit price",step.limit===null?"none":amount(step.limit));
      values.set(key+"Requested contracts",step.requested===null?"none":amount(step.requested));
      values.set(key+"Position",amount(step.quantity));
      values.set(key+"Cash",amount(step.cash));
      values.set(key+"Fees",amount(step.fees));
      values.set(key+"Payout",amount(step.payout));
      values.set(key+"Reason SHA-256",digest(step.reason_sha256));
    });
    values.set(title+" · Steps",String(sequence.length));
    values.set(title+" · Fee model",allowed(costs.fee_model,fees));
    values.set(title+" · Pack SHA-256",digest(path.pack_sha256));
    values.set(title+" · Sequence SHA-256",digest(path.sequence_sha256));
    values.set(title+" · Ledger SHA-256",digest(path.ledger_sha256));
  }
  values.set("Effect",allowed(row.effect,["helped","failed","too_late","unknown","unchanged","unavailable"]));
  values.set("Decision SHA-256",digest(row.decision_sha256));
  return values;
}

export function firstDifference(draft:Decision,local:Decision,input:string):Difference|undefined {
  const before=fields(draft,input), after=fields(local,input);
  for(const [name,value] of before){
    if(after.get(name)!==value) return {name,draft:value,local:after.get(name)??"absent"};
  }
}
