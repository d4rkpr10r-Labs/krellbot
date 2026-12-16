import type {Kind} from "./GridReplay";
import {candle, depth, fixed, periods, rate} from "./observationInput";

type Market = {venue:string; pair:string};
export type StartShape = {
  kind:Kind; markets:Market[]; timeframe:string; books:boolean;
  product:"spot_margin_short"|"linear_perpetual"|null;
};
type Fields = Record<string,string>;

export function inputShape(pack:Record<string,unknown>|undefined,kind:Kind):StartShape|null {
  if (!pack || pack.schema_version!==1.1 || typeof pack.timeframe!=="string" ||
      !Object.hasOwn(periods,pack.timeframe) || !Array.isArray(pack.markets) ||
      pack.markets.length<1 || pack.markets.length>4 ||
      !pack.markets.every(m=>typeof m?.venue==="string" && /^[a-z0-9_-]{1,48}$/.test(m.venue) &&
        typeof m.pair==="string" && /^[A-Z0-9]{2,16}(-[A-Z0-9]{2,16})?$/.test(m.pair))) return null;
  const execution=pack.execution as {grid?:{model?:string};margin?:{product?:string}}|undefined;
  if (kind==="grid" && !["grid_cross","depth_constrained"].includes(execution?.grid?.model??"")) return null;
  const product=execution?.margin?.product;
  if (kind==="margin" && product!=="linear_perpetual" && product!=="spot_margin_short") return null;
  return {kind,markets:pack.markets,timeframe:pack.timeframe,books:execution?.grid?.model==="depth_constrained",
    product:product==="linear_perpetual" || product==="spot_margin_short" ? product : null};
}

function integer(raw:string, label:string, min:number, max:number){
  if (typeof raw!=="string" || !/^(0|[1-9]\d{0,14})$/.test(raw) || Number(raw)<min || Number(raw)>max)
    throw new Error("Check "+label+". Use a whole number from "+min+" to "+max+".");
  return Number(raw);
}
const stamp=(s:string)=>integer(s,"the UTC timestamp in milliseconds",0,999999999999999);
function lines(raw:string, label:string){
  if (!raw?.trim()) throw new Error("Enter "+label+".");
  return raw.trim().split(/\r?\n/).map(row=>row.split(",").map(v=>v.trim()));
}

function prices(raw:string,name:string,interval:number,matching?:number[]){
  const entries=lines(raw,name+" candles");
  if (entries.length<2 || entries.length>2048 || (matching && matching.length!==entries.length))
    throw new Error("Use 2–2048 candles for every series with the same timestamps.");
  const start=stamp(entries[0][0]);
  return entries.map(([when,...values],i)=>{
    const at=stamp(when);
    if (at!==start+i*interval || (matching && at!==matching[i]))
      throw new Error("Align "+name+" with the interval and all other series.");
    return candle(values,at,name);
  });
}

function withBooks(rows:ReturnType<typeof prices>,raw:string,interval:number){
  const levels=new Map(rows.map(row=>[row.ts_ms+interval,{bid:[] as string[],ask:[] as string[]}]));
  for (const [when,side,...values] of lines(raw,"book levels")){
    const sides=levels.get(stamp(when));
    if (!sides || (side!=="bid" && side!=="ask") ||
       !(values.length===2 && values.every(v=>/^\d+(\.\d+)?$/.test(v)) || values.length===1 && values[0]==="none"))
      throw new Error("Use close time, side, price and size for each level. Use none only for an empty side.");
    const list=sides[side];
    if (list.length>=100) throw new Error("Use at most 100 levels per side per book.");
    list.push(values.join(" "));
  }
  return rows.map(row=>{
    const at=row.ts_ms+interval;
    const sides=levels.get(at)!;
    return {...row,book:depth(sides.bid.join("\n"),sides.ask.join("\n"),at)};
  });
}

export function warmup(shape:StartShape, market:Market, values:Fields, verified:boolean){
  const {kind,markets,timeframe,product}=shape;
  const interval=periods[timeframe];
  fixed(values.cash,"cash");
  const common={venue:market.venue,timeframe,cash:values.cash,fee_bps:integer(values.fee,"fees",0,kind==="grid"?10000:9999)};
  const pairs=kind==="basket"?markets:[market];
  const first=prices(values[pairs[0].pair],pairs[0].pair,interval);
  const times=first.map(row=>row.ts_ms);
  if (kind==="basket"){
    const series=Object.fromEntries(pairs.map(({pair},i)=>[pair,i?prices(values[pair],pair,interval,times):first]));
    return {...common,series};
  }
  const frames=shape.books?withBooks(first,values.books,interval):first;
  const base={...common,pair:market.pair,frames};
  if (kind!=="margin") return base;
  const marks=prices(values.marks,"Mark",interval,times);
  if (!/^[A-Z0-9]{2,16}$/.test(values.quote??"")) throw new Error("Supply the settlement currency.");
  fixed(values.lot,"contract lot");
  const period=integer(values.period,"bars between rates",1,1000000);
  const rates=lines(values.rates,"rates").map(([when,amount,...extra])=>{
    if (extra.length) throw new Error("Enter a timestamp and a single rate on each line.");
    return rate(amount,stamp(when),product==="spot_margin_short");
  });
  const index=times.indexOf(rates[0].ts_ms);
  if (index<0 || index>=period || rates.length!==Math.ceil((times.length-index)/period) ||
      rates.some((row,i)=>row.ts_ms!==times[index+i*period]))
    throw new Error("Include every scheduled rate in the warm-up window.");
  if (!verified) throw new Error("Check the public contract terms and rates before starting.");
  return {...base,marks,rates,instrument:{...market,product,quote:values.quote,lot:values.lot,
    max_leverage:integer(values.leverage,"maximum leverage",1,1000),
    maintenance_bps:integer(values.maintenance,"maintenance",1,9999),
    liquidation_fee_bps:integer(values.liquidation,"liquidation fee",0,9999),
    rate_period_bars:period,first_rate_ms:rates[0].ts_ms,source:"public_recording"}};
}
